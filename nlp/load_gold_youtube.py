"""Load a model's YouTube stance + sentiment results (the full-run CSVs) into Supabase gold.

    python nlp/load_gold_youtube.py                # dry run: checks everything, writes nothing
    python nlp/load_gold_youtube.py --commit       # really writes

Defaults load gemma-4's full run:
  stance    = nlp/stance/youtube/results/preds_stance_full_v2_ctx__gemma-4-26b-a4b-it.csv
  sentiment = nlp/sentiment/youtube/results/preds_sentiment_full_v2_pedoman__gemma-4-26b-a4b-it.csv
Stance comes from the stance file, sentiment from the dedicated sentiment run (more accurate).

What it does, in one transaction (all or nothing):
  1. finds the relevance labeler (default gemma-4-26b-a4b-it) whose silver rows the labels belong to
  2. creates the gold labeler (default gemma-4-26b-a4b-it__yt_v2) in ref.labeler if it doesn't exist
  3. matches every CSV comment (cid) to its relevant silver.yt_relevance row
  4. upserts gold.yt_comment_label: one row per comment; re-running updates instead of duplicating
Needs DATABASE_URL (environment variable or backend/.env) and: pip install psycopg2-binary pandas
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
DEFAULT_STANCE = REPO / "nlp/stance/youtube/results/preds_stance_full_v2_ctx__gemma-4-26b-a4b-it.csv"
DEFAULT_SENTIMENT = REPO / "nlp/sentiment/youtube/results/preds_sentiment_full_v2_pedoman__gemma-4-26b-a4b-it.csv"
STANCES = {"support", "neutral", "oppose"}
SENTIMENTS = {"positive", "neutral", "negative"}


def database_url() -> str:
    url = os.getenv("DATABASE_URL")
    if url:
        return url
    env = REPO / "backend" / ".env"
    if env.exists():
        for line in env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("DATABASE_URL="):
                return line.split("=", 1)[1].split(" #", 1)[0].strip().strip('"').strip("'")
    raise SystemExit("DATABASE_URL not found: set it as an environment variable or put it in backend/.env")


def label(value, allowed):
    v = (value or "").strip().lower()
    return v if v in allowed else None


def read_results(stance_csv: Path, sentiment_csv: Path) -> pd.DataFrame:
    st = pd.read_csv(stance_csv, dtype=str, keep_default_na=False)[["cid", "pred_stance"]]
    se = pd.read_csv(sentiment_csv, dtype=str, keep_default_na=False)[["cid", "pred_sentiment"]]
    df = st.merge(se, on="cid", how="outer")
    df["stance"] = df["pred_stance"].map(lambda v: label(v, STANCES))
    df["sentiment"] = df["pred_sentiment"].map(lambda v: label(v, SENTIMENTS))
    df = df.drop_duplicates("cid")
    print(f"CSV: {len(st)} stance rows, {len(se)} sentiment rows -> {len(df)} comments")
    print(f"     with stance: {df.stance.notna().sum()}, with sentiment: {df.sentiment.notna().sum()}, "
          f"with neither (skipped): {(df.stance.isna() & df.sentiment.isna()).sum()}")
    return df[df.stance.notna() | df.sentiment.notna()][["cid", "stance", "sentiment"]]


def has_default(cur, schema, table, column) -> bool:
    """True when the id column fills itself (identity or a default), so we must not pass ids."""
    cur.execute("""select is_identity = 'YES' or column_default is not null
                   from information_schema.columns
                   where table_schema = %s and table_name = %s and column_name = %s""", (schema, table, column))
    row = cur.fetchone()
    return bool(row and row[0])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--stance", type=Path, default=DEFAULT_STANCE)
    ap.add_argument("--sentiment", type=Path, default=DEFAULT_SENTIMENT)
    ap.add_argument("--relevance-labeler", default="gemma-4-26b-a4b-it",
                    help="labeler whose silver relevance rows these labels build on")
    ap.add_argument("--labeler", default="gemma-4-26b-a4b-it__yt_gold", help="name for the gold labeler")
    ap.add_argument("--commit", action="store_true", help="really write (default: dry run, rolled back)")
    args = ap.parse_args()

    import psycopg2
    from psycopg2.extras import execute_values

    df = read_results(args.stance, args.sentiment)
    conn = psycopg2.connect(database_url())
    try:
        with conn.cursor() as cur:
            cur.execute("select labeler_id from ref.labeler where name = %s", (args.relevance_labeler,))
            row = cur.fetchone()
            if not row:
                raise SystemExit(f"Relevance labeler '{args.relevance_labeler}' not found in ref.labeler")
            rel_id = row[0]

            cur.execute("select labeler_id from ref.labeler where name = %s", (args.labeler,))
            row = cur.fetchone()
            if row:
                gold_id = row[0]
                print(f"Gold labeler '{args.labeler}' already exists (id {gold_id}); its rows will be updated")
            else:
                cols = "labeler_type, name, provider, task, prompt_version, temperature, notes"
                vals = ("model", args.labeler, "Google AI Studio (google-genai SDK)", "multi",
                        "stance v2_ctx + sentiment v2_pedoman", 0,
                        f"YouTube full run: stance from {args.stance.name}, sentiment from {args.sentiment.name}. "
                        f"Built on relevance of {args.relevance_labeler}.")
                if has_default(cur, "ref", "labeler", "labeler_id"):
                    cur.execute(f"insert into ref.labeler ({cols}) values (%s,%s,%s,%s,%s,%s,%s) returning labeler_id",
                                vals)
                else:
                    cur.execute(f"""insert into ref.labeler (labeler_id, {cols})
                                    select coalesce(max(labeler_id), 0) + 1, %s,%s,%s,%s,%s,%s,%s from ref.labeler
                                    returning labeler_id""", vals)
                gold_id = cur.fetchone()[0]
                print(f"Created gold labeler '{args.labeler}' (id {gold_id})")

            cur.execute("create temp table tmp_gold (cid text primary key, stance text, sentiment text) on commit drop")
            # pandas marks a missing label as NaN (a float); send a real NULL instead
            rows = [(c, s if isinstance(s, str) else None, m if isinstance(m, str) else None)
                    for c, s, m in df.itertuples(index=False, name=None)]
            execute_values(cur, "insert into tmp_gold (cid, stance, sentiment) values %s", rows, page_size=2000)

            cur.execute("""select count(*) filter (where r.relevance_id is not null and r.is_relevant),
                                  count(*) filter (where r.relevance_id is not null and not coalesce(r.is_relevant, false)),
                                  count(*) filter (where r.relevance_id is null)
                           from tmp_gold t
                           left join silver.yt_relevance r on r.cid = t.cid and r.labeler_id = %s""", (rel_id,))
            ok, not_rel, missing = cur.fetchone()
            print(f"Matched to '{args.relevance_labeler}' silver rows: {ok} relevant (will load), "
                  f"{not_rel} marked not relevant (skipped), {missing} not found (skipped)")

            select = """from tmp_gold t
                        join silver.yt_relevance r on r.cid = t.cid and r.labeler_id = %(rel)s and r.is_relevant"""
            conflict = """on conflict (relevance_id, labeler_id)
                          do update set stance = excluded.stance, sentiment = excluded.sentiment"""
            if has_default(cur, "gold", "yt_comment_label", "label_id"):
                cur.execute(f"""insert into gold.yt_comment_label (relevance_id, labeler_id, stance, sentiment)
                                select r.relevance_id, %(gold)s, t.stance, t.sentiment {select} {conflict}""",
                            {"rel": rel_id, "gold": gold_id})
            else:
                cur.execute(f"""insert into gold.yt_comment_label (label_id, relevance_id, labeler_id, stance, sentiment)
                                select (select coalesce(max(label_id), 0) from gold.yt_comment_label)
                                         + row_number() over (order by r.relevance_id),
                                       r.relevance_id, %(gold)s, t.stance, t.sentiment {select} {conflict}""",
                            {"rel": rel_id, "gold": gold_id})
            written = cur.rowcount

            cur.execute("select count(*), count(stance), count(sentiment) from gold.yt_comment_label where labeler_id = %s",
                        (gold_id,))
            n, n_st, n_se = cur.fetchone()
            print(f"Gold rows written/updated: {written}. Labeler '{args.labeler}' now has {n} rows "
                  f"({n_st} with stance, {n_se} with sentiment)")

        if args.commit:
            conn.commit()
            print("COMMITTED.")
        else:
            conn.rollback()
            print("DRY RUN: nothing was saved. Run again with --commit to write.")
    except BaseException:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    sys.exit(main())
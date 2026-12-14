"""Load the news pipeline's results (relevance + actor stances) into Supabase silver/gold.

    python nlp/load_news_results.py --input <news_pipeline_master_output__gemini-3.1-flash-lite.csv>
    python nlp/load_news_results.py --input <...csv> --commit

Without --commit it is a dry run: everything is checked and then rolled back.

Reads the master CSV (one row per article and actor; articles without actors have one empty-actor
row) and, in ONE transaction (all or nothing):
  1. creates the labeler (default gemini-3.1-flash-lite__news) in ref.labeler if it doesn't exist
  2. matches each article to bronze.news_article by URL
  3. silver.news_relevance  <- one row per article: is_relevant_pred
  4. gold.actor             <- actors not seen before (by exact name; existing ones are reused)
  5. gold.news_actor_stance <- one row per (article, actor), with actor_order 1-5 by appearance
  6. gold.stance_evidence   <- the verbatim quotes behind each stance
Re-running updates the same rows instead of duplicating them.
Needs DATABASE_URL (environment variable or backend/.env) and: pip install psycopg2-binary pandas
"""
import argparse
import os
import sys
from pathlib import Path

import pandas as pd

REPO = Path(__file__).resolve().parents[1]
STANCES = {"support", "neutral", "oppose"}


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


def text(v):
    """A clean string, or None (pandas uses NaN for missing values, which Postgres must not receive)."""
    return v.strip() if isinstance(v, str) and v.strip() else None


def read_master(path: Path):
    m = pd.read_csv(path, dtype=str, keep_default_na=False)
    need = {"article_id", "url", "is_relevant_pred", "statement_id", "actor_name",
            "role_or_affiliation", "verbatim_evidence", "stance"}
    missing = need - set(m.columns)
    if missing:
        raise SystemExit(f"Columns missing in {path.name}: {sorted(missing)}")

    arts = m.drop_duplicates("url")
    articles = [(text(r.url), r.is_relevant_pred.strip().lower() == "true")
                for r in arts.itertuples() if text(r.url)]

    st = m[(m.actor_name.str.strip() != "") & m.stance.str.strip().str.lower().isin(STANCES)].copy()
    st["actor_name"] = st.actor_name.str.strip()
    st["sid"] = pd.to_numeric(st.statement_id, errors="coerce")
    st = st.sort_values(["url", "sid"])
    # one stance per (article, actor); the order an actor first appears in the article = actor_order
    first = st.drop_duplicates(["url", "actor_name"]).copy()
    first["order"] = first.groupby("url").cumcount() + 1
    stances = [(r.url, r.actor_name, int(r.order) if r.order <= 5 else None, r.stance.strip().lower())
               for r in first.itertuples()]
    roles = {}
    for r in first.itertuples():
        roles.setdefault(r.actor_name, text(r.role_or_affiliation))
    evidence = [(r.url, r.actor_name, text(r.verbatim_evidence))
                for r in st.itertuples() if text(r.verbatim_evidence)]
    evidence = list(dict.fromkeys(evidence))

    print(f"CSV: {len(m)} rows -> {len(articles)} articles "
          f"({sum(a[1] for a in articles)} relevant), {len(stances)} actor stances, "
          f"{len(roles)} actors, {len(evidence)} evidence quotes")
    if (first.order > 5).any():
        print(f"     {(first.order > 5).sum()} stance(s) beyond an article's 5th actor get actor_order = NULL "
              f"(the table allows 1-5)")
    return articles, stances, list(roles.items()), evidence


def id_cols(cur, schema, table, column):
    """('', '') when the id fills itself (identity/default); otherwise SQL that numbers new rows."""
    cur.execute("""select is_identity = 'YES' or column_default is not null
                   from information_schema.columns
                   where table_schema = %s and table_name = %s and column_name = %s""", (schema, table, column))
    row = cur.fetchone()
    if row and row[0]:
        return "", ""
    return f"{column}, ", f"(select coalesce(max({column}), 0) from {schema}.{table}) + row_number() over (), "


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--input", type=Path, required=True, help="news_pipeline_master_output__<model>.csv")
    ap.add_argument("--labeler", default="gemini-3.1-flash-lite__news", help="name for the labeler")
    ap.add_argument("--commit", action="store_true", help="really write (default: dry run, rolled back)")
    args = ap.parse_args()

    import psycopg2
    from psycopg2.extras import execute_values

    articles, stances, actors, evidence = read_master(args.input)
    conn = psycopg2.connect(database_url())
    try:
        with conn.cursor() as cur:
            # 1. labeler
            cur.execute("select labeler_id from ref.labeler where name = %s", (args.labeler,))
            row = cur.fetchone()
            if row:
                lab = row[0]
                print(f"Labeler '{args.labeler}' already exists (id {lab}); its rows will be updated")
            else:
                c, v = id_cols(cur, "ref", "labeler", "labeler_id")
                cur.execute(f"""insert into ref.labeler ({c}labeler_type, name, provider, task, prompt_version, notes)
                                select {v}'model', %s, 'Google AI Studio (google-genai SDK)', 'multi', 'default', %s
                                returning labeler_id""",
                            (args.labeler, f"News pipeline: relevance (local filter + Gemini) and actor stance. "
                                           f"Loaded from {args.input.name}."))
                lab = cur.fetchone()[0]
                print(f"Created labeler '{args.labeler}' (id {lab})")

            # staging tables (exist only during this connection)
            cur.execute("""create temp table t_art (url text primary key, is_relevant boolean) on commit drop;
                           create temp table t_actor (actor_name text primary key, actor_role text) on commit drop;
                           create temp table t_st (url text, actor_name text, actor_order smallint, stance text,
                                                   primary key (url, actor_name)) on commit drop;
                           create temp table t_ev (url text, actor_name text, evidence_text text) on commit drop;""")
            execute_values(cur, "insert into t_art values %s", articles, page_size=2000)
            execute_values(cur, "insert into t_actor values %s", actors, page_size=2000)
            execute_values(cur, "insert into t_st values %s", stances, page_size=2000)
            execute_values(cur, "insert into t_ev values %s", evidence, page_size=2000)

            # 2. match articles by URL
            cur.execute("""select count(a.article_id), count(*) - count(a.article_id)
                           from t_art t left join bronze.news_article a on a.url = t.url""")
            found, not_found = cur.fetchone()
            print(f"Articles matched to bronze.news_article by URL: {found} found, {not_found} not found (skipped)")

            # 3. silver relevance
            c, v = id_cols(cur, "silver", "news_relevance", "relevance_id")
            cur.execute(f"""insert into silver.news_relevance ({c}article_id, labeler_id, is_relevant)
                            select {v}a.article_id, %(lab)s, t.is_relevant
                            from t_art t join bronze.news_article a on a.url = t.url
                            on conflict (article_id, labeler_id) do update set is_relevant = excluded.is_relevant""",
                        {"lab": lab})
            print(f"silver.news_relevance: {cur.rowcount} rows written/updated")

            # 4. actors
            c, v = id_cols(cur, "gold", "actor", "actor_id")
            cur.execute(f"""insert into gold.actor ({c}actor_name, actor_role)
                            select {v}t.actor_name, t.actor_role from t_actor t
                            where not exists (select 1 from gold.actor g where g.actor_name = t.actor_name)""")
            print(f"gold.actor: {cur.rowcount} new actors ({len(actors) - cur.rowcount} already existed)")

            # 5. stances (only for relevant articles that matched)
            c, v = id_cols(cur, "gold", "news_actor_stance", "stance_id")
            cur.execute(f"""insert into gold.news_actor_stance ({c}relevance_id, actor_id, labeler_id, actor_order, stance)
                            select {v}r.relevance_id, g.actor_id, %(lab)s, t.actor_order, t.stance
                            from t_st t
                            join bronze.news_article a on a.url = t.url
                            join silver.news_relevance r on r.article_id = a.article_id and r.labeler_id = %(lab)s
                            join gold.actor g on g.actor_name = t.actor_name
                            on conflict (relevance_id, actor_id, labeler_id)
                            do update set stance = excluded.stance, actor_order = excluded.actor_order""",
                        {"lab": lab})
            print(f"gold.news_actor_stance: {cur.rowcount} rows written/updated")

            # 6. evidence
            c, v = id_cols(cur, "gold", "stance_evidence", "evidence_id")
            cur.execute(f"""insert into gold.stance_evidence ({c}stance_id, evidence_text)
                            select {v}s.stance_id, t.evidence_text
                            from t_ev t
                            join bronze.news_article a on a.url = t.url
                            join silver.news_relevance r on r.article_id = a.article_id and r.labeler_id = %(lab)s
                            join gold.actor g on g.actor_name = t.actor_name
                            join gold.news_actor_stance s on s.relevance_id = r.relevance_id
                                 and s.actor_id = g.actor_id and s.labeler_id = %(lab)s
                            on conflict (stance_id, evidence_text) do nothing""", {"lab": lab})
            print(f"gold.stance_evidence: {cur.rowcount} new quotes")

            cur.execute("""select count(*), count(*) filter (where is_relevant) from silver.news_relevance
                           where labeler_id = %(lab)s""", {"lab": lab})
            n_rel, n_relevant = cur.fetchone()
            cur.execute("select count(*) from gold.news_actor_stance where labeler_id = %(lab)s", {"lab": lab})
            print(f"Labeler '{args.labeler}' now has {n_rel} relevance rows ({n_relevant} relevant) "
                  f"and {cur.fetchone()[0]} actor stances")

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

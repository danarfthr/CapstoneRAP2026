"""Gabungkan hasil YouTube ke format seperti keluaran pipeline News, tanpa memanggil API.

Relevansi dan topik diambil dari relevance_full.py; stance dan sentiment dari run penuh yang sudah ada.
Boleh dijalankan saat run belum selesai (hanya baris yang sudah jadi yang diekspor).

  python nlp/relevance/youtube/export_full.py
  python nlp/relevance/youtube/export_full.py --preds <folder>/preds_full.csv

Keluaran di <folder preds>/outputs/. Teks komentar dan nama akun tidak ikut (gabungkan lewat comment_id).
Komentar kembar (penulis, video, dan teks sama) ditandai is_duplicate dan hanya dihitung sekali.
"""
import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

import pandas as pd

from relevance_full import DEFAULT_INPUT, HERE

NLP = HERE.parents[1]
STANCE = NLP / "stance" / "youtube" / "results" / "preds_stance_full_v2_ctx__gemma-4-26b-a4b-it.csv"
SENTIMENT = NLP / "sentiment" / "youtube" / "results" / "preds_sentiment_full_v2_pedoman__gemma-4-26b-a4b-it.csv"
# lima nama pertama sama dengan discussion_topic pipeline News; sisanya khas komentar YouTube
TOPICS = {
    "pembangunan": "Pembangunan & Infrastruktur",
    "riset_teknologi": "Riset & Teknologi",
    "kebijakan_politik": "Kebijakan & Regulasi",
    "lingkungan_kesehatan": "Lingkungan & Kesehatan",
    "ekonomi_pasokan": "Ekonomi & Pendanaan",
    "keselamatan_limbah": "Keselamatan & Limbah",
    "energi_alternatif": "Energi Alternatif",
    "kesiapan_kepercayaan": "Kesiapan & Kepercayaan",
    "sikap_umum": "Sikap Umum",
    "lainnya": "Lainnya",
}


def read(path) -> pd.DataFrame:
    return pd.read_csv(path, dtype=str, keep_default_na=False)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--preds", default=str(HERE / "results" / "full_v3_google" / "preds_full.csv"))
    ap.add_argument("--input", default=str(DEFAULT_INPUT))
    ap.add_argument("--stance", default=str(STANCE))
    ap.add_argument("--sentiment", default=str(SENTIMENT))
    args = ap.parse_args()
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass

    preds_file = Path(args.preds)
    if not preds_file.exists():
        raise SystemExit(f"{preds_file} belum ada. Jalankan relevance_full.py dulu, atau beri --preds.")
    meta = json.loads((preds_file.parent / "meta.json").read_text(encoding="utf-8"))
    model = meta["model"].split("/")[-1]
    labeler = f"{model}__v3_full"

    data = read(args.input)
    total = int((data["comment_relevancy"] == "True").sum())
    data = data[["cid", "keyword", "target", "time_parsed", "reply", "author", "text"]].drop_duplicates("cid")
    df = read(preds_file).drop_duplicates("cid", keep="last").merge(data, on="cid", how="left")
    for path, column in ((args.stance, "pred_stance"), (args.sentiment, "pred_sentiment")):
        df = df.merge(read(path)[["cid", column]].drop_duplicates("cid"), on="cid", how="left")

    relevant = df["relevan"] == "1"
    same = df[["video_id", "author"]].assign(text=df["text"].str.lower().str.split().str.join(" "))
    duplicate = relevant & same[relevant].duplicated().reindex(df.index, fill_value=False)
    master = pd.DataFrame({
        "comment_id": df["cid"],
        "video_id": df["video_id"],
        "labeler": labeler,
        "model_name": model,
        "platform": "youtube",
        "target_code": df["target"],
        "keyword": df["keyword"],
        "item_date": df["time_parsed"].str[:10],
        "is_reply": df["reply"],
        "is_relevant_pred": relevant,
        "is_duplicate": duplicate,
        "relevancy_reasoning": df["alasan"],
        "kategori": df["kategori"].where(relevant, ""),
        "discussion_topic": df["kategori"].map(TOPICS).fillna("Lainnya").where(relevant, ""),
        "stance": df["pred_stance"].fillna("").str.lower().where(relevant, ""),
        "sentiment": df["pred_sentiment"].fillna("").str.lower().where(relevant, ""),
    })

    out = preds_file.parent / "outputs"
    out.mkdir(exist_ok=True)
    master.to_csv(out / f"youtube_pipeline_master_output__{labeler}.csv", index=False, encoding="utf-8")
    pd.DataFrame([{
        "labeler": labeler, "labeler_type": "model",
        "provider": "OpenRouter" if meta.get("provider") == "openrouter" else "Google AI Studio (google-genai SDK)",
        "task": "multi", "model_name": model, "has_custom_prompt": False,
        "prompt_hash": meta["prompt_sha1"][:8], "created_at": datetime.now(timezone.utc).isoformat(),
    }]).to_csv(out / "ref_labeler.csv", index=False, encoding="utf-8")

    rel = master[(relevant & ~duplicate).values]
    table = pd.crosstab(rel["discussion_topic"], rel["stance"].replace("", "(kosong)"), margins=True,
                        margins_name="total").sort_values("total", ascending=False)
    table.to_csv(out / "topic_stance_summary.csv", encoding="utf-8")

    print(f"hasil relevansi: {len(master)} dari {total} komentar"
          + ("" if len(master) >= total else " (BELUM LENGKAP)"))
    print(f"relevan: {len(rel)} (di luar {int(duplicate.sum())} duplikat) | tanpa stance: {(rel['stance'] == '').sum()} "
          f"| tanpa sentiment: {(rel['sentiment'] == '').sum()}\n")
    print(table.to_string())
    print(f"\nKeluaran di {out}")


if __name__ == "__main__":
    main()

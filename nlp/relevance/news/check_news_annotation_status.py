"""check_news_annotation_status.py
Pengecekan status anotasi sebelum menjalankan analisis (News)
Dipakai sebelum menjalankan pipeline relevansi/stance News (mis.
nlp/relevance/news/Relevancy_Pipeline_NLP_News_Comment_v2.ipynb) untuk tahu:
  - berapa banyak artikel Bronze yang sudah punya anotasi manusia (ground truth)
  - berapa yang belum -> analisis jalan tanpa bisa divalidasi di bagian itu
  - breakdown per tahun (dipakai juga oleh check_news_last_year.py)
Sumber anotasi:
  - Dataset/Anotasi/ANOTASI NEWS.xlsx  
  - Dataset/Anotasi/ANOTASI - FLEISS_ KAPPA.xlsx
Laporan status, tidak menulis CSV ke out/.
Jalankan dengan python nlp/relevance/news/check_news_annotation_status.py
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
DATASET = ROOT / "Dataset"
BRONZE_NEWS = HERE / "out" / "bronze.news_article.csv"

ANOT_NEWS = DATASET / "Anotasi" / "ANOTASI NEWS.xlsx"
ANOT_KAPPA = DATASET / "Anotasi" / "ANOTASI - FLEISS_ KAPPA.xlsx"


def load_annotated_urls() -> dict[str, set[str]]:
    """{nama_sumber: {url, ...}} -- url artikel yang SUDAH punya anotasi (apa pun labelnya,
    termasuk 'Irrelevant' -- itu tetap anotasi, bukan 'belum dianotasi')."""
    out = {}
    final = pd.read_excel(ANOT_NEWS)
    out["final (ANOTASI NEWS.xlsx)"] = set(final["url"].dropna())

    kappa = pd.read_excel(ANOT_KAPPA, sheet_name=None)
    for sheet, label in [("News - Arin", "arin (Fleiss Kappa)"), ("News - Jessy", "jessy (Fleiss Kappa)")]:
        if sheet in kappa:
            out[label] = set(kappa[sheet]["url"].dropna())
    return out


def main() -> int:
    if not BRONZE_NEWS.exists():
        print(f"ERROR: {BRONZE_NEWS} tidak ada. Jalankan dulu: python Database/transform.py")
        return 1

    bronze = pd.read_csv(BRONZE_NEWS, dtype=str, keep_default_na=False,
                         usecols=["article_id", "url", "source_id", "published_at"])
    bronze["tahun"] = pd.to_datetime(bronze.published_at, errors="coerce", utc=True).dt.year

    by_source = load_annotated_urls()
    any_annotated = set().union(*by_source.values())
    bronze["dianotasi"] = bronze.url.isin(any_annotated)

    total = len(bronze)
    n_annot = bronze.dianotasi.sum()

    print("Status Anotasi News (Bronze vs sumber anotasi manusia)")
    print(f"Total artikel Bronze           : {total:,}")
    for name, urls in by_source.items():
        print(f"  - {name:<28}: {len(urls):,} artikel")
    print(f"Total Unik sudah dianotasi      : {n_annot:,} ({n_annot/total:.2%})")
    print(f"Belum dianotasi                 : {total-n_annot:,} ({(total-n_annot)/total:.2%})")

    print("\nBreakdown per tahun")
    per_tahun = bronze.groupby("tahun").agg(total=("article_id", "count"), dianotasi=("dianotasi", "sum"))
    per_tahun["pct"] = (per_tahun.dianotasi / per_tahun.total * 100).round(1)
    print(per_tahun.to_string())

    print("\nBreakdown per sumber berita (source_id)")
    per_src = bronze.groupby("source_id").agg(total=("article_id", "count"), dianotasi=("dianotasi", "sum"))
    per_src["pct"] = (per_src.dianotasi / per_src.total * 100).round(1)
    print(per_src.to_string())

    # Status gate ala precheck.py
    print("\nStatus (acuan sebelum menjalankan analisis)")
    threshold = 0.05
    if n_annot / total < threshold:
        print(f"  Peringatan  cakupan anotasi {n_annot/total:.1%} < {threshold:.0%} -- "
              "analisis bisa jalan, tapi hampir tidak bisa divalidasi (gold terlalu kecil/tidak representatif).")
    else:
        print(f"  OK          cakupan anotasi {n_annot/total:.1%} >= {threshold:.0%}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

"""check_news_last_year.py - Peran A (Data Modeler)

TO-DO 2: "Mengevaluasi jumlah dan kelengkapan data News selama satu tahun terakhir."

Jendela waktu: 365 hari ke belakang dari saat skrip dijalankan (rolling, bukan
tahun kalender) -- agar laporan ini tetap relevan kapan pun dijalankan ulang.

Dua hal yang dievaluasi:
  1. JUMLAH   -- berapa artikel per bulan & per sumber (lihat ada gap crawling atau tidak)
  2. KELENGKAPAN -- field wajib (title/content/n_chars) vs field yang memang
     sejak awal sebagian kosong (author/tags/kanal/lead -- lihat KAMUS_DATA.md)

Jalankan: python nlp/relevance/news/check_news_last_year.py
"""
from __future__ import annotations

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
BRONZE_NEWS = HERE / "out" / "bronze.news_article.csv"

FIELD_NOTE = {
    "title": "wajib, harus 100%",
    "content": "wajib, harus 100%",
    "n_chars": "wajib, harus 100%",
    "format": "wajib, harus 100%",
    "author": "dikenal banyak kosong (CNN/Detik jarang cantumkan nama penulis)",
    "tags": "dikenal banyak kosong (tidak semua sumber punya tag)",
    "kanal": "hanya terisi utk artikel dari file 'final' (sebagian besar Kompas)",
    "lead": "hanya terisi utk artikel dari file 'final' (sebagian besar Kompas)",
}


def main() -> int:
    if not BRONZE_NEWS.exists():
        print(f"ERROR: {BRONZE_NEWS} tidak ada. Jalankan dulu: python Database/transform.py")
        return 1

    d = pd.read_csv(BRONZE_NEWS, dtype=str, keep_default_na=False, na_values=[""])
    d["dt"] = pd.to_datetime(d.published_at, errors="coerce", utc=True)

    now = pd.Timestamp.now(tz="UTC")
    window_start = now - pd.Timedelta(days=365)
    ly = d[d.dt >= window_start].copy()

    print("STATUS DATA NEWS -- 1 TAHUN TERAKHIR (rolling 365 hari)")
    print(f"Jendela waktu : {window_start.date()} s/d {now.date()} (saat skrip dijalankan)")
    print(f"Total Bronze keseluruhan : {len(d):,}")
    print(f"Total 1 tahun terakhir   : {len(ly):,} ({len(ly)/len(d):.1%} dari total Bronze)")

    # 1. JUMLAH -- per bulan x sumber, agar gap kelihatan per sumber (bukan cuma total)
    print("\n--- 1. JUMLAH per bulan x sumber ---")
    pivot = ly.assign(bulan=ly.dt.dt.tz_localize(None).dt.to_period("M")).pivot_table(
        index="bulan", columns="source_id", values="article_id", aggfunc="count", fill_value=0)
    pivot["total"] = pivot.sum(axis=1)
    print(pivot.to_string())

    # Deteksi gap: bulan dengan volume < 20% rata-rata 3 bulan sebelumnya (per sumber).
    print("\n--- Deteksi gap crawling (bulan anjlok drastis dibanding bulan sebelumnya, per sumber) ---")
    gaps_found = False
    for src in pivot.columns.drop("total"):
        s = pivot[src]
        for i in range(3, len(s)):
            baseline = s.iloc[i - 3:i].mean()
            if baseline >= 20 and s.iloc[i] < 0.2 * baseline:
                gaps_found = True
                print(f"  PERINGATAN  {src} @ {s.index[i]}: {s.iloc[i]:.0f} artikel "
                      f"(rata-rata 3 bulan sebelumnya: {baseline:.0f}) -> kemungkinan crawler berhenti/tertinggal")
    if not gaps_found:
        print("  (tidak ada gap mencolok terdeteksi)")

    # 2. KELENGKAPAN -- fill-rate per kolom, dengan konteks mana yang memang didesain kosong.
    print("\n--- 2. KELENGKAPAN field (1 tahun terakhir) ---")
    for col, note in FIELD_NOTE.items():
        filled = ly[col].notna().sum()
        print(f"  {col:<10}: {filled:>6,}/{len(ly):,} terisi ({filled/len(ly):.1%})  [{note}]")

    print("\n--- Format konten (artikel teks vs placeholder video/foto) ---")
    fmt = ly.format.value_counts()
    print(fmt.to_string())
    non_article = len(ly) - fmt.get("article", 0)
    print(f"  -> {non_article:,} ({non_article/len(ly):.1%}) BUKAN artikel teks biasa (video/foto), "
          "isi contentnya kemungkinan tidak mewakili teks berita utuh")

    nc = pd.to_numeric(ly.n_chars, errors="coerce")
    print(f"\n--- Panjang konten (n_chars), 1 tahun terakhir ---")
    print(f"  median: {nc.median():.0f} karakter | min: {nc.min():.0f} | maks: {nc.max():.0f}")
    print(f"  artikel < 100 karakter (nyaris kosong): {(nc < 100).sum():,}")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())

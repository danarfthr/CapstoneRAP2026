# Hasil: Status Anotasi & Kelengkapan Data News

Script: `check_news_annotation_status.py` dan `check_news_last_year.py` (TODO 2). Keduanya butuh `bronze.news_article.csv` hasil `Database/transform.py` ebagai input.

## Status anotasi sebelum menjalankan analisis

```
Total artikel Bronze           : 24,762
  - final (ANOTASI NEWS.xlsx)   : 99 artikel
  - arin (Fleiss Kappa)         : 20 artikel
  - jessy (Fleiss Kappa)        : 20 artikel
Total Unik sudah dianotasi      : 99 (0.40%)
Belum dianotasi                 : 24,663 (99.60%)
```

Merata ~33 artikel per sumber (CNN/Detik/Kompas). Cakupan 0,4% jauh di bawah ambang 5%, sehingga analisis bisa jalan tapi nyaris tidak bisa divalidasi terhadap ground truth.

Temuan terkait: pipeline News (`Dataset/News/gemini-3.1-flash-lite/`, model `gemini-3.1-flash-lite`) sudah menyiapkan kolom `is_relevant_gold` untuk tujuan ini, tapi kolom itu **0% terisi** (0/21.847).

## Jumlah & kelengkapan data 1 tahun terakhir (rolling 365 hari)

```
Jendela waktu : 2025-12-01 s/d 2026-12-01
Total Bronze keseluruhan : 24,762
Total 1 tahun terakhir   : 10,963 (44.3%)
```

**Temuan utama: Gap crawling 3 bulan terakhir:**

| Bulan             | CNN   | Kompas | Detik |
| ----------------- | ----- | ------ | ----- |
| Sep 2026 (normal) | 1.500 | 156    | 43    |
| Okt 2026          | **0** | **0**  | 13    |
| Nov 2026          | **0** | **0**  | 15    |
| Des 2026          | **0** | **0**  | 17    |

CNN Indonesia dan Kompas **berhenti total** sejak Oktober 2026; Detik tetap jalan normal. Terdeteksi otomatis oleh script (bukan baca manual), kemungkinan besar crawler berhenti/macet, bukan berita yang memang sepi.

**Kelengkapan field (1 tahun terakhir):**

- `title`, `content`, `n_chars`, `format`: **100%** terisi
- `author`: 17,1%, `tags`: 5,0% — `kanal`/`lead`: 1,2% (memang didesain begitu sejak awal, lihat `Database/KAMUS_DATA.md`)
- 7,1% (775 artikel) berformat video/foto, bukan artikel teks biasa
- Tidak ada artikel nyaris-kosong (<100 karakter)
  Update 2 TODO status data News:

TODO 1 (cek status anotasi sebelum analisis):

- Dari 24.762 artikel Bronze, baru 99 yang punya anotasi manusia (0,4%)
- Merata ~33/sumber (CNN/Detik/Kompas), sesuai sampling awal
- Status: cakupan terlalu kecil buat validasi serius
- Nemu juga: pipeline News teman (gemini-3.1-flash-lite) udah nyiapin kolom is_relevant_gold buat ini, tapi 0% keisi — belum pernah dijalanin

TODO 2 (jumlah & kelengkapan data 1 tahun terakhir):

- 10.963 artikel dalam 365 hari terakhir (44% dari total Bronze)
- CNN Indonesia & Kompas berhenti total sejak Oktober 2026 (0 artikel Okt-Des), cuma Detik yang masih jalan normal
- Field wajib (title/content/n_chars/format) 100% lengkap, tidak ada yang bolong
- author/tags/kanal/lead emang dari awal sebagian kosong (bukan bug baru)

Rekomendasi: CNN & Kompas perlu di-crawl ulang buat Okt-Des 2026 biar data "1 tahun terakhir" representatif. Detail lengkap + script-nya udah di-push ke nlp/relevance/news/.

## Tindak lanjut yang disarankan

1. **CNN Indonesia & Kompas perlu crawl ulang untuk Okt–Des 2026** sebelum data "1 tahun terakhir" bisa dianggap representatif.
2. Cakupan anotasi News (0,4%) terlalu kecil untuk validasi, pertimbangkan menambah sampel anotasi, atau pakai `is_relevant_gold` di pipeline teman sebagai titik mulai (saat ini kosong).

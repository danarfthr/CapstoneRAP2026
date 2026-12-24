# Update Notes — News Pipeline V4 (`news_pipeline_and_db/`)

> **Penting untuk tim:** Baca catatan ini sebelum menggunakan atau mengintegrasikan hasil News Pipeline terbaru ke backend/frontend SentimentLens (`integration/all`). File `.env`, database SQLite (`*.db`), checkpoint, dan CSV hasil penuh **tidak disimpan di GitHub** — seluruh data tersedia di Google Drive (tautan di bawah).

## Ringkasan Perubahan Utama (V4)

Pipeline lama (`Relevancy_Pipeline_NLP_News_Comment_FINALIZED.ipynb` dan DB sampel 42 artikel `news_stance_database.db`) digantikan oleh modul modular pure-Python & API-only:

1. **Rubrik Relevansi Lebih Ketat (Fokus PLTU/PLTN Indonesia):**
   - Menolak artikel FABA/abu PLTU untuk material bangunan/beton/jalan/fasilitas umum/UMKM/CSR tanpa isu kebijakan/emisi, kebijakan *green banking* umum, efisiensi anggaran/kasus hukum pasif, berita murni luar negeri, serta energi non-PLTU/PLTN.
2. **Preservasi Byline Kolom Opini (`has_actor_statement`):**
   - `extract_condensed_context()` menyisakan anchor ekor artikel (2–3 kalimat terakhir) dan menghapus promo `[Gambas:Video ...]` agar profil penulis opini tidak terpotong; kolom opini/esai diwajibkan `has_actor_statement = true`.
3. **Topik Diskusi Fleksibel + Konsolidasi TopicGPT-Style (API-only):**
   - Stage 1B menghasilkan `discussion_topic` ringkas (kosong `""` jika tidak relevan), lalu `consolidate_discussion_topics()` menggabungkan duplikat semantik dengan retry (`max_llm_retries=3`) dan logging peringatan.
4. **TSE Multi-Target Stance (Decoupled dari Keyword Crawler):**
   - Stage 2 menilai `stance` (`support` / `neutral` / `oppose`) terhadap `target_topic` aktual (`PLTU` / `PLTN` / `UMUM`) yang benar-benar dibahas kutipan tokoh, bukan dipaksa mengikuti keyword pencarian crawler.
5. **Kanonikalisasi Aktor Bebas False-Merge (`canonicalize_actors`):**
   - Menghapus gelar akademik/jabatan (termasuk `Ing.`), mempertahankan akronim/inisial (`WALHI`, `Retno LP Marsudi`), memblokir merge pasangan (`dan`/`&`/`/`), mencegah merge orang tua↔anak (`Zulkifli Hasan` ≠ `Putri Zulkifli Hasan`), melarang fuzzy 1-token, dan memakai aturan ketat `_damerau_le1()` (`0` false-merge pada audit 3.847 baris aktor nyata).
6. **Grounding Verbatim `COLLAPSED_WHITESPACE`:**
   - Menambahkan fallback pencocokan teks hasil scraping yang kehilangan spasi (mis. `energinuklirdifokuskan`).
7. **Multi-Key Pool, Progress Timestamped & Batch API Export:**
   - `run_v4_full.py` mendukung rotasi multi-API key dari `.env`, checkpoint incremental per-batch, serta log progress tiap 30 detik (`progress_status.json` & `progress_log.jsonl`).
   - `export_gemini_batch_jsonl()` mengekspor JSONL untuk run offline Gemini Batch API.

## Hasil Run Penuh (20.205 Artikel) & Evaluasi Gold Set

### Gold Set (42 Artikel, `news baru - News fixx.csv`)
| Metrik | DB Lama (42) | V4 (`gemini-3.1-flash-lite`) |
| :--- | :---: | :---: |
| Confusion Matrix (TP/FP/TN/FN) | 30 / 3 / 9 / 0 | **29 / 0 / 12 / 1** |
| **Precision** | 90,91% | **100,00%** |
| **Recall** | 100,00% | **96,67%** *(1 FN hanya artikel PLTM mikrohidro)* |
| **F1-Score** | 95,24% | **98,31%** |
| **Grounded Evidence** | 41/41 (100%) | **42/42 (100%)** |

### Full Dataset (`news_dataset.csv` — 20.205 Artikel)
- **Durasi:** `3.889,3s` (1 jam 4 menit 49 detik) menggunakan 12 API key (`max_workers=6`).
- **Stage 1A (Filter Lokal, 0 token):** `13.800` ditolak (`68,3%`).
- **Stage 1B (Gemini):** `2.930` ditolak / **`3.475` relevan**.
- **Stage 2 (Aktor & Stance):** **`4.443` baris pernyataan**, **`1.585` aktor kanonik unik**.
- **Verbatim Grounding (`start_char >= 0`):** **`4.419 / 4.443 (99,46%)`**.
- **Konsolidasi Topik:** `25` topik mentah → **`10` topik kanonik**.
- **TSE Decoupling (`target_energy != target_topic`):** **`870 / 4.443 (19,6%)`** pernyataan terpisah dari keyword crawler.

## Data Output & Checkpoint (Google Drive)

Folder baru V4 di Google Drive (`CapstoneRAP_NewsPipeline/v4_full_2026-12-24`):
- **https://drive.google.com/drive/folders/1GMySe4d5y1UfX10gZzQIr72pdyLFscF7**

Isi folder:
- `outputs/` — `news_pipeline_master_output__gemini-3.1-flash-lite__v4_full.csv`, `news_stance_database__gemini-3.1-flash-lite__v4_full.db`, `ref_labeler.csv`, `bronze_news_articles.csv`, `gold_news_actor_stances.csv`
- `checkpoints/` — `relevancy_checkpoint.csv`, `actors_checkpoint.csv`, `progress_status.json`, `progress_log.jsonl`
- `README_DATA_V4.md` — ringkasan dataset dan skema

Detail kontrak integrasi dengan backend/frontend SentimentLens ada di [`WEB_INTEGRATION_CONTRACT.md`](WEB_INTEGRATION_CONTRACT.md).

## Quickstart Menjalankan Lokal

1. Buat file `.env` sendiri di root repo (**jangan pernah di-commit**):
   ```env
   GEMINI_API_KEYS=key1,key2,key3
   ```
   *(atau `GEMINI_API_KEY_1=...`, `GEMINI_API_KEY_2=...`, dst.)*
2. Pastikan `news_dataset.csv` ada di root repo (unduh dari Google Drive `CapstoneRAP_NewsPipeline`).
3. Jalankan unit test (0 kuota API):
   ```bash
   cd news_pipeline_and_db && python -m unittest discover -s tests -v
   ```
4. Jalankan benchmark offline (0 kuota API):
   ```bash
   python news_pipeline_and_db/benchmark_token_optimization_v2.py
   ```
5. Jalankan full pipeline dengan auto-resume & progress timestamped:
   ```bash
   python -u news_pipeline_and_db/run_v4_full.py
   ```
   Atau gunakan notebook [`Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb`](Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb) di Google Colab.

## Daftar File di `news_pipeline_and_db/`

- `news_pipeline_service.py` — inti pipeline V4 (filter, prompt, retry multi-key, TSE, topic consolidation, actor canonicalization, SQLite/CSV/Batch JSONL export).
- `run_v4_full.py` — runner 20K lokal dengan checkpoint per-batch & snapshot progress 30 detik.
- `Relevancy_Pipeline_NLP_News_Comment_Full_WebReady.ipynb` — notebook Colab yang memanggil `news_pipeline_service.py`.
- `benchmark_token_optimization_v2.py` — benchmark offline recall Stage 1A & preservasi verbatim Stage 2.
- `tests/test_news_pipeline.py` — 34 unit test offline (0 kuota API).
- `WEB_INTEGRATION_CONTRACT.md` — kontrak integrasi schema & endpoint untuk `integration/all`.
- `UPDATE_NOTES_V4.md` — catatan pembaruan ini.
- `news baru - News fixx.csv` — dataset evaluasi gold set (42 artikel).

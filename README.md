# Proyek Capstone Kelas RAP | Analisis Sentimen & Stance PLTU vs PLTN

**Mata Kuliah:** PACS262525 | Proyek Capstone Kelas RAP  
**Dosen:** Rifki Afina Putri, S.T., M.S., Ph.D.  
**Program Studi:** Ilmu Komputer, FMIPA, Universitas Gadjah Mada

## Tim

- **Adzrha Auryn Alius** — 24/533582/PA/22594
- **Gilbert Nathaniel** — 24/533877/PA/22623
- **Danar Fathurahman** — 24/538200/PA/22828
- **Jessy Marcia Anabel** — 24/538431/PA/22846
- **Mikail Achmad** — 24/542370/PA/23026
- **Evan Razzan Adytaputra** — 24/545257/PA/23166

## Ringkasan Proyek

Indonesia saat ini berada dalam masa transisi energi: sekitar 55-60% pasokan listrik nasional masih bergantung pada PLTU berbasis batu bara, sementara pemerintah mulai merintis PLTN sebagai opsi energi rendah karbon menuju target Net Zero Emission 2060, dengan target operasi komersial PLTN pertama pada 2032.

Pergeseran ini memunculkan polarisasi opini publik, baik pada kolom komentar YouTube maupun pada framing penulis artikel berita terhadap penerimaan PLTU dan PLTN. Sulit menemukan gambaran umum yang komprehensif dari opini yang tersebar dan terpolarisasi ini.

**Tujuan proyek:** mengidentifikasi dan membandingkan kecenderungan sentimen publik Indonesia terhadap PLTU dan PLTN, berdasarkan:

1. Opini pada kolom komentar video YouTube (pro, kontra, atau netral), dan
2. Posisi/stance penulis pada artikel berita nasional (mendukung, menolak, atau netral).

Hasil analisis ditujukan sebagai bahan pertimbangan bagi pemegang kebijakan serta peneliti dalam memahami penerimaan masyarakat terhadap arah transisi energi Indonesia.

## Produk yang Dikembangkan

Situs web dashboard analisis sentimen interaktif dengan fitur:

**Live:** [capstonerap2026.vercel.app](https://capstonerap2026.vercel.app)

- **Pengumpulan & Analisis Data**: crawling artikel berita dan komentar YouTube, diproses dengan NLP/LLM untuk sentiment analysis dan stance detection.
- **Dashboard Analisis Sentimen**: visualisasi distribusi sentimen positif/netral/negatif (komentar YouTube) dan posisi mendukung/netral/menolak (artikel berita), beserta topik-topik pokok yang banyak dibahas.
- **Filter Topik & Periode Waktu**: pengguna dapat memilih objek analisis (PLTU atau PLTN) serta rentang waktu publish komentar/artikel.
- **Perbandingan PLTU vs PLTN**: perbandingan hasil sentimen dan frame penulis antar kedua jenis pembangkit.

## Metodologi

Proyek ini menggunakan dua pendekatan analisis berbeda sesuai karakteristik masing-masing sumber teks:

### Komentar YouTube

- **Sentiment analysis**: komentar bersifat singkat, informal, dan sarat opini personal sehingga cocok dianalisis sentimennya secara langsung (label: `positive` / `negative` / `neutral`) dengan model yang relatif ringan secara komputasi.
- **Stance detection**: dilakukan juga pada komentar (label: `oppose` / `support` / `neutral`), dengan hasil sentiment analysis dipakai sebagai fitur penunjang.

### Artikel Berita

- Artikel berita dominan netral dan objektif, sehingga sentiment analysis langsung kurang efektif untuk teks yang panjang seperti ini.
- Sebagai gantinya, tim melakukan **ekstraksi aktor** terlebih dahulu, lalu **stance detection per aktor** melalui kutipan dan konteks tindakan aktor dalam berita.
- Output: `aktor`, `stance` (`oppose` / `support` / `neutral`), dan `bukti` (potongan teks pendukung agar hasil bisa ditelusuri ke isi artikel asli).

**Arsitektur pipeline:** Crawling → Preprocessing/Feature Engineering → Analisis Sentimen/Stance → Dashboard.
Flowchart lengkap tersedia di tautan Miro pada bagian [Dokumen & Tautan Penting](#dokumen--tautan-penting).

## Sumber Data

Target awal proposal: **10 video YouTube terpilih** (komentar) + **50 artikel berita** dari 3 portal berita nasional.

| Sumber        | Jenis            | Lokasi Kode                                          | Status                                             |
| ------------- | ---------------- | ---------------------------------------------------- | -------------------------------------------------- |
| CNN Indonesia | Artikel berita   | [`crawler/cnnindonesia/`](crawler/cnnindonesia/)     | Aktif, lihat [Status Saat Ini](#status-saat-ini)   |
| Detik         | Artikel berita   | [`crawler/detik/`](crawler/detik/)                   | Selesai, lihat [Status Saat Ini](#status-saat-ini) |
| Kompas        | Artikel berita   | [`crawler/kompas/`](crawler/kompas/)                 | Aktif, lihat [Status Saat Ini](#status-saat-ini)   |
| YouTube       | Video + komentar | [`crawler/youtubecomment/`](crawler/youtubecomment/) | Selesai, lihat [Status Saat Ini](#status-saat-ini) |

Semua sumber menggunakan kata kunci seputar PLTN, PLTU, energi nuklir, dan transisi energi Indonesia agar cakupan topik konsisten antar sumber.

## Struktur Tim & Pembagian Peran

Pelaksanaan proyek dibagi menjadi dua subtim berdasarkan objek riset, masing-masing dengan PIC yang memahami karakteristik data dan kebutuhan sistemnya, namun pengembangan tetap terintegrasi.

| Subtim   | Anggota                                       |
| -------- | --------------------------------------------- |
| **PLTN** | Danar Fathurahman, Mikail Achmad, Evan Razzan |
| **PLTU** | Gilbert Nathaniel, Jessy Marcia, Adzrha Auryn |

**Fase 1: Pengembangan Data & Model** (sebelum UTS, Agustus–Oktober):

| Peran           | Tanggung Jawab                                          | PLTN        | PLTU            |
| --------------- | ------------------------------------------------------- | ----------- | --------------- |
| Data Engineer   | Data pipeline, crawling, pengolahan awal, basis data    | Danar, Evan | Jessy, Adzrha   |
| NLP Engineer    | Sistem & evaluasi sentiment analysis / stance detection | Miko, Evan  | Gilbert, Adzrha |
| Project Manager | Koordinasi & pemantauan target per subtim               | Danar, Miko | Gilbert         |

**Fase 2: Pengembangan & Integrasi Sistem** (setelah UTS, Oktober–November): Front-end Developer, Back-end Developer (seluruh anggota), Project Manager (Danar dan Miko untuk PLTN; Gilbert untuk PLTU) untuk integrasi dashboard.

## Struktur Direktori

```
CapstoneRAP2026/
├── README.md
├── AGENTS.md               # Panduan untuk agen/kontributor otomatis
├── crawler/                # Scraper 4 sumber data
│   ├── query_config.py     # Shared config: kata kunci PLTN/PLTU/UMUM + rentang tahun
│   ├── merge_articles.py   # Gabungkan artikel CNN+Detik+Kompas -> data/articles_merged.json/.csv
│   ├── cnnindonesia/       # Scraper artikel CNN Indonesia
│   ├── detik/              # Scraper artikel Detik (production-grade)
│   ├── kompas/             # Scraper artikel Kompas (2 tahap: cari URL, lalu ambil isi)
│   └── youtubecomment/     # Scraper video + komentar YouTube
├── backend/                # API FastAPI (Postgres/Supabase)
│   ├── main.py             # Endpoint dashboard + settings
│   ├── auth.py             # Guard admin token
│   ├── credentials.py      # Endpoint kredensial API terenkripsi
│   ├── db.py               # Connection pool Postgres
│   ├── pipelines.py        # Endpoint pipeline/run
│   ├── schema.sql          # Dump skema Supabase (referensi, bukan migrasi)
│   ├── tests/              # Unit test logika backend
│   ├── requirements.txt
│   └── env.example
├── frontend/               # Dashboard Next.js 16 (App Router)
│   ├── src/app/            # Route: /, /loading, /dashboard, /data, /request, /api/*
│   ├── src/components/     # UI per tahap
│   └── src/lib/            # Filter, dataset, proxy backend
├── nlp/                    # Pipeline & evaluasi relevansi/stance/sentiment
│   ├── relevance/
│   ├── stance/
│   ├── sentiment/
│   └── shared/
└── news_pipeline_and_db/   # Snapshot SQLite + notebook pipeline berita
```

`backend/` membaca langsung database Postgres (Supabase) yang berisi hasil crawling dan anotasi. Skema database didokumentasikan sebagai dump referensi di [`backend/schema.sql`](backend/schema.sql); tidak ada migrasi atau data di repo sehingga database tidak bisa dibangun ulang hanya dari repo. `frontend/` mengambil data lewat route server `/api/dashboard` dan `/api/dataset`, lalu meneruskannya ke `BACKEND_URL`. `nlp/` berisi pipeline evaluasi offline, bukan service produksi; detailnya ada di [`nlp/README.md`](nlp/README.md). `news_pipeline_and_db/` menyimpan snapshot SQLite 42 artikel + notebook Colab final untuk pipeline berita, dan bukan database yang dipakai API.

Kata kunci pencarian & rentang tahun (`START_YEAR`/`END_YEAR`) untuk keempat crawler didefinisikan satu kali di [`crawler/query_config.py`](crawler/query_config.py), supaya keempatnya konsisten menyasar topik PLTN/PLTU/UMUM yang sama dan tidak lagi terpisah-pisah.

Artikel berita dari CNN, Detik, dan Kompas bisa digabung jadi satu file dengan skema kolom seragam (`source`, `url`, `title`, `date`, `keyword`, `target`, `author`, `tags`, `content`) lewat [`crawler/merge_articles.py`](crawler/merge_articles.py) — baca langsung dari cache tiap sumber jadi aman dijalankan ulang kapan saja, termasuk saat crawler masih jalan. YouTube tidak ikut digabung karena unit datanya beda (komentar per video, bukan artikel); outputnya tetap terpisah di `crawler/youtubecomment/data/`.

### [`crawler/cnnindonesia/`](crawler/cnnindonesia/)

**[`scrape_cnn.py`](crawler/cnnindonesia/scrape_cnn.py)** — scraper satu file berbasis pencarian CNN (`?query=...&page=N`):

- Paginasi otomatis sampai hasil habis (dibatasi `MAX_PAGES_PER_KEYWORD` sebagai jaring pengaman).
- **Resumable per artikel**: cache JSONL ([`cnn_energy_cache.jsonl`](crawler/cnnindonesia/cnn_energy_cache.jsonl)) menyimpan tiap artikel begitu berhasil, sehingga proses bisa dihentikan dan dilanjutkan kapan saja tanpa scraping ulang.
- **Checkpoint per kata kunci** (`cnn_completed_keywords.json`): kata kunci yang sudah tuntas semua halaman + artikelnya ditandai selesai, jadi restart tidak perlu mengulang paginasi dari kata kunci yang sudah beres. File hasil (`hasil_scraping_cnn_attempt2.json`/`.csv`) otomatis di-refresh tiap satu kata kunci tuntas.
- **Auto-recovery browser** (`ResilientCrawler`): kalau browser Chromium di baliknya mati (crash/connection closed) 5 kali berturut-turut, sesi browser dibuat ulang otomatis tanpa menghentikan crawl.
- **Mode paralel** lewat `--shard N --shards M`: jalankan beberapa proses sekaligus, masing-masing menggarap sebagian kata kunci (lihat [Cara Menjalankan Crawler](#cara-menjalankan-crawler)). Tiap proses punya cache/checkpoint/output sendiri (`_shardN` suffix), digabung otomatis oleh `merge_articles.py`.
- Retry + backoff eksponensial untuk kegagalan jaringan/anti-bot.
- **Filter rentang tahun** (`START_DATE`/`END_DATE`, dari `crawler/query_config.py`) — artikel di luar rentang dilewati sebelum halamannya dibuka (tahun ditebak dari ID artikel di URL), lalu dicek ulang dengan tanggal asli.
- Output akhir: [`hasil_scraping_cnn_attempt2.json`](crawler/cnnindonesia/hasil_scraping_cnn_attempt2.json) & `.csv`, tiap artikel berisi `url`, `judul`, `tanggal`, `isi`, `kata_kunci`, `target` (label `PLTN`/`PLTU`/`UMUM` untuk anotasi sentimen).

### [`crawler/detik/`](crawler/detik/)

Scraper modular production-grade dengan pemisahan tanggung jawab per file:

| File                                       | Fungsi                                                                                                                         |
| ------------------------------------------ | ------------------------------------------------------------------------------------------------------------------------------ |
| [`config.py`](crawler/detik/config.py)     | Konfigurasi terpusat: kata kunci & rentang tahun (dari `crawler/query_config.py`), limit halaman, user-agent pool, path output |
| [`crawler.py`](crawler/detik/crawler.py)   | Fetcher async (aiohttp) dengan rotasi User-Agent, retry, dan cooldown otomatis 5 menit saat terdeteksi anti-bot/Cloudflare     |
| [`parser.py`](crawler/detik/parser.py)     | Ekstraksi judul/tanggal/isi/tag, filter artikel berdasarkan kemunculan kata kunci (regex word-boundary) & rentang tahun        |
| [`storage.py`](crawler/detik/storage.py)   | Cache JSONL append-only, thread-safe, resumable                                                                                |
| [`exporter.py`](crawler/detik/exporter.py) | Konversi cache JSONL → CSV & JSON array (streaming, hemat memori)                                                              |
| [`main.py`](crawler/detik/main.py)         | Entry point: jalankan crawler lalu ekspor otomatis                                                                             |

### [`crawler/kompas/`](crawler/kompas/)

Scraper dua tahap berbasis `crawl4ai`, resumable di tiap tahap:

| File                                                    | Fungsi                                                                                                                                                                                                                                                                                                                  |
| ------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [`config.py`](crawler/kompas/config.py)                 | Selector CSS pencarian & artikel, builder URL pencarian dengan filter tanggal                                                                                                                                                                                                                                           |
| [`step1_search.py`](crawler/kompas/step1_search.py)     | Kumpulkan judul + URL artikel per kata kunci per tahun (dari `crawler/query_config.py`) → `data/urls.json`. **Checkpoint per kata kunci** (`data/completed_keywords.json`): hasil disimpan tiap satu kata kunci tuntas semua tahun, bukan cuma di akhir, jadi restart lanjut dari kata kunci terakhir yang belum tuntas |
| [`step2_articles.py`](crawler/kompas/step2_articles.py) | Ambil isi lengkap tiap URL hasil step 1 → `data/articles.json`                                                                                                                                                                                                                                                          |

### [`crawler/youtubecomment/`](crawler/youtubecomment/)

| File                                                          | Fungsi                                                                                                                                                                                                                                                                   |
| ------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| [`config.py`](crawler/youtubecomment/config.py)               | Kata kunci pencarian (dari `crawler/query_config.py`), limit video/komentar per kata kunci, path output                                                                                                                                                                  |
| [`scraper.py`](crawler/youtubecomment/scraper.py)             | `YouTubeSearcher` (via `yt-dlp`, pencarian `ytsearchN:`) untuk menemukan video, `CommentScraper` (via `youtube-comment-downloader`) untuk mengambil komentar; video di luar rentang tahun dilewati; state per-video disimpan agar video yang sudah selesai tidak diulang |
| [`exporter.py`](crawler/youtubecomment/exporter.py)           | Ekspor cache JSONL komentar → CSV & JSON array                                                                                                                                                                                                                           |
| [`main.py`](crawler/youtubecomment/main.py)                   | Entry point pipeline lengkap                                                                                                                                                                                                                                             |
| [`requirements.txt`](crawler/youtubecomment/requirements.txt) | `yt-dlp`, `youtube-comment-downloader`, `dateparser`                                                                                                                                                                                                                     |

## Cara Menjalankan Crawler

Di Windows, set dulu `PYTHONIOENCODING=utf-8` sebelum menjalankan crawler manapun (`export PYTHONIOENCODING=utf-8` di Git Bash / `$env:PYTHONIOENCODING="utf-8"` di PowerShell) — tanpa ini, proses bisa crash kalau ada karakter unicode (mis. simbol panah dari pesan error) yang tidak didukung encoding default console Windows.

```bash
# CNN Indonesia (satu proses)
cd crawler/cnnindonesia
python scrape_cnn.py

# CNN Indonesia (mode paralel, lebih cepat) - jalankan tiap baris di terminal terpisah
cd crawler/cnnindonesia
python scrape_cnn.py --shard 0 --shards 3
python scrape_cnn.py --shard 1 --shards 3
python scrape_cnn.py --shard 2 --shards 3

# Detik
cd crawler/detik
python main.py

# Kompas
cd crawler/kompas
python step1_search.py    # tahap 1: kumpulkan URL
python step2_articles.py  # tahap 2: scrape isi artikel

# YouTube (video + komentar)
cd crawler/youtubecomment
pip install -r requirements.txt
python main.py

# Gabungkan artikel CNN+Detik+Kompas jadi satu file (bisa dijalankan ulang kapan saja,
# otomatis membaca hasil semua shard CNN kalau mode paralel dipakai)
cd crawler
python merge_articles.py
```

## Menjalankan Dashboard (Backend + Frontend)

Prasyarat: Python 3.12+ dan Node.js >= 20.9.

### Backend

```bash
cd backend
python3 -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp env.example .env              # isi DATABASE_URL, DEFAULT_LABELER, ADMIN_TOKEN, ENCRYPTION_KEY
uvicorn main:app --reload --port 8000
```

`DATABASE_URL` memakai connection string Postgres/Supabase. `ADMIN_TOKEN` melindungi endpoint perubahan settings/credentials/pipeline, dan `ENCRYPTION_KEY` harus sama dengan yang dipakai `nlp/worker.py`. Jangan menaruh komentar `#` di belakang nilai — `python-dotenv` ikut membacanya sebagai bagian nilai.

Test backend: `python -m unittest discover -s tests`.

Cek: `curl http://127.0.0.1:8000/api/health` -> `{"ok":true}`.

### Frontend

```bash
cd frontend
npm install
npm run dev
```

Buka <http://localhost:3000>. Route API frontend meneruskan request ke `BACKEND_URL` (default `http://127.0.0.1:8000`). Untuk backend lain, buat `frontend/.env.local`:

```bash
BACKEND_URL=http://127.0.0.1:8000
```

Build dan lint: `npm run build` dan `npm run lint`.

## Deployment

Dashboard produksi:

- Frontend: https://capstonerap2026.vercel.app
- Backend: https://capstonerap2026-api.vercel.app

Keduanya di-deploy di Vercel dari branch `integration/all` (bukan `main`):

| Project Vercel        | Root Directory | Framework | Environment Variables             |
| --------------------- | -------------- | --------- | --------------------------------- |
| `capstonerap2026`     | `frontend`     | Next.js   | `BACKEND_URL`                                                       |
| `capstonerap2026-api` | `backend`      | FastAPI   | `DATABASE_URL`, `DEFAULT_LABELER`, `ADMIN_TOKEN`, `ENCRYPTION_KEY` |

Push ke `integration/all` otomatis memicu deployment produksi kedua project. Deploy manual dari root repo:

```bash
vercel deploy --prod --project capstonerap2026-api --scope danarfthrs-projects
vercel deploy --prod --project capstonerap2026 --scope danarfthrs-projects
```

Jangan deploy dari dalam `backend/`: root directory project sudah `backend`, sehingga Vercel mencari `backend/backend`. Detail batasan dan gotcha ada di [`AGENTS.md`](AGENTS.md).

## Dokumen & Tautan Penting

- **Proposal Project Capstone:** https://docs.google.com/document/d/1G4KeM_Ei9nYRxofEf8R7oo43xJtqxHpURBiQHXzrsYw/edit?usp=sharing_
- **Timeline / Gantt Chart (Google Sheets):** https://docs.google.com/spreadsheets/d/1uUyMNYzIS8GGlzlv8sgwmwW2dDUcrbSpzC-fXN0Dld4/edit?usp=sharing
- **Flowchart Arsitektur Sistem (Miro):** https://miro.com/app/board/uXjVHoqqU-U=/
- **Panduan agen/kontributor:** [`AGENTS.md`](AGENTS.md)
- **Frontend:** [`frontend/README.md`](frontend/README.md)
- **NLP:** [`nlp/README.md`](nlp/README.md)

## Status Saat Ini

_Update terakhir: 23 November 2026._

- **Data**: 18.665 artikel berita gabungan dari CNN Indonesia (10.731), Kompas (5.284), dan Detik (2.650), plus 74.259 komentar YouTube. File hasil ada di `crawler/data/` dan `crawler/youtubecomment/data/`.
- **NLP**: pipeline relevansi, stance, dan sentiment untuk komentar YouTube sudah dievaluasi dan hasilnya tersimpan di [`nlp/`](nlp/README.md). Pipeline berita (relevansi + ekstraksi aktor + stance) terdokumentasi di [`news_pipeline_and_db/`](news_pipeline_and_db/).
- **Backend**: API FastAPI live di Vercel, membaca database Postgres/Supabase dan menyajikan endpoint dashboard, dataset, komentar, stance berita, settings, pipeline, dan credentials.
- **Frontend**: dashboard Next.js live di Vercel dengan halaman landing, filter, loading, dashboard, data view, dan halaman request untuk model yang belum dianalisis.
- **Deployment**: branch produksi `integration/all`; push ke branch itu otomatis men-deploy frontend dan backend.

> Tolong untuk status selalu diupdate setiap minggu ya ges ya :)

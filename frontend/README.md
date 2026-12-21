# SentimentLens — Frontend & Dashboard

Aplikasi web (Next.js) untuk menampilkan analisis sentimen & stance publik terhadap PLTU dan PLTN.
Landing page, pop-up filter, layar loading, dan dashboard semuanya ada di **satu aplikasi** ini.

**Live:** [capstonerap2026.vercel.app](https://capstonerap2026.vercel.app)

## Menjalankan

Prasyarat: Node.js >= 20.9 dan backend FastAPI di `http://127.0.0.1:8000` (lihat [`../backend/`](../backend/) dan [`../README.md`](../README.md)).

```bash
cd frontend
npm install
npm run dev
```

Buka <http://localhost:3000>.

Route API frontend meneruskan request ke `BACKEND_URL` (default `http://127.0.0.1:8000`). Untuk memakai backend lain, buat `frontend/.env.local`:

```bash
BACKEND_URL=http://127.0.0.1:8000
```

## Alur halaman

```
[1] LANDING  ──klik "Start Analysis"──▶  [2] POP-UP  ──"Apply Selection"──▶  [3] LOADING  ──100%──▶  [4] DASHBOARD  ──"View Data"──▶  [5] DATA VIEW
     /                                     (di atas /)                         /loading?…               /dashboard?…                    /data?…

[2] POP-UP (model belum pernah dianalisis) ──▶ /request?provider=…&model=…  (halaman info, belum mengantre job)
```

Filter yang dipilih di pop-up (PLTU/PLTN, platform, rentang waktu) dibawa lewat **query string**,
misalnya `/dashboard?types=pltu&platforms=youtube&range=3m`. Jadi dashboard bisa di-refresh atau
dibagikan tanpa kehilangan filter. Kalau `types` kosong, PLTU dan PLTN dua-duanya ditampilkan.
Halaman `/request` hanya menampilkan ringkasan pilihan; saat ini belum mengirim permintaan ke worker.

## Letak kode

| Tahap | Route (URL) | File route (`src/app/`) | Komponen & style (`src/components/`) |
| --- | --- | --- | --- |
| **[1] Landing** | `/` | `page.js` | `landing/LandingPage.js`, `landing/landing.module.css` |
| **[2] Pop-up** | (modal di `/`) | — | `popup/AnalysisFilterModal.js`, `popup/popup.module.css` |
| **[3] Loading** | `/loading` | `loading/page.js` | `loading/LoadingScreen.js`, `loading/loading.module.css` |
| **[4] Dashboard** | `/dashboard` | `dashboard/page.js` | `dashboard/*` (lihat di bawah) |
| **[5] Data View** | `/data` | `data/page.js` | `dataview/*` (tabel YouTube & News + Export CSV) |
| **Request** | `/request` | `request/page.js` | `request/RequestReceived.js`, `request/request.module.css` |
| API data | `/api/dashboard`, `/api/dataset` | `api/dashboard/route.js`, `api/dataset/route.js` | proxy ke backend (`src/lib/backend.js`) |
| API model | `/api/models`, `/api/validate-key` | `api/models/route.js`, `api/validate-key/route.js` | daftar model default + validasi API key provider |

```
src/
├── app/                              ← ROUTE: tiap folder = satu URL. File di sini dibuat setipis mungkin.
│   ├── layout.js                     ← root layout: font Inter, metadata, import globals.css
│   ├── globals.css                   ← design token (warna, spasi, font) + reset, dipakai SEMUA halaman
│   ├── page.js                       ← [1]+[2] "/"          → <LandingPage />
│   ├── loading/page.js               ← [3]     "/loading"   → <LoadingScreen />
│   ├── dashboard/page.js             ← [4]     "/dashboard" → <DashboardPage />
│   ├── data/page.js                  ← [5]     "/data"      → <DataViewPage />
│   ├── request/page.js               ←         "/request"   → <RequestReceived />
│   ├── api/dashboard/route.js        ← GET /api/dashboard → proxy ke backend
│   ├── api/dataset/route.js          ← GET /api/dataset   → proxy ke backend (baris Data View)
│   ├── api/models/route.js           ← GET /api/models    → daftar model default
│   └── api/validate-key/route.js     ← POST /api/validate-key → cek API key provider
│
├── components/                       ← TAMPILAN: dikelompokkan per tahap alur
│   ├── layout/
│   │   ├── PageShell.js              ← kerangka bersama landing, loading & request: background, navbar, footer
│   │   └── layout.module.css
│   ├── landing/
│   │   ├── LandingPage.js            ← [1] hero + tombol "Start Analysis", membuka pop-up
│   │   └── landing.module.css
│   ├── popup/
│   │   ├── AnalysisFilterModal.js    ← [2] pilih PLTU/PLTN, platform, tanggal, quick select, model
│   │   ├── modelConfig.js            ← katalog provider/model + simpan pilihan di sessionStorage
│   │   └── popup.module.css
│   ├── loading/
│   │   ├── LoadingScreen.js          ← [3] progress bar, lalu redirect ke dashboard
│   │   └── loading.module.css
│   ├── dashboard/
│       ├── DashboardPage.js          ← [4] ambil data API, atur state loading/error, render section
│       ├── DashboardHeader.js        ← header sticky: logo, tombol PLTU/PLTN, tombol aksi (dipakai juga di Data View)
│       ├── AnalysisSection.js        ← satu blok lengkap per jenis pembangkit (dipakai PLTU & PLTN)
│       ├── Card.js                   ← <Card> & <Badge>, elemen dasar semua kartu
│       ├── DistributionCard.js       ← bar Sentiment Distribution / Stance Distribution
│       ├── RankedListCard.js         ← Top Discussion Topics / Top Actor (dropdown Top Negative…)
│       ├── StanceSources.js          ← porsi & breakdown per sumber (YouTube/News)
│       ├── TopActorDetail.js         ← daftar berita per aktor + stance
│       ├── MostDiscussedTopics.js    ← tabel topik spesifik + visibility
│       ├── SentimentStanceBreakdown.js ← tabel komentar/berita + pagination
│       ├── ModelInfo.js              ← info model LLM yang dipakai
│       └── dashboard.module.css
│   ├── dataview/
│       ├── DataViewPage.js           ← [5] ambil /api/dataset, state filter per section, Export CSV
│       ├── DatasetSection.js         ← judul + total corpus + bar filter + tabel per platform
│       ├── DatasetTable.js           ← kartu tabel + jumlah entri + pagination
│       └── dataview.module.css
│   └── request/
│       ├── RequestReceived.js        ← halaman /request untuk model yang belum dianalisis
│       └── request.module.css
│
└── lib/
    ├── analysisFilter.js             ← opsi filter + konversi filter ⇄ query string
    ├── backend.js                    ← proxy route API ke BACKEND_URL
    ├── dataset.js                    ← filter baris (search/sentimen/stance) + Export CSV untuk Data View
    └── useSectionNav.js              ← tombol PLTU/PLTN di header: scroll + tanda aktif
```

## Aturan supaya tetap rapi

- **`src/app/` hanya untuk route.** Isi tampilan ditaruh di `src/components/<tahap>/`.
- **Style pakai CSS Modules** (`*.module.css`) per tahap, jadi nama class tidak bentrok antarhalaman.
- **Warna, spasi, dan font diambil dari token** di `src/app/globals.css` (`var(--color-…)`).
  Warna sentimen/stance juga ada di sana (`--color-negative`, `--color-positive`, dst.).
- **Opsi filter cuma didefinisikan di `src/lib/analysisFilter.js`.** Kalau mau menambah pilihan
  (misalnya platform baru), cukup ubah di file itu; pop-up dan dashboard ikut menyesuaikan.
- **Data dari backend lewat `src/lib/backend.js`.** Route `/api/dashboard` dan `/api/dataset`
  hanya memanggil `proxyToBackend`; alamat backend diatur oleh `BACKEND_URL`, bukan hardcoded di
  route. `/api/models` dan `/api/validate-key` adalah handler lokal untuk pemilih model.
  Proxy hanya meneruskan `types`, `platforms`, `range`, `from`, `to`, `labeler`, dan `limit`;
  tambahkan key baru di `FILTER_KEYS` kalau menambah filter.
- **Bentuk response mengikuti backend:** `/api/dashboard` mengembalikan `{ pltu: {...}, pltn: {...} }`
  dan `/api/dataset` mengembalikan `{ pltu: { youtube: [...], news: [...] }, ... }`.

## Deployment

Frontend produksi: <https://capstonerap2026.vercel.app>

Project Vercel, environment variable, dan perintah deploy ada di bagian [Deployment pada README utama](../README.md#deployment). Gotcha deployment ada di [`../AGENTS.md`](../AGENTS.md).

# SpectreMotion

Aplikasi otomatisasi untuk memotong video horizontal panjang menjadi klip vertikal 9:16 (siap untuk TikTok, Instagram Reels, dan YouTube Shorts). Seluruh pipeline berjalan secara mandiri (self-hosted) dengan transkripsi kata demi kata (Whisper), analisis momen viral (LLM), pelacakan wajah (OpenCV), subtitle karaoke dinamis, dan banner hook pembuka.

<!-- [TEMPAT GAMBAR: BANNER / HERO PREVIEW] -->
<!-- Panduan: Letakkan tangkapan layar antarmuka utama di: docs/assets/hero-preview.png -->
<!-- Contoh: Tampilan web saat pengguna memasukkan link video YouTube atau preview hasil render -->

<img width="1535" height="897" alt="image" src="https://github.com/user-attachments/assets/7f33b9ab-dddf-404a-9716-97a865fb7aea" />


---

## Daftar Isi
- [Gambaran Umum](#gambaran-umum)
- [Fitur Utama](#fitur-utama)
- [Alur Kerja Pipeline](#alur-kerja-pipeline)
- [Persyaratan Sistem](#persyaratan-sistem)
- [Instalasi dan Menjalankan](#instalasi-dan-menjalankan)
  - [Persiapan Lingkungan](#persiapan-lingkungan)
  - [Menjalankan Web Dashboard](#menjalankan-web-dashboard)
  - [Menjalankan Bot Telegram](#menjalankan-bot-telegram)
  - [Menjalankan Worker Terpisah](#menjalankan-worker-terpisah)
- [Editor Klip dan Pratinjau Interaktif](#editor-klip-dan-pratinjau-interaktif)
- [Kustomisasi Gaya Hook Langsung di Preview](#kustomisasi-gaya-hook-langsung-di-preview)
- [Konfigurasi Environment (.env)](#konfigurasi-environment-env)
- [Sistem Campaign](#sistem-campaign)
- [Deployment](#deployment)
- [Pengujian](#pengujian)
- [Struktur Repositori](#struktur-repositori)

---

## Gambaran Umum

SpectreMotion adalah **Local-First AI Shorts Workstation** (alternatif self-hosted untuk layanan seperti 2short.ai atau Opus Clip). Aplikasi memproses input video dari URL YouTube, Google Drive, atau berkas lokal, mengekstrak audio, mendeteksi topik dan momen berpotensi viral menggunakan LLM, lalu merender klip siap unggah (`9:16`, `4:5`, atau `1:1`) lengkap dengan subtitle karaoke, banner judul pancingan (hook), watermark logo, dan BGM auto-ducking.

Aplikasi mendukung **Dual-Mode Runtime**:
- **Personal Mode (`SPECTRE_PERSONAL=1`, pre-aktif di `.env.example` & `MULAI_PERSONAL.bat`)**: Dirancang untuk workstation kreator tunggal; melewati login dan langsung membuka Workspace Cockpit (`/studio`).
- **Production Mode (`SPECTRE_PERSONAL=0`, fallback kode saat variabel tidak diset)**: Menyajikan landing page (`/`), autentikasi multi-user (`scrypt` + sesi ter-hash) di `/login`, serta isolasi kepemilikan sesi per pengguna (registrasi publik otomatis ditutup setelah akun admin pertama dibuat, kecuali `SPECTRE_ALLOW_REGISTER=1`).

---

## Fitur Utama

- **Workspace Cockpit (`/studio`)**: Omni-Bar Ingest 1-baris untuk URL YouTube/Drive maupun upload file lokal, galeri popover **17 preset gaya visual**, strip antrean aktif, pustaka sesi dengan pembersihan cache tuntas (*zero-leak*), serta **Sidebar Kanal YouTube Pantauan** dengan live search channel tanpa API key dan tombol 1-klik **Buat Klip**.
- **Transkripsi Kata demi Kata (Whisper) & Fast-Scan**: Ekstraksi ucapan dengan timestamp presisi tinggi per kata (`faster-whisper`) dan cache lokal berbasis signature file. Mendukung mode **Fast-Scan** (`FAST_SCAN_DEFAULT=1`) untuk menganalisis caption YouTube (VTT) terlebih dahulu dan mengunduh segmen video secara on-demand.
- **Deteksi Momen Viral (LLM)**: Menilai dan memilih bagian video terbaik berdasarkan 5 indikator virality (*hook strength, emotional intensity, shareability, clarity, payoff*). Menyertakan pembuatan caption dan hashtag siap pakai.
- **Studio Editor 3-Panel & Direct Canvas Manipulation (`/jobs/{job_id}`)**:
  - **Kanvas Interaktif Multi-Rasio (`9:16`, `4:5`, `1:1`)**: Drag & resize teks hook/subtitle langsung di kanvas, inline edit teks, panduan zona aman (TikTok/Reels/Shorts), serta deteksi & tombol tata rapi anti-tabrakan teks.
  - **Penyuntingan Lanjutan**: Pemotongan multi-segmen (*split at playhead* + FFmpeg concat), editor naskah kata per kata (cari/ganti, highlight warna ASS, auto-emoji viral), watermark logo overlay, BGM dengan auto-ducking (`-18dB`), serta potong jeda hening otomatis (*silence trim*).
  - **17 Preset & Brand Kit 1-Klik**: Mendukung gaya populer (Hormozi, CapCut Modern, Cyber Neon, Simple Boxy, Spoken, dll.) serta penyimpanan Brand Kit kustom (`data/brand_kits.json`) untuk diterapkan massal.
- **Face Tracking & Layout Video (OpenCV + FFmpeg)**: Pelacakan posisi wajah pembicara menggunakan OpenCV Haar Cascade serta dukungan mode tata letak (`portrait`, `landscape`, `background`, `split`) dan gerak kamera dinamis (`punch_in`, `ken_burns`, `pulse`, `drift`).
- **Antarmuka Ganda**: Tersedia dashboard web modern (dengan *embedded worker* bawaan secara default) dan integrasi bot Telegram untuk memproses video langsung lewat aplikasi pesan.

---

## Alur Kerja Pipeline

```
Sumber Video (YouTube / Upload Lokal)
        │
        ▼ (app/ingest/)
Pemeriksaan Metadata & Download Video
        │
        ▼ (app/media/transcriber.py)
Transkripsi Whisper (Word Timestamps) ──► Cache Transkrip (.json)
        │
        ▼ (app/media/analyzer.py)
Analisis AI & Scoring Momen Viral ◄── Aturan Campaign (Opsional)
        │
        ├─────────────────────────────────────────┐
        ▼ (Mode Kurasi / Edit)                    ▼ (Mode Render)
Katalog Klip & Live Editor                   Worker Pipeline
  - Pratinjau HP 9:16 (Subtitle & Hook)        - Face Tracking (OpenCV)
  - Kustomisasi font, warna, posisi            - Reframe & Dynamic Zoom (FFmpeg)
  - Edit caption & copywriting                 - Burn Subtitle (ASS) & Hook (Pillow)
        │                                         │
        └─────────────────► File Final (.mp4) ◄───┘
```

---

## Persyaratan Sistem

- **Sistem Operasi**: Windows 10/11, Linux (Ubuntu/Debian), atau macOS.
- **Python**: Versi 3.10 atau lebih baru.
- **FFmpeg & FFprobe**: Wajib terpasang dan dapat diakses dari terminal (PATH).
  - Windows: `winget install --id Gyan.FFmpeg -e`
  - Linux: `sudo apt update && sudo apt install -y ffmpeg`
  - macOS: `brew install ffmpeg`
- **Penyedia LLM**: Server lokal atau remote yang kompatibel dengan format OpenAI API (Ollama, vLLM, 9Router, atau API komersial).

---

## Instalasi dan Menjalankan

### Persiapan Lingkungan

```bash
# 1. Masuk ke direktori repositori
cd SpectreMotion

# 2. Buat virtual environment
python -m venv .venv

# 3. Aktifkan virtual environment
# Windows (PowerShell):
.\.venv\Scripts\Activate.ps1
# Linux / macOS:
source .venv/bin/activate

# 4. Pasang paket dependensi
pip install --upgrade pip
pip install -r requirements.txt

# 5. Siapkan berkas konfigurasi
cp .env.example .env
```

Sesuaikan nilai di dalam file `.env`, terutama alamat `LLM_BASE_URL` dan `LLM_MODEL`.

### Menjalankan Web Dashboard

**Windows (Instan):**
Cukup klik dua kali file `JALANKAN_WEB.bat`. Skrip ini akan memeriksa dependensi, memastikan port bersih, dan membuka browser secara otomatis.

**Terminal / CLI:**
```bash
uvicorn app.web:app --host 127.0.0.1 --port 8080 --reload
```
Buka peramban di: `http://127.0.0.1:8080`

<!-- [TEMPAT GAMBAR: WEB GENERATOR] -->
<!-- Panduan: Letakkan tangkapan layar form input video / halaman depan di: docs/assets/generator-page.png -->
<img width="1535" height="894" alt="image" src="https://github.com/user-attachments/assets/ef2de5c0-37bd-459c-b9ae-b691c0c28b0d" />

### Menjalankan Bot Telegram

Jika ingin menggunakan bot Telegram untuk memproses video:
```bash
# Windows (Instan): Klik JALANKAN_BOT.bat
# Atau via terminal:
python -m app.bot
```
Pastikan `TELEGRAM_BOT_TOKEN` telah diisi pada berkas `.env`.

### Menjalankan Worker Terpisah

Jika Anda menjalankan aplikasi di VPS dan ingin memisahkan proses web server dari worker rendering:
```bash
# Memproses antrean secara berkelanjutan:
python -m app.worker

# Memproses satu pekerjaan lalu berhenti:
python -m app.worker --once
```

---

## Editor Klip dan Pratinjau Interaktif

Ketika video selesai dianalisis, katalog klip akan menampilkan daftar potongan video terbaik. Klik **Atur & render** pada salah satu klip untuk membuka editor gaya:

<!-- [TEMPAT GAMBAR: EDITOR MODAL & PHONE PREVIEW] -->
<!-- Panduan: Letakkan tangkapan layar modal editor klip (frame HP dengan teks hook dan subtitle) di: docs/assets/editor-preview.png -->
<img width="1534" height="896" alt="image" src="https://github.com/user-attachments/assets/ab9f28d9-ec07-4d0a-8ec8-f8d6ef4394be" />

<img width="1535" height="885" alt="image" src="https://github.com/user-attachments/assets/f770820e-2aba-488e-a2b2-f32043403a32" />


1. **Kanvas HP Real-Time**: Memutar video klip 480p instan tanpa proses render ulang.
2. **Pratinjau Hook**: Menampilkan banner judul pancingan di bagian atas frame (otomatis tampil pada 0s-3s pemutaran). Anda dapat mengedit teks hook langsung dari form editor.
3. **Pratinjau Subtitle**: Menampilkan kata yang sedang aktif dengan highlight warna dan animasi bounce/slide.
4. **Posisi Drag-and-Drop**: Geser subtitle langsung di layar untuk menentukan penempatan atas, tengah, atau bawah.
5. **Kontrol Suara**: Tombol speaker untuk mendengarkan audio saat menyetel teks.
6. **Kirim Render**: Tombol untuk memproses klip final 1080x1920 ke disk.

---

## Kustomisasi Gaya Hook Langsung di Preview

Kustomisasi banner judul pancingan (hook 0-3 detik) kini terintegrasi langsung di modal pratinjau editor klip tanpa perlu berpindah ke halaman lain:

- **Preset Gaya Instan**: Pilih langsung dari preset populer seperti CapCut Modern, Alex Hormozi, Cyber Neon, Spoken Green, Subtitles Cyan, Viral Pink, Cinematic, Minimal (No Box), dan Super Simple.
- **Slider & Kontrol Real-Time**: Atur ukuran font, radius sudut kotak bubble, warna teks utama, serta warna highlight (kata yang diapit tanda `*kata*`) dengan perubahan yang langsung tampil di layar pratinjau ponsel 9:16.
- **Kotak Bubble & Outline Teks**: Aktifkan atau nonaktifkan kotak latar belakang (bubble) dan stroke outline teks sesuai kebutuhan klip.
- **Simpan Sebagai Default**: Tombol *Simpan default* untuk menyimpan pengaturan gaya hook favorit Anda ke template utama agar otomatis diterapkan ke proses video baru.

---

## Konfigurasi Environment (.env)

| Variabel | Default | Deskripsi |
| :--- | :--- | :--- |
| `SPECTRE_PERSONAL` | `0` (kode) / `1` (`.env.example`) | `1` untuk mode workstation tunggal (tanpa login, langsung ke `/studio`); `0` untuk mode produksi multi-user (juga menjadi fallback aman jika env tidak diset). |
| `SPECTRE_ALLOW_REGISTER` | `0` | Buka kembali pendaftaran publik setelah admin pertama dibuat (`1` = terbuka). |
| `EMBEDDED_WORKER` | `1` | Jalankan background worker di dalam proses web FastAPI (`0` jika menjalankan `python -m app.worker` terpisah). |
| `LLM_BASE_URL` | `http://127.0.0.1:20128/v1` | URL endpoint AI (kompatibel OpenAI format). |
| `LLM_MODEL` | `auto` | Model AI untuk analisis dan penilaian momen viral. |
| `LLM_API_KEY` | *(kosong)* | Kunci API LLM jika diperlukan oleh penyedia. |
| `WHISPER_MODEL` | `small` | Ukuran model Faster-Whisper (`tiny`, `base`, `small`, `medium`, `large-v3`). |
| `WHISPER_COMPUTE_TYPE` | `int8` | Tipe komputasi (`int8`, `float16`, `float32`). |
| `FAST_SCAN_DEFAULT` | `0` | `1` untuk analisis caption YouTube (VTT) tanpa unduh video penuh terlebih dahulu; `0` unduh penuh (default). |
| `APP_TOKEN` | *(kosong)* | Token akses legacy opsional untuk proteksi autentikasi. |
| `MAX_PROPOSED_CLIPS` | `25` | Jumlah maksimal momen yang diusulkan oleh AI per video. |
| `OUTPUT_DIR` | `data/output` | Direktori penyimpanan berkas video MP4 hasil render. |
| `TARGET_WIDTH` / `HEIGHT` | `1080` / `1920` | Resolusi dasar kanvas vertikal (`9:16`; editor juga mendukung `4:5` dan `1:1`). |

---

## Sistem Campaign

Fitur Campaign digunakan jika Anda ingin menyaring klip berdasarkan kriteria khusus (misalnya pedoman konten atau aturan sponsor). Berkas aturan disimpan dalam format JSON di folder `data/campaigns/<id>.json`:

```json
{
  "id": "edukasi",
  "name": "Konten Edukasi Bersih",
  "duration_s": { "min": 25, "max": 60 },
  "banned_exact": ["kata_terlarang", "promosi_ilegal"],
  "caption_required": { "all_of": ["#edukasi", "#shorts"] },
  "curation_note": "Fokus pada tips praktis yang aplikatif"
}
```

---

## Deployment

### Docker Compose
```bash
cp .env.example .env
docker compose up -d --build
```
Container akan menjalankan instance web server dan background worker secara terpisah.

### Linux VPS (systemd)
Contoh unit service systemd tersedia di direktori `deploy/`:
```bash
sudo cp deploy/spectremotion-web.service /etc/systemd/system/
sudo cp deploy/spectremotion-worker.service /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now spectremotion-web spectremotion-worker
```

---

## Pengujian

Proyek ini memiliki rangkaian unit test dan integration test mandiri tanpa ketergantungan koneksi jaringan luar:

```bash
# Menjalankan seluruh test suite:
pytest -q -p no:warnings
```

---

## Struktur Repositori

```
SpectreMotion/
├── app/
│   ├── adapters/          # Implementasi antrean SQLite, EventBus SSE, LLM, Whisper, & storage lokal
│   ├── db/                # Runner dan skrip migrasi skema SQLite (0001..0008)
│   ├── ingest/            # Downloader YouTube (yt-dlp/VTT/channel), Google Drive, & oEmbed URL parser
│   ├── media/             # Whisper, Analyzer LLM, FaceTrack OpenCV, Overlay Pillow, & Renderer FFmpeg
│   ├── web/               # Template Jinja2 (index, job, landing, login), static CSS, & font OFL lokal
│   ├── audit.py           # Audit logger JSONL
│   ├── auth.py            # Autentikasi scrypt, session token, rate limit, & ownership guard
│   ├── bot.py             # Layanan bot Telegram
│   ├── campaign.py        # Validator & evaluator aturan kepatuhan campaign
│   ├── campaign_compiler.py # Compiler aturan ToS berbasis LLM menjadi profil campaign
│   ├── cancel.py          # Registry token pembatalan kooperatif lintas proses
│   ├── clipsource.py      # Resolusi sumber video per klip & unduh segmen on-demand
│   ├── config.py          # Parser konfigurasi .env & feature flags
│   ├── errors.py          # Hirarki exception terstruktur
│   ├── hookstudio.py      # Endpoint API template & preview PNG Hook Studio
│   ├── logging_setup.py   # Konfigurasi logging terstruktur & redaksi secret
│   ├── pipeline.py        # Orkestrasi alur pemrosesan video & render klip individual
│   ├── ports.py           # Antarmuka Protocol arsitektur heksagonal
│   ├── presets.py         # 17 preset gaya visual built-in & template loader
│   ├── state_store.py     # Persistensi state berbasis Git untuk runner efemeral
│   ├── storage.py         # Lapisan akses database SQLite, Brand Kits, Channel Bookmarks, & purge aset
│   ├── web.py             # Aplikasi & router FastAPI (UI, REST API, SSE, embedded worker)
│   └── worker.py          # Background worker pemroses antrean render
├── assets/                # Aset lokal seperti BGM untuk auto-ducking
├── data/                  # Database lokal, upload, segmen, cache transkrip, brand kits, & hasil render
├── deploy/                # Berkas konfigurasi deployment systemd dan Caddyfile
├── docs/                  # Dokumentasi pendukung dan aset gambar
│   └── assets/            # Folder peletakan screenshot dan visual dokumentasi
├── templates/             # Template konfigurasi hook default (JSON)
├── tests/                 # Rangkaian automated test suite hermetis
├── JALANKAN_WEB.bat       # Launcher web untuk Windows
├── JALANKAN_BOT.bat       # Launcher bot Telegram untuk Windows
├── MULAI_PERSONAL.bat     # Launcher 1-klik mode Personal
├── MULAI_PRODUCTION.bat   # Launcher mode Production
└── requirements.txt       # Daftar pustaka Python yang dibutuhkan
```

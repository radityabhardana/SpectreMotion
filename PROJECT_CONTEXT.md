# SpectreMotion — AI Context & Technical Memory

Dokumen ini adalah **single source of truth** dan memori teknis komprehensif proyek **SpectreMotion**. Dirancang khusus agar AI (model LLM, agen orkestrator, atau sub-agen spesialis) dalam sesi apa pun dapat langsung memahami arsitektur, alur kerja, seluruh fitur, kontrak API/database, aturan main keras (*invariants*), progres riwayat, dan panduan pengembangan secara cepat, presisi, dan terstruktur tanpa kehilangan konteks.

---

## 1. Ringkasan Eksekutif & Identitas Proyek

- **Nama Proyek:** SpectreMotion
- **Repositori:** `C:\projects\website\SpectreMotion` (Git repo, Windows OS, PowerShell 5.1)
- **Tujuan Sistem:** **Local-First AI Shorts Workstation** — mengubah video panjang (link YouTube, Google Drive, atau upload file lokal) menjadi puluhan klip vertikal pendek (Shorts/Reels/TikTok) siap pakai. Dilengkapi transkripsi Whisper per-kata, kurasi momen viral berbasis AI (LLM 5-pillar rubric), editor 3-panel terintegrasi (*direct canvas manipulation*, *trim in/out*, *multi-segment concatenation*, koreksi naskah per-kata, *highlight* warna, Brand Kit 1-klik, rasio ekspor 9:16/4:5/1:1, audio BGM *ducking*, dan pemantau channel YouTube).
- **Mode Aplikasi (Dual-Mode):**
  1. **Personal Mode (`SPECTRE_PERSONAL=1` — default di `.env.example` & `MULAI_PERSONAL.bat`; fallback kode `0` / Production):** Dirancang untuk workstation lokal kreator/clipper tunggal. Bypass autentikasi, langsung masuk ke Workspace (`/studio`), menu login/logout disembunyikan.
  2. **Production Mode (`SPECTRE_PERSONAL=0`):** Landing page di `/`, login/register di `/login`. Registrasi tertutup otomatis setelah akun admin pertama dibuat (hanya bisa dibuka dengan `SPECTRE_ALLOW_REGISTER=1`).
- **Tech Stack Inti:**
  - **Backend:** Python 3.11, FastAPI, Uvicorn, Jinja2, SQLite3.
  - **Media Engine:** FFmpeg, Libass (subtitle ASS karaoke/line), Pillow (overlay hook), Faster-Whisper (transkripsi kata per kata CPU int8/GPU), OpenCV (face tracking horizontal ke 9:16).
  - **Frontend:** Server-Rendered HTML (Jinja2) + Vanilla JavaScript Modern (ES6+) + CSS Murni. **Zero build step** (tanpa Webpack, Vite, npm, React, atau framework JS berat).
  - **Design System:** *"Precision Darkroom Cockpit"* — palet gelap elegan (`--bg-app #050506`, `--bg-surface #09090C`, aksen putih `#FFFFFF` & hairline), tipografi Manrope (UI) + JetBrains Mono (data/angka) + 6 font OFL terbundel offline lokal di `app/web/static/fonts/`.

---

## 2. Peta Arsitektur & Layout Antarmuka

Aplikasi memiliki 2 surface kerja utama yang saling terhubung mulus:

```
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ SPECTREMOTION WORKSPACE COCKPIT (/studio)                                                   │
├───────────────────────────────────────────────────────────────┬─────────────────────────────┤
│ KOLOM KIRI (Main Workspace)                                   │ KOLOM KANAN (Sidebar Pantau)│
│                                                               │                             │
│ 1. HEADER COCKPIT: Brand + Status Pill Live Health            │ KANAL PANTAUAN YOUTUBE      │
│    ([●] LLM [●] Whisper [●] Antrean [●] Disk)                 │ - Form input & Live Search  │
│                                                               │   (popover hasil channel)   │
│ 2. OMNI-BAR INGEST CARD (1 Baris Ringkas):                    │ - Menu Switcher Dropdown    │
│    [Icon] [Input Link / Nama File] [Pilih File] [Gaya ▾] [⚡] │   Popover Vertikal          │
│    - Popover Gaya Visual Klip (17 kartu visual preset)        │   (Avatar, judul lengkap,   │
│    - Tombol "Buat klip" (animasi spark + chevron SVG)         │    badge aktif, hapus kanal)│
│    - Invalid feedback (shake animasi, red border ring, toast) │ - Feed video vertical scroll│
│                                                               │   (Thumbnail 16:9 160px,    │
│ 3. ACTIVE QUEUE STRIP:                                        │    durasi badge, judul,     │
│    - Strip progress jika ada job berjalan + tombol Batalkan   │    tombol "⚡ Buat Klip"    │
│                                                               │    & tombol link eksternal) │
│ 4. PUSTAKA STUDIO (Riwayat Sesi):                             │                             │
│    - Ribbon statistik: Total Sesi, Total Klip, Klip Siap      │                             │
│    - Toolbar: Kotak pencarian + Pilih semua + Filter Status   │                             │
│    - Grid Kartu Proyek (Auto-fit):                            │                             │
│      * 1 Proyek = Featured Workbench Card horizontal          │                             │
│      * >1 Proyek = Grid kartu multi-kolom responsif           │                             │
│      * Kartu menampilkan: Poster 16:9 asli, badge status      │                             │
│        (SELESAI / PROSES live dot / GAGAL / ANTRE / BATAL),   │                             │
│        metadata `#ID • Tanggal • Format • Author/Channel`,    │                             │
│        judul asli video YouTube, meter klip siap/stage teks   │                             │
│        dengan striped shimmer progress bar, tombol Buka,      │                             │
│        tombol Batalkan (saat proses), tombol Coba lagi        │                             │
│        (jika gagal/batal), dan tombol Hapus                   │                             │
│                                                               │                             │
│ 5. MODAL KONFIRMASI HAPUS SESI (Danger Safety Modal):         │                             │
│    - Muncul saat klik Hapus tunggal maupun Hapus massal       │                             │
│    - Rincian file yang dihapus permanen, peringatan, tombol   │                             │
│      Batal / Hapus Permanen. Zero-leak cache deletion.        │                             │
└───────────────────────────────────────────────────────────────┴─────────────────────────────┘
                                  │
                   (Klik "Buka" pada salah satu sesi)
                                  ▼
┌─────────────────────────────────────────────────────────────────────────────────────────────┐
│ HALAMAN KURASI PROYEK & EDITOR 3-PANEL (/jobs/{job_id})                                     │
├─────────────────────────────────────────────────────────────────────────────────────────────┤
│ 1. HEADER PROYEK (Ringkas & Terfokus):                                                      │
│    - Tombol "← Workspace", Judul Video, Badge Status, Statistik (Total/Siap/Durasi)        │
│    - Tombol "Render terpilih", "Antrean" (slide-over panel), "Unduh paket (.zip)",          │
│      "Batalkan" (jika proses), "Coba lagi" (jika gagal), "Hapus sesi"                       │
│                                                                                             │
│ 2. MODE KURASI (Katalog Klip):                                                              │
│    - Filter chips: Semua, Skor 80+, Siap unduh, Belum render, Pencarian topik/hook,         │
│      Pilih semua.                                                                           │
│    - Grid Kartu Klip 9:16: Thumbnail asli klip, checkbox seleksi, skor viralitas 5-pilar,   │
│      badge verdict (LOLOS / PERINGATAN / DITOLAK), durasi detik, teks Hook 2-baris,         │
│      chip topik, teks caption siap salin dengan tombol Salin, analisis alasan AI,           │
│      tombol Buka editor, tombol Putar (player preview modal), tombol Render / Unduh MP4.    │
│                                                                                             │
│ 3. STUDIO EDITOR 3-PANEL (Full-screen Modal Terpadu):                                       │
│    ┌─────────────────┬──────────────────────────────────┬─────────────────────────────────┐ │
│    │ PANEL KIRI      │ PANEL TENGAH (Panggung Kanvas)   │ PANEL KANAN (Inspector)         │ │
│    │ (Clip Rail)     │                                  │                                 │ │
│    │ - List 25 klip  │ - Virtual Canvas 1080x(Target H) │ Tab 1: CEPAT                    │ │
│    │   dalam sesi    │   Rasio: 9:16 / 4:5 / 1:1        │ - Teks Hook, Ukuran, Warna Kunci│ │
│    │ - Thumbnail, #N,│   (Siklus 1-klik di header badge)│ - Font Subtitle & Slider Ukuran │ │
│    │   skor, durasi, │ - Direct Canvas Manipulation:    │   (Poppins, Anton, Bangers, dll)│ │
│    │   badge status  │   * Drag & Resize Hook (8 handle)│ - Warna Teks & Highlight Palet  │ │
│    │ - Klik ganti    │   * Drag Subtitle (Margin L/R/V) │ - Snap Posisi & Anti-Tabrakan   │ │
│    │   klip instan   │   * Wheel scroll resize          │   (Atas/Tengah/Bawah/🛡️ Rapi)   │ │
│    │ - Shortcut [ / ]│   * Arrow keys nudge 1px/10px    │ - Auto-Emoji Subtitle Viral     │ │
│    │                 │   * Floating toolbar & hide      │ - Brand Kit Galeri 1-klik       │ │
│    │                 │   * Double-click edit inline     │ - Rasio Ekspor (9:16/4:5/1:1)   │ │
│    │                 │   * Watermark Logo Overlay       │ - Layout (Potret/Latar/Split)   │ │
│    │                 │   * Radar Peringatan Tabrak Teks │ - Multi-segmen (Potongan)       │ │
│    │                 │ - Overlay Zona Aman (Safe Zone): │ - Audio (BGM, Ducking, Silence) │ │
│    │                 │   Siklus: Mati/TikTok/Reels/Short│ - Logo & Watermark (PNG/Corner) │ │
│    │                 │ - Timeline Scrubber:             │                                 │ │
│    │                 │   * In/Out Trim & Multi-Segment  │ Tab 2: NASKAH                   │ │
│    │                 │   * Transport (-1f,-1s,Jeda,+1f) │ - Transkrip kata per kata       │ │
│    │                 │   * Playback Speed (0.75x–2x)    │ - Cari & Ganti kata             │ │
│    │                 │   * Timeline Zoom (1.0x–3.0x)    │ - Highlight & Palette Auto-Emoji│ │
│    │                 │   * Toggle Sound, Face Track     │ - Caption & hashtag editable    │ │
│    │                 │                                  │                                 │ │
│    │                 │                                  │ Tab 3: DETAIL                   │ │
│    │                 │                                  │ - Sub-tab Hook, Subtitle,       │ │
│    │                 │                                  │   Video, dan Audio Lanjutan     │ │
│    │                 ├──────────────────────────────────┴─────────────────────────────────┤ │
│    │                 │ FOOTER FULL-WIDTH: Reset semua | Simpan | ← Kembali | Render Klip  │ │
│    └─────────────────┴────────────────────────────────────────────────────────────────────┘ │
└─────────────────────────────────────────────────────────────────────────────────────────────┘
```

---

## 3. Direktori & Komponen File Kunci

```
SpectreMotion/
├── app/
│   ├── config.py                 # Konfigurasi sistem, environment variables, path storage
│   ├── auth.py                   # Autentikasi scrypt, sessions, user model, ownership helper
│   ├── pipeline.py               # Orkestrasi proses job (process_job) & render klip (render_clip_job)
│   ├── worker.py                 # Heavy background worker loop, lease heartbeat, claim job
│   ├── storage.py                # Database queries (SQLite), CRUD jobs, clips, brand kits, channel bookmarks
│   ├── presets.py                # 17 preset gaya visual built-in + helper merge_into_template
│   ├── clipsource.py             # YouTube fast-scan segment downloading & timeline rebasing
│   ├── cancel.py                 # Registry cancel token lintas proses
│   ├── audit.py                  # Audit logger
│   ├── ingest/
│   │   ├── urls.py               # Klasifikasi URL, fetch_video_title & fetch_video_details (oEmbed)
│   │   ├── youtube.py            # yt-dlp downloader, parse_vtt, fetch_channel_info, search_youtube_channels
│   │   └── gdrive.py             # Google Drive public file downloader
│   ├── media/
│   │   ├── transcriber.py        # Faster-Whisper word-level transcriber + disk cache signature
│   │   ├── analyzer.py           # Rekonstruksi kalimat, 5-pillar viral rubric LLM analysis & chunking
│   │   ├── renderer.py           # FFmpeg filter builder, ASS karaoke generator, overlay Pillow, atomic render
│   │   ├── overlay.py            # Pillow rendering untuk banner hook (box, stroke, shadow, rotate)
│   │   └── facetrack.py          # OpenCV haar cascade face detection & camera crop centering
│   ├── web.py                    # FastAPI web app, seluruh router HTTP & SSE, API endpoints
│   └── web/
│       ├── templates/
│       │   ├── index.html        # Workspace Cockpit (Ingest + Riwayat + Channel Pantauan)
│       │   ├── job.html          # Halaman Kurasi Proyek & 3-Panel Studio Editor Klip
│       │   ├── landing.html      # Landing page publik (mode production)
│       │   └── login.html        # Login & registrasi admin/user
│       └── static/
│           ├── style.css         # Single unified design system stylesheet (~8.800+ baris)
│           └── fonts/            # Font lokal terbundel (Bangers, Anton, Inter, Montserrat, Jakarta, Poppins, Manrope, JetBrains)
├── data/                         # Folder runtime lokal (diabaikan git)
│   ├── app.db                    # Database utama SQLite
│   ├── brand_kits.json           # File JSON penyimpan Brand Kit tersimpan
│   ├── channel_bookmarks.json    # File JSON penyimpan channel YouTube pantauan
│   ├── uploads/                  # File sumber video lokal / full download
│   ├── segments/                 # Potongan segmen video hasil download fast-scan
│   ├── output/                   # File video MP4 hasil render klip
│   ├── posters/                  # Poster thumbnail 16:9 frame detik pertama
│   ├── thumbs/                   # Thumbnail 480px frame tengah klip
│   ├── previews/                 # Video pratinjau 480p untuk editor
│   ├── facetracks/               # Keyframe JSON pelacakan wajah
│   └── transcripts/              # Cache transkrip Whisper berbasis signature file
├── tests/                        # 35 file tes hermetis unit & integrasi (436 passed)
├── MULAI_PERSONAL.bat            # Launcher 1-klik mode personal untuk Windows
├── MULAI_PRODUCTION.bat          # Launcher mode production
└── JALANKAN_WEB.bat              # Script internal peluncur uvicorn + port auto-detect
```

---

## 4. Fitur-Fitur Lengkap & Cara Kerjanya

### 4.1 Omni-Bar Ingest Video Terpadu
- Menggabungkan input URL (YouTube/Drive) dan upload file lokal ke dalam **1 baris input tunggal** tanpa baris hint atau tombol terpisah yang membingungkan.
- Otomatis mengenali input link vs file: jika user memilih file, input berubah menjadi chip info file (`nama-video.mp4 (XX MB)`) dengan tombol `Ganti` dan `×`.
- Dilengkapi tombol popover **Gaya Visual Klip** di dalam bar yang menampilkan galeri 17 preset visual (font, warna, hook, subtitle).
- Tombol **Buat klip** dilengkapi micro-motion SVG AI spark & chevron. Jika input kosong, form mentrigger animasi getar (*shake*), *ring glow* merah, toast peringatan ramah, dan fokus otomatis ke kolom teks.

### 4.2 Pantauan Channel YouTube (Right Sidebar Rail)
- Diletakkan di sidebar kanan halaman Workspace menyerupai *YouTube Watch Next sidebar*.
- **Menu Switcher Dropdown Popover:** Menggantikan tab geser horizontal dengan tombol seleksi aktif yang menampilkan avatar, nama channel, dan panah `▾`. Saat diklik, popover vertikal terbuka menampilkan seluruh daftar kanal yang dipantau lengkap dengan status aktif, jumlah video, dan tombol hapus tanpa ada teks yang terpotong.
- **Pencarian Live:** Kolom pencarian mendukung pencarian channel langsung berdasarkan nama (mis. "raditya dika", "deddy corbuzier") via yt-dlp `extract_flat` tanpa perlu API Key Google. Menampilkan popover dropdown hasil pencarian dengan tombol `+ Pantau`.
- **Feed Video Realtime:** Menampilkan 10 video terbaru channel terpilih dengan thumbnail 16:9 (160px), badge durasi, judul 2-baris, nama channel + verified badge, dan tombol **⚡ Buat Klip** (1-klik langsung mengisi URL ke form ingest dan memproses pembuatan klip via `requestSubmit`).

### 4.3 Pustaka Studio (Riwayat Sesi) & Indikator Sesi Bekerja
- Menampilkan seluruh sesi video yang pernah diproses dalam kartu *Featured Workbench* horizontal (jika 1 sesi) atau grid multi-kolom.
- **Nama Video Asli:** Menggunakan oEmbed YouTube untuk mengambil judul video asli dan nama channel (bukan URL mentah).
- **Indikator Live Sesi Sedang Bekerja:**
  - Kartu sesi yang sedang diproses memiliki border cyan berpendar (*live pulse*), badge `PROSES` dengan titik radar berkedip, badge `SEDANG PROSES` di atas poster, dan bilah progress bergaris animasi (*striped shimmer*).
  - Menampilkan nama tahapan kerja aktif secara transparan (mis. *"Mengunduh video sumber"*, *"Transkripsi audio Whisper (int8)"*, *"Menganalisis momen viral AI"*, *"Merender klip #2"*).
  - Terdapat badge counter aktif di samping judul `Riwayat sesi` (mis. `1 aktif`).
- **Tombol Batalkan Real-time:** Pada kartu sesi yang sedang berjalan (`running`, `processing`, `queued`), tersedia tombol `Batalkan`. Begitu diklik, tombol menampilkan spinner `Membatalkan...`, mengirim perintah terminate proses ke backend, membersihkan file sementara, dan seketika melenyapkan kartu dari tampilan tanpa harus refresh browser.
- **Tombol Coba Lagi (Retry):** Jika sebuah sesi gagal atau dibatalkan, kartu menampilkan tombol `Coba lagi` (cyan outline). Mengklik tombol ini akan mereset status job ke antrean tanpa menghapus file video sumber yang sudah berhasil diunduh.

### 4.4 Pembersihan Cache Tuntas (*Zero-Leak*) & Modal Konfirmasi Bahaya
- **Backend (`app/storage.py`):** Fungsi `delete_job_and_assets` membersihkan 100% seluruh artefak tanpa sisa: file video sumber asli, potongan segmen, transkrip Whisper, poster JPEG, thumbnail klip, video preview, JSON pelacakan wajah, file ZIP sementara, folder kerja `data/work/`, dan seluruh relasi database.
- **Frontend Modal Konfirmasi (`index.html` & `job.html`):** Menggantikan `window.confirm()` native browser dengan modal darkroom danger kustom:
  - Menampilkan target spesifik sesi yang akan dihapus.
  - Menampilkan checklist artefak apa saja yang akan dimusnahkan.
  - Dilengkapi proteksi tombol Batal, tombol Escape, dan backdrop click. Berlaku untuk hapus kartu tunggal, hapus massal, dan hapus sesi di dalam halaman proyek.

### 4.5 Editor 3-Panel Profesional ("Atur & Render")
- **Panggung Kanvas Virtual 1080x(Target H):** Ukuran koordinat 1080x1920 (9:16), 1080x1350 (4:5), atau 1080x1080 (1:1) diskalakan secara presisi piksel-ke-piksel menggunakan CSS `--canvas-scale`. Ukuran font dan margin di kanvas identik 100% dengan hasil render FFmpeg & Pillow. Badge rasio di header editor (`9:16 · 1080x1920 ▾`) dapat diklik untuk siklus rasio 1-klik (`9:16 ➔ 4:5 ➔ 1:1`).
- **Manipulasi Langsung di Kanvas (*Direct Canvas Manipulation*):**
  - Klik elemen Hook atau Subtitle memunculkan frame seleksi dengan 8 titik handle.
  - Drag bebas di kanvas dengan *snap guides* otomatis ke garis tengah horizontal (x=540) dan vertikal.
  - Scroll mouse wheel di atas elemen untuk memperbesar/memperkecil font (step 2px, Shift 10px). Nudge keyboard tanda panah (1px, Shift 10px).
  - Toolbar mengambang kontekstual: input ukuran font langsung, tombol `-` dan `+`, tombol `Sembunyikan/Munculkan`, tombol `🛡️ Anti-Tabrak`, dan tombol `Reset posisi`.
  - Double-click pada teks hook membuka mode edit inline *contenteditable* yang langsung tersinkronisasi ke textarea sidebar.
- **Kontrol Font & Warna Subtitle di Tab Cepat:**
  - Pilihan font lokal terbundel offline (`Poppins`, `Anton`, `Bangers`, `Montserrat`, `Plus Jakarta Sans`, `Inter`, `Manrope`, dll) langsung di Tab Cepat.
  - Slider ukuran font subtitle (`40px–110px`), warna teks utama, serta warna sorotan kata (*highlight*) dengan palet warna cepat.
- **Posisi & Anti-Tabrakan Teks (Snap & Anti-Collision):**
  - Tombol snap cepat: `⬆ Atas`, `⏺ Tengah`, `⬇ Bawah`.
  - Tombol pintar `🛡️ Tata Rapi Anti-Tabrak` otomatis memisahkan Hook ke atas (`y=14%`) dan Subtitle ke bawah (`marginV=420px`) agar tidak tumpang tindih.
  - Radar detektor tabrakan menampilkan lencana `⚠️ Teks Saling Tabrak • Tata Rapi ⚡` di tengah kanvas jika terjadi overlap di detik 0–3s.
- **Auto-Emoji Subtitle Viral:**
  - Sakelar cerdas di Tab Cepat yang secara otomatis mendeteksi kata kunci viral (uang `💸`, api `🔥`, roket `🚀`, ide `💡`, juara `🏆`, target `🎯`, dll).
  - Palette emoji instan di Tab Naskah untuk menyematkan emoji langsung ke kata transkrip.
- **Playback Speed & Timeline Zoom:**
  - Tombol kecepatan putar video di scrubber (`1x`, `1.25x`, `1.5x`, `2x`, `0.75x`).
  - Kontrol zoom bentang timeline (`1.0x` hingga `3.0x`) untuk scrub dan pemangkasan frame secara presisi.
- **Watermark & Logo Brand Overlay:**
  - Pengunggahan file logo PNG/JPG/WebM.
  - Pilihan 4 sudut penempatan (`Kiri Atas`, `Kanan Atas`, `Kiri Bawah`, `Kanan Bawah`), slider lebar logo (`40px–320px`), dan slider opasitas (`10%–100%`).
  - Terintegrasi penuh ke virtual canvas preview dan pipeline filter complex FFmpeg saat render.
- **Pemotongan Multi-Segmen (*Multi-Segment Concatenation*):**
  - Klip tidak hanya bisa di-trim di awal dan akhir, tetapi bisa dipotong bagian tengahnya via tombol **Pisah di playhead**.
  - FFmpeg melakukan *trim* pada masing-masing segmen dan menggabungkannya (*concat*) secara seamless dalam 1 kali render.
- **Penyuntingan Naskah & Transkrip Mendalam:**
  - Tab Naskah menampilkan seluruh kata dari transkrip Whisper.
  - Fitur **Cari & Ganti** kata transkrip serta **Tandai Sorotan (Highlight Kata)** dengan tag warna ASS `{\c&H...&}` tanpa merusak animasi karaoke.
- **Galeri Brand Kit 1-Klik:**
  - Menyimpan seluruh konfigurasi gaya (Hook + Subtitle + Layout + Warna) menjadi Brand Kit bernama di `data/brand_kits.json`.
- **Audio Polish & Ducking:**
  - Mendukung musik latar (BGM) dari folder `assets/bgm/`, fitur **BGM Auto-Ducking** (-18dB) saat ada vokal, dan tombol **Potong Jeda Hening**.

---

## 5. Skema Database & Penyimpanan Data

### 5.1 Database SQLite (`data/app.db`)
Database dimigrasikan menggunakan runner bawaan di `app/db/migrate.py` (saat ini di versi skema **v8**):
1. `jobs`: `id`, `created_at`, `updated_at`, `status` (`queued|running|done|failed|canceled`), `stage`, `progress` (0.0-1.0), `source_type` (`url|file|clip_render`), `source_name` (judul video), `source_path`, `source_url`, `campaign_id`, `template_path`, `settings_json` (berisi `auto_render`, `preset_id`, `channel_name`, dll.), `error`, `message`, `lane`, `attempt`, `user_id`.
2. `clips`: `id`, `job_id`, `idx`, `start_s`, `end_s`, `viral_score` (0-100), `hook`, `topic`, `caption`, `reason`, `risk_flags`, `verdict` (`pass|warn|fail`), `verdict_msg`, `output_path`, `rendered` (0/1), `status` (`candidate|rendered|rendering|failed`), `rank`, `thumbnail_path`, `style_overrides_json` (setelan kustomisasi per-klip), `words_override_json` (koreksi kata & highlight), `segments_json` (multi-segmen `[{start_s, end_s}, ...]`).
3. `job_events`: Replay event SSE (`seq`, `type`, `data_json`).
4. `job_stages`: Log tahapan kerja.
5. `users` & `sessions`: Otentikasi mode production (scrypt hashing, session token hash).
6. `rate_limits`, `telegram_users`, `bot_sessions`, `schema_version`.

### 5.2 File Penyimpanan JSON Pendamping
- `data/brand_kits.json`: Menyimpan preset Brand Kit buatan user (format JSON atomik `.tmp` -> `replace`).
- `data/channel_bookmarks.json`: Menyimpan daftar channel YouTube yang dipantau beserta feed 10 video terbarunya.

---

## 6. Kontrak API Utama (`app/web.py`)

| Method | Endpoint | Fungsi | Catatan Penting |
| :--- | :--- | :--- | :--- |
| `GET` | `/studio` | Workspace Cockpit utama | Render `index.html` dengan sesi, channel, preset |
| `GET` | `/history` | Bookmark kompatibilitas lama | Render `index.html` dengan flag `focus_library=True` (auto-scroll) |
| `GET` | `/jobs/{job_id}` | Halaman Kurasi & Editor Klip | Owner-checked. Menyajikan katalog 25 kandidat |
| `POST` | `/api/jobs` | Membuat job baru | Menerima URL YouTube/Drive atau file video upload |
| `GET` | `/api/jobs/{id}/poster` | Poster 16:9 frame detik pertama | Cache di `data/posters/{id}.jpg` |
| `POST` | `/api/jobs/{id}/retry` | Memulai ulang sesi yang gagal | Reset status ke queued, pertahankan source |
| `POST` | `/api/jobs/{id}/delete` | Hapus sesi + zero-leak cache | Membersihkan 100% file & DB records |
| `POST` | `/api/jobs/batch-delete` | Hapus banyak sesi sekaligus | JSON array `job_ids` |
| `GET` | `/api/clips/{id}` | Detail klip + state editor lengkap | Mengembalikan start/end, overrides, segments, status |
| `PATCH` | `/api/clips/{id}` | Simpan kustomisasi editor klip | Simpan `start_s`, `end_s`, `segments`, `words_override`, `caption` |
| `GET` | `/api/clips/{id}/thumb` | Thumbnail JPEG 480px frame tengah | Cache di `data/thumbs/{id}.jpg` |
| `GET` | `/api/clips/{id}/preview` | Potongan MP4 480p untuk editor | Selalu potong dari source mentah (`?raw=1&pad=0`) |
| `POST` | `/api/clips/{id}/render` | Trigger render 1 klip | Mengirim payload v2 `style_overrides` |
| `POST` | `/api/clips/batch-render` | Render banyak klip terpilih | Mendukung parameter `brand_kit_id` |
| `GET` | `/api/jobs/{id}/export.zip` | Unduh seluruh klip MP4 + caption.txt | Dibuat instan menggunakan `zipfile` |
| `GET` | `/api/queue` | Polling antrean render aktif | Mengembalikan item render berjalan & dalam antrean |
| `GET` | `/api/channels` | Daftar channel YouTube pantauan | Baca dari `data/channel_bookmarks.json` |
| `POST` | `/api/channels` | Tambah channel ke pantauan | Ambil handle/URL, fetch 10 video via yt-dlp |
| `GET` | `/api/channels/search?q=` | Live search channel YouTube | Cari channel YouTube berdasarkan nama teks |
| `DELETE` | `/api/channels/{id}` | Hapus channel dari pantauan | Hapus dari file JSON |
| `GET` | `/api/brand-kits` | Daftar Brand Kit tersimpan | Baca dari `data/brand_kits.json` |
| `POST` | `/api/brand-kits` | Buat / simpan Brand Kit baru | Upsert style overrides utuh |
| `DELETE` | `/api/brand-kits/{id}` | Hapus Brand Kit tersimpan | Hapus dari file JSON |
| `GET` | `/api/system/health` | Status kesehatan sistem | Ping LLM, cek Whisper, hitung queue & free disk |

---

## 7. Aturan Main Keras (*Hard Invariants* — JANGAN DILANGGAR)

1. **Test-Locked Markup & String (DILARANG UBAH ID/NAMA FUNGSI):**
   - `id="btn-cancel"` dengan atribut persis `class="btn btn-sm btn-secondary" onclick="cancelJob()" style="display: ...;"`.
   - `id="btn-delete-job"` dengan atribut persis `class="btn btn-sm btn-danger" onclick="deleteSession()" style="display: ...;"`.
   - Heading `Riwayat sesi` harus selalu ada di HTML `/history` dan `/studio`.
   - Video element editor: `<video id="ed-video" playsinline loop` (**JANGAN ADA ATRIBUT `muted`**).
   - Elemen tombol audio & facetrack: `id="ed-sound-btn"`, `onclick="toggleEditorSound()"`, `id="ed-facetrack-btn"`, `onclick="toggleFaceTracking()"`, string test `'👤 Face Track: ON'`.
   - Kelas caption & copy: `.clip-caption`, `.copy-btn` dengan `onclick="copyText(this, ...)"`.
   - ID preset hook test: `hk-preset-capcut`, `hk-preset-hormozi`, `hk-preset-neon`, `hk-fontsize-range`, `hk-radius-range`, `hk-highlight-color`, `hk-box-on`, `hk-stroke-on`.
   - String otentikasi: `"Masuk"`, `"Daftar"`, `"SpectreMotion"`, `"Setup Akun Admin Pertama"`, badge `"Admin"`, link `"Keluar"`.
2. **Aturan Frontend Zero Build Step:**
   - Dilarang menambahkan Webpack, Vite, npm bundler, Tailwind CLI, atau framework frontend.
   - Semua script JS tetap vanilla inline di template Jinja.
   - Semua CSS terpusat di `app/web/static/style.css`.
   - Setiap kali mengedit CSS, naikkan versi cache buster di 4 template (`index.html`, `job.html`, `landing.html`, `login.html`) dengan string `?v=studioXX`.
3. **Aturan Encoding File di Windows (BOM & Mojibake Prevention):**
   - **DILARANG KERAS** menggunakan `Get-Content -Raw` digabung `Set-Content -Encoding UTF8` di PowerShell 5.1! Perintah ini merusak karakter non-ASCII (menjadikan mojibake ganda) dan menambahkan UTF-8 BOM.
   - Selalu gunakan tool `edit` atau script Python biner byte-level (`open(..., 'rb')` -> `replace` -> `open(..., 'wb')`).
4. **Aturan Eksekusi Perintah Pengujian (Pytest):**
   - **JANGAN PERNAH** mem-pipe output pytest langsung ke PowerShell pipeline panjang (mis. `pytest | Select-Object`), karena buffer pipe Windows PowerShell bisa membeku/hang.
   - Selalu redirect ke file lalu baca ekornya:
     ```powershell
     .venv\Scripts\python.exe -m pytest -q 1> "$env:TEMP\py_check.txt" 2>&1; Get-Content "$env:TEMP\py_check.txt" -Tail 15
     ```
5. **Aturan Eksekusi Uvicorn Dev Server:**
   - Server dev dijalankan dengan:
     ```powershell
     set SPECTRE_PERSONAL=1&& set HF_HUB_OFFLINE=1&& set EMBEDDED_WORKER=1&& .venv\Scripts\python.exe -m uvicorn app.web:app --host 127.0.0.1 --port 8080
     ```
   - Untuk merestart server yang sedang berjalan di port 8080: cari PID owning process via `Get-NetTCPConnection -LocalPort 8080 -State Listen`, matikan dengan `taskkill /PID <PID> /F`, lalu jalankan kembali detached lewat `Start-Process cmd.exe`.

---

## 8. Status Pengujian & Riwayat Milestone

- **Total Suite Tes:** **436 passed, 1 warning** (100% lulus, 0 gagal).
- **Rantai Commit Kunci:**
  - `7da4a0f`: Overhaul total UI/UX awal dan stabilisasi pipeline workstation shorts lokal.
  - `0180c3d`: Penambahan direct canvas text editing, Brand Kits, multi-segment cutting, rasio ekspor 9:16/4:5/1:1, zona aman per platform, dan panel antrean render.
  - `d989cf5`: Penggabungan halaman Workspace dan Riwayat Sesi menjadi 1 halaman terpadu di `/studio` (menghapus `history.html`).
  - *Current Working Tree:* Integrasi Omni-bar 1-baris, Channel YouTube Pantauan Sidebar (right rail ala YouTube + live search channel + Menu Switcher Dropdown Popover), resolusi nama video asli oEmbed, tombol Batalkan real-time & Coba lagi (retry), modal konfirmasi hapus permanen zero-leak, editor enhancements (Font & Color subtitle cepat, Snap & Anti-collision text, Auto-Emoji, Playback Speed 0.75x–2x, Timeline Zoom 1.0x–3.0x, Watermark Brand Logo overlay), siklus rasio 1-klik di header badge, serta perapian header kurasi (fokus ke Render terpilih, Antrean, Unduh ZIP, Hapus sesi).

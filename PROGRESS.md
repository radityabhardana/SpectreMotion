# SpectreMotion — Project Progress & Task Tracker

> File referensi arsitektur dan memori teknis lengkap: lihat [PROJECT_CONTEXT.md](PROJECT_CONTEXT.md).

---

## Status Sistem Terakhir

- **Test Suite:** **436 passed, 1 warning** (`.venv\Scripts\python.exe -m pytest -q`)
- **Git HEAD:** `d989cf5`
- **Cache-Buster Aktif:** `?v=studio59` (di `index.html`, `job.html`, `landing.html`, `login.html`)
- **Server Runtime:** `http://127.0.0.1:8080` (Uvicorn FastAPI + Embedded Worker aktif)

---

## Checklist Milestone & Fitur

- [x] **Fondasi & Stabilisasi Media Engine**
  - [x] Transkripsi Faster-Whisper word-level dengan disk cache hash
  - [x] Rekonstruksi kalimat & rubrik viralitas 5-pilar LLM (`app/media/analyzer.py`)
  - [x] Render atomik FFmpeg `.part` -> `.fs` remux tanpa korupsi
  - [x] Pillow overlay generator untuk banner hook dengan rotasi & outline
  - [x] Pelacakan wajah OpenCV Haar Cascade untuk framing 9:16 dari video horizontal

- [x] **Design System "Precision Darkroom Cockpit"**
  - [x] Font terbundel OFL offline lokal di `app/web/static/fonts/` (Bangers, Anton, Inter, Montserrat, Plus Jakarta Sans, Poppins, Manrope, JetBrains Mono)
  - [x] Token CSS terpadu, rasio kontras tinggi, zero sub-pixel decimal font size
  - [x] Single cache-busted stylesheet di `app/web/static/style.css` tanpa build step

- [x] **Workspace Cockpit (`/studio`)**
  - [x] Omni-Bar Ingest 1-baris menyatukan URL YouTube/Drive & Upload File Lokal
  - [x] Validasi input kosong dengan animasi getar (*shake*), *ring glow* merah, dan toast peringatan
  - [x] Tombol "Buat klip" dengan ikon profesional AI spark & chevron micro-motion
  - [x] Popover Gaya Visual Klip (17 kartu visual dengan font dan warna render akurat)
  - [x] Active Queue Strip dengan tombol pembatalan job berjalan
  - [x] Penggabungan Riwayat Sesi & Workspace menjadi 1 halaman terpadu
  - [x] Kartu sesi Featured Workbench untuk 1 proyek & grid multi-kolom responsif
  - [x] Judul video asli otomatis via YouTube oEmbed (bukan URL mentah)
  - [x] Indikator live sesi sedang bekerja: cyan glow border, live pulse radar, progress bar bergaris animasi (*striped shimmer*), dan teks nama tahapan aktif
  - [x] Tombol "Batalkan" pada kartu sesi berproses dengan loading spinner "Membatalkan...", feedback visual pembatalan, dan verifikasi status batal otomatis
  - [x] Tombol "Coba lagi" (retry) untuk memulai ulang sesi gagal / dibatalkan tanpa download ulang source

- [x] **Kanal YouTube Pantauan (Right Sidebar Rail)**
  - [x] Sidebar kanan ala YouTube Watch sidebar (`width: clamp(380px, 28vw, 420px)`)
  - [x] Menu Switcher Kanal Popover Vertikal: menggantikan tab horizontal geser-geser (*horizontal scroll pills*) dengan dropdown switcher modern 1-klik, full channel title, avatar, badge aktif, dan tombol hapus
  - [x] Pencarian live nama channel YouTube via yt-dlp `extract_flat` (dropdown popover + tombol `+ Pantau`)
  - [x] Feed 10 video terbaru dengan thumbnail 16:9, badge durasi, verified badge channel
  - [x] Tombol "⚡ Buat Klip" 1-klik untuk generate shorts instan dari video channel
  - [x] Perbaikan trigger 1-klik buat klip kanal pantauan: guard parameter `onUrlInput` & form dispatch `requestSubmit`

- [x] **Pembersihan Cache Tuntas & Safety Modal**
  - [x] Pembersihan 100% tuntas (*zero-leak*): file MP4, source, segmen, cache Whisper, poster, thumb, preview, facetrack, zip sementara, folder kerja, dan baris DB
  - [x] Modal Konfirmasi Hapus Sesi kustom (*Danger Safety Modal*) menggantikan `window.confirm()` native browser

- [x] **Halaman Kurasi Proyek & Katalog Klip (`/jobs/{job_id}`)**
  - [x] Streamlining Header Aksi: Menghilangkan dropdown Brand Kit, tombol Terapkan, dan Render semua yang berantakan, fokus ke alur seleksi & ekspor (Render terpilih, Antrean, Unduh paket ZIP, Hapus sesi)
  - [x] Filter chips (Semua, Skor 80+, Siap unduh, Belum render, Pencarian topik/hook)
  - [x] Grid kartu klip 9:16 dengan thumbnail asli, skor 5-pilar, badge verdict LOLOS/PERINGATAN, durasi detik, dan caption copy
  - [x] Seleksi multi-klip & tombol "Render terpilih"
  - [x] Export ZIP instan (`export.zip`) berisi seluruh klip MP4 siap pakai + `captions.txt`
  - [x] Panel antrean render slide-over (`#render-queue-panel`) dari polling `GET /api/queue`

- [x] **Studio Editor 3-Panel ("Atur & Render")**
  - [x] Panel Kiri: Clip rail daftar 25 klip sesi dengan thumbnail & skor, klik pindah instan + shortcut `[` / `]`
  - [x] Panel Tengah: Panggung kanvas virtual 1080x(target H) dengan skala presisi piksel-ke-piksel
  - [x] Direct Canvas Manipulation: Drag & resize hook/subtitle, 8 handle sudut, wheel resize, arrow nudge, toolbar mengambang, inline edit teks
  - [x] State hide jujur: teks disembunyikan dengan outline putus-putus dan label *"Disembunyikan"*
  - [x] Pemotongan Multi-Segmen: Tombol "Pisah di playhead", input waktu tiap segmen, timeline active ranges, FFmpeg trim+concat
  - [x] Tab Naskah & Transkrip: Cari & ganti kata, tandai sorotan (*highlight*) dengan warna kustom, integrasi tag warna ASS `{\c&H...&}`
  - [x] Galeri Brand Kit 1-klik: Simpan tema utuh dan terapkan ke klip aktif atau semua klip sesi
  - [x] Rasio Ekspor Fleksibel: Pilihan 9:16 (Shorts/TikTok), 4:5 (Feed), 1:1 (Square) dengan kanvas responsif
  - [x] Siklus Zona Aman: Panduan overlay Mati / TikTok / Reels / Shorts
  - [x] Audio Polish: Musik latar BGM dengan auto-ducking (-18dB) saat ada vokal + tombol potong jeda hening
  - [x] Kontrol Font & Warna Subtitle di Tab Cepat: Pilihan font lokal terbundel (Poppins, Anton, Bangers, Montserrat, dll), slider ukuran, warna teks & highlight
  - [x] Posisi & Anti-Tabrakan Teks: Tombol snap posisi (Atas, Tengah, Bawah) serta tombol pintar "🛡️ Tata Rapi Anti-Tabrak" dan radar detektor tabrakan teks Hook vs Subtitle
  - [x] Auto-Emoji Subtitle Viral: Otomatis menyematkan ikon emoji cerdas (💸, 🔥, 🚀, 💡, 🏆, dll) pada kata kunci subtitle & palette emoji cepat di naskah
  - [x] Playback Speed & Timeline Zoom: Tombol siklus kecepatan putar (1x, 1.25x, 1.5x, 2x, 0.75x) dan tombol zoom skala timeline (1.0x - 3.0x) untuk scrub presisi
  - [x] Watermark / Logo Brand Overlay: Upload logo PNG/JPG, pemilihan 4 sudut pojok, slider ukuran & opasitas, preview instan di kanvas dan render via FFmpeg

- [x] **Hardening Keamanan & Sinkronisasi Dokumentasi**
  - [x] Perbandingan `APP_TOKEN` constant-time aman UTF-8 (`hmac.compare_digest`) di `app/web.py` & `app/hookstudio.py` + tes di `tests/test_legacy_token_auth.py`
  - [x] Sinkronisasi dokumentasi default `SPECTRE_PERSONAL`, cache-buster `?v=studio59`, dan status test suite di `README.md`, `PROJECT_CONTEXT.md`, & `PROGRESS.md`

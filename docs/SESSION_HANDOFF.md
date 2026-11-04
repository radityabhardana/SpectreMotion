# SpectreMotion — Handoff & Ringkasan Sesi "Render"

> Dokumen ini merangkum **analisis proyek** + **sesi sebelumnya** ("Sesi render SpectreMotion gagal: LLM HTTP 503")
> supaya kerjaan bisa dilanjut tanpa kehilangan konteks.
> Ditulis: 2026-11-03. Status verifikasi: `pytest -q` → **162 passed**.

---

## 0. TL;DR

- **Proyek:** SpectreMotion — aplikasi self-hosted (FastAPI + Jinja + SQLite) yang motong video horizontal jadi klip vertikal 9:16 (TikTok/Reels/Shorts): Whisper word-level → analisis momen viral (LLM) → face tracking → subtitle karaoke (ASS/libass) → banner hook (Pillow).
- **Sesi terakhir ("sesi render"):** judul aslinya *"Sesi render SpectreMotion gagal: LLM HTTP 503"* (`ses_e62fdd60effeIKM7ILppq5hDhW`, 2026-11-02 23:05 → 2026-11-03 07:38). Isinya 4 pekerjaan berurutan (lihat §2): switch model LLM, benerin modal editor yang ga kebuka, benerin preview video gepeng, lalu **audit + tambah opsi customize besar** di modal "Atur & render".
- **Hasil akhir:** modal "Atur & render" dirombak (UI + backend renderer), banyak opsi baru, semua terverifikasi E2E render mp4 1080x1920. **162 test hijau.** Perubahan **belum di-commit** (masih di working tree).
- **Server:** `uvicorn` masih hidup di `http://127.0.0.1:8080` (PID 33772, reloader).

---

## 1. Analisis Proyek

### 1.1 Apa itu
Alternatif self-hosted dari 2short.ai / Opus Clip. Input: URL YouTube atau file lokal → output: klip vertikal 9:16 dengan subtitle karaoke + hook banner + caption/hashtag.

### 1.2 Stack
- **Python 3.11** (venv `.venv`), **FastAPI** + **Jinja2** (server-side template), **SQLite** (job/clip store, WAL), **uvicorn**.
- Media: **ffmpeg** (render/filter chain), **faster-whisper/Whisper** (transkripsi word-level), **OpenCV** (face tracking), **Pillow** (overlay hook PNG), **libass** via ffmpeg `subtitles` filter (ASS burn-in).
- LLM: OpenAI-compatible client (`app/adapters/llm_openai.py`) → proxy lokal **9router** di `http://127.0.0.1:20128/v1`.
- Bot Telegram opsional (`app/bot.py`).
- Worker: terpisah ATAU **embedded** di proses web (`EMBEDDED_WORKER=1`).

### 1.3 Cara jalan (lokal, Windows/PowerShell)
- **Web (kanonik):** jalankan `JALANKAN_WEB.bat`. Dia: set `HF_HUB_OFFLINE=1` + `EMBEDDED_WORKER=1`, kill proses `*uvicorn*app.web*` / `*app.bot*`, pilih port bebas dari 8080/8081/8082, buka browser, jalan `--reload`.
- Manual: `.venv\Scripts\python.exe -m uvicorn app.web:app --host 127.0.0.1 --port 8080 --reload`
- **Penting:** worker EMBEDDED di proses web; `--reload` **tidak** baca ulang `.env` (kalau ganti `.env` → restart penuh). Template Jinja dibaca ulang per request; **CSS butuh hard reload** (Ctrl+F5).

### 1.4 Struktur kode (app/)
```
app/
  web.py            # FastAPI app + routes (termasuk api_render_clip ~728-759)
  pipeline.py       # orkestrasi job: ingest→probe→transcribe→analyze→select→render→verify (render_clip_job ~33-173)
  worker.py         # worker loop, lane HEAVY(1)/LIGHT(K)
  config.py         # settings dari .env
  auth.py           # users/sessions (scrypt + opaque session)
  state_store.py, storage.py, cancel.py, logging_setup.py, errors.py
  presets.py, hookstudio.py, campaign.py, campaign_compiler.py, audit.py
  adapters/         # ports & adapters: llm_openai, transcriber_whisper, queue_sqlite, storage_local, events_memory, registry, fakes
  db/               # migrate.py + migrations/0001..0006 (multiuser, bot, catalog)
  ingest/           # youtube.py, gdrive.py, urls.py
  media/            # renderer.py, overlay.py, transcriber.py, analyzer.py, facetrack.py
  web/templates/    # index.html, job.html (editor+preview), history.html, login.html, landing.html
  web/static/style.css
templates/default_hook.json
tests/              # pytest, hermetik (fake drivers)
docs/IMPLEMENTATION_PLAN.md, docs/README_FULL.md
```

### 1.5 Status roadmap (dari `docs/IMPLEMENTATION_PLAN.md`)
MVP sudah jalan & terverifikasi. Roadmap 9 fase (Phase 0 Foundation … Phase 8 scale-out). Arsitektur target: **ports & adapters** (QueuePort/StoragePort/EventPort/LLMPort/TranscriberPort) supaya SQLite→Postgres, local→S3, in-proc→Redis cuma ganti config. Prinsip: domain intelligence prioritas, AI cuma menandai / aturan keras yang memutuskan, CI hermetik, HEAVY lane = 1.

### 1.6 Alur "Atur & render" (inti sesi terakhir)
```
job.html DOM → editorState
  → submitCustomRender()
  → POST /api/clips/{id}/render   (web.py:728-759, validasi 400)
  → queue kind "render_clip"
  → pipeline.render_clip_job       (pipeline.py:33-173, normalisasi override)
  → renderer.render_clip           (renderer.py:476+)
       = build_ass + render_overlay (hook PNG, Pillow) + build_filter_chain (ffmpeg)
  → data/output/{job_id}_clip{N}.mp4
```

### 1.7 Data & environment saat ini
- **DB:** `data/app.db`. Cuma satu job: `474670d98b6e4088866174d265a7cf89` (status succeeded, 25 klip, sumber `https://youtu.be/kt0n8fI_UxQ`, user_id NULL). Clip idx0: `f8f3d03b5ed945ba8dc42a20474b1aa1` (~33s).
- **Output terakhir:** `data/output/474670d98b6e4088866174d265a7cf89_clip1.mp4` (7.6 MB — hasil E2E #2; yang #1 9.9MB tertimpa).
- **`.env`:** `PORT=8080`, `LLM_DRIVER=openai`, `LLM_BASE_URL=http://127.0.0.1:20128/v1`, `LLM_MODEL=cx/gpt-5.6-luna`, `LLM_TIMEOUT_S=120`, `LLM_MAX_RETRIES=3`.
- **Font sistem yang ADA:** Arial (+bold `arialbd.ttf`, black `ariblk.ttf`), Calibri, Impact, Segoe UI, Trebuchet MS, Tahoma, Verdana. **Tidak ada** Poppins/Montserrat/Oswald; `assets/fonts/` **tidak ada**.

---

## 2. Sesi "Sesi render SpectreMotion gagal: LLM HTTP 503"

Urutan 4 pekerjaan dalam sesi ini:

### 2.1 Masalah: render gagal di 55% "LLM HTTP 503"
- **Bukan bug SpectreMotion.** Proxy 9router neruskan 403 upstream jadi 503: `[codebuddy-intl/deepseek-v4.1-flash] [403]: {"code":11140,"msg":"request illegal","displayMsg":{"en":"Your account has been restricted due to unusual activity"}}` → akun upstream `codebuddy-intl` kena restriction.
- Adapter `app/adapters/llm_openai.py` menganggap 503 = retryable → 3x backoff (5s→10s) → nyerah → pesan "LLM gagal setelah 3 percobaan: LLM HTTP 503" (step "Menganalisis momen viral").
- **Fix:** switch `LLM_MODEL` di `.env` ke **`cx/gpt-5.6-luna`** (jalur codex OAuth; ~2s, JSON mode jalan, timing analyzer rapi). Semua varian `deepseek-v4.1-flash` (cbai/tkh/bai/ahm/ms/oc) mati (402/404/timeout/unavailable). Combo `vibework`/`scene_flow` hidup cuma karena fallback-nya juga nyangkut ke `cx/gpt-5.6-luna`. Restart web+worker. Server dobel 8080/8081 dibersihin jadi satu.
- **Sesi failed yang nyangkut di 55% tidak auto-retry** — user tinggal submit ulang link, atau hapus sesi & bikin baru.

### 2.2 Masalah: klik "Atur & render" ga ada yang kebuka
- **Penyebab:** `app/web/templates/job.html` `openStyleEditor()` manggil `renderHookOverlay()` yang **tidak pernah didefinisikan** → `ReferenceError` sebelum `classList.add('open')`. `previewHookJump()` (tombol "Cek Detik 0s") juga hilang.
- **Fix (hanya `job.html`):** tambah `renderHookOverlay()` (render hook: teks, warna highlight/font, ukuran, radius, box/stroke sesuai state, tampil/sembunyi window 0–3s) + `previewHookJump()` (seek 0s → putar → pause di 3s). Diverifikasi di browser, 0 error console.

### 2.3 Masalah: preview video gepeng
- **Penyebab CSS flex:** `.phone-frame` punya `aspect-ratio: 9/16` tapi sebagai flex-item kena `flex-shrink: 1` → tinggi diperas → rasio ancur.
- **Fix (1 baris `style.css`):** tambah `flex-shrink: 0` di `.phone-frame`. Verifikasi: frame 301×535px (≈9/16).

### 2.4 Pekerjaan utama: audit + tambah opsi customize "Atur & render"
User minta audit ulang (karena "benar2 kacau") + tambah opsi. Dikerjakan paralel: **orchestrator** pegang backend (renderer/pipeline/web), **designer** pegang UI editor (`job.html` + `style.css`).

**Defect audit yang ketemu & diperbaiki:**
- Preview CSS beda sama hasil render (hardcode) → preview sekarang ambil nilai config asli.
- Font fallback palsu (Poppins/Montserrat/Oswald ga ada di sistem, diam-diam jatuh ke Arial) → dibuang dari dropdown, pakai `FONT_LIST` yang valid.
- `highlight_type='background'` == `'current'` → sekarang `background` jadi pill sungguhan.
- `transition sub_*` == `word_*` → `none` benar-benar tanpa animasi, `sub_bounce`/`sub_slide` jadi transisi sebaris.
- Mode subtitle di-hardcode `karaoke` → sekarang bisa `karaoke`/`line`.
- `position` ketiban `margin_v`.
- Banyak knob renderer tak ada UI-nya.
- Tidak ada validasi `style_overrides` → sekarang 400 kalau bukan dict / hook/subtitle/video bukan dict.
- "Simpan default" lossy (`saveAsDefaultHookTemplate` sekarang simpan semua field).
- Font dropdown kosong (`"Arial Bold"` ga ke-normalize) → tambah `normalizeFontFamily()`.
- Warning input color `"#000000@0.6"` → strip `@opacity` sebelum assign ke `<input type="color">`.

**Backend yang diubah:**
- `app/media/renderer.py` (nyaris semua inti): weight-aware font map (`_FONT_FILE_MAP` family→{regular,bold,black}, `_WEIGHT_VARIANTS`, `_resolve_font_by_name(...,font_weight)`, `resolve_font_path`), `_split_color_alpha`/`_hex_to_ass` (`#RRGGBB@opacity`), `build_ass(box_color, box_padding)` BorderStyle 3 fill, `_emit_karaoke` ditulis ulang, `build_filter_chain(background_blur=20)` pakai `boxblur=N:2`.
- `app/pipeline.py`: normalisasi hook/subtitle `box_color`+`box_opacity`→`"#RRGGBB@op"`, hook `shadow`→`shadow_x/y`, hook `y_percent`→`y=h*pct/100`.
- `app/web.py`: `api_render_clip` validasi 400.
- `templates/default_hook.json`: hook `font_weight=700`; subtitle +21 key (mode/font_weight/highlight_type/transition/splitting/word_reveal/box/box_color/box_padding).
- `app/media/overlay.py`: `parse_color` dukung `#rrggbb@alpha`.

### 2.5 KONTRAK PAYLOAD v2 (`style_overrides`) — LOCKED
```jsonc
{
  "preset_id": "...", "position": "...", "hook_text": "...", "hook_enabled": true,
  "hook": { "font_size", "font_color", "highlight_color", "font_name",
            "box", "box_color", "box_opacity", "box_radius", "box_border_w",
            "stroke_w"(0-8), "stroke_color", "shadow", "shadow_color",
            "letter_spacing", "rotate", "max_lines", "y_percent", "display_seconds" },
  "subtitle": { "subtitles_enabled", "mode":"karaoke"|"line", "font_name",
                "font_weight"(400|700|900), "font_size", "font_color", "highlight_color",
                "highlight_type", "transition", "splitting", "words_per_phrase", "word_reveal",
                "outline_color", "outline_w", "shadow", "text_transform",
                "box", "box_color", "box_opacity", "margin_v" },
  "video": { "face_tracking", "dynamic_zoom", "background_blur" }
}
```
`FONT_LIST = ['Arial','Arial Black','Impact','Segoe UI','Trebuchet MS','Tahoma','Verdana','Calibri']`

### 2.6 Bukti verifikasi sesi
- `pytest -q` → **162 passed**.
- E2E #1: POST render dengan override lengkap → output 1080x1920, 33.23s, 9.9MB; frame dicek: hook Arial Black + stroke merah + rotate + box translucent + max 2 baris, highlight pill merah, hook ilang tepat detik 4.
- E2E #2: `hook_enabled=false`, subtitle `mode=line` Verdana 400, tanpa box, blur+zoom off → output 7.6MB; frame: tanpa hook, subtitle satu baris polos. Bukti line-mode & toggle off jalan.
- Modal dicek browser: semua section ada, default bersih, 0 error JS. Payload capture test (fetch distub) membuktikan UI→state→payload + preview sinkron.
- New control ids (untuk referensi): `hk-font-family`, `hk-stroke-on/color`, `hk-shadow-range/color`, `hk-letterspacing-range`, `hk-rotate-range`, `hk-maxlines-seg`, `hk-box-color/hex/opacity-range`, `hk-boxpad-range`, `hk-ypos-range`, `hk-duration-range`, `submode-karaoke/line`, `ed-font-weight`, `ed-words-per-phrase`, `ed-sub-shadow`, `ed-box-color-picker`, `ed-sub-box-opacity`, `ed-bg-blur`, `ed-zoom`.

---

## 3. Kondisi Sekarang (terverifikasi 2026-11-03)

- **Test:** `.venv\Scripts\python.exe -m pytest -q` → **162 passed**, 23 warnings.
- **Server:** listen `127.0.0.1:8080` PID 33772 (reloader dari sesi render).
- **Git:** perubahan sesi render **belum di-commit**. `git diff --stat`: renderer.py (+235), web.py (+53), pipeline.py, job.html (+721), style.css (+1127), dll; `templates/default_hook.json` (+10). Untracked: `MULAI_PERSONAL.bat`, `MULAI_PRODUCTION.bat`, `app/web/templates/landing.html`, `tests/test_personal_mode.py`.
- **Pre-existing (JANGAN di-revert, di luar sesi render):** modifikasi di `app/auth.py`, `app/config.py`, `app/hookstudio.py`, `history.html`, `index.html`, `login.html`, `tests/test_auth_system.py`, `tests/test_hook_preview_integration.py`.

---

## 4. Yang Belum / Next Steps

Dari catatan sesi (belum ada yang blocking):
1. **Commit** perubahan sesi render (belum di-commit) — misahin kalau perlu dari modifikasi pre-existing.
2. **Known limitations (bukan bug, dipakai sengaja):**
   - `ponytail:` — preview **blur latar** cuma `filter: blur(value*0.4)` (CSS ga bisa misahin subjek tanpa matte/segmentasi). Render asli pakai `boxblur`.
   - `ponytail:` — preview **dynamic zoom** statis `scale(1.03)`; render asli zoom bertiming.
   - Teks hook kelewat panjang dipotong tanpa elipsis (dibatasi `max_lines`).
   - `splitting` chunk (mis. `20letters`) → pill highlight nutupin satu chunk, bukan satu kata; buat per-kata pilih `words`.
   - `position` di-override `margin_v`; `preset_id` merge hook+subtitle preset (harmless karena semua field dikirim eksplisit).
3. **Cosmetic:** `<link>` Google-Fonts Montserrat/Poppins/Oswald masih ada di `<head>` (ga ngaruh ke renderer). Error 404 console cuma `favicon.ico`.
4. Sesi bisa lanjut ke roadmap fase berikutnya per `docs/IMPLEMENTATION_PLAN.md` (Phase 3 Web UX / preset library, dst).

---

## 5. Gotcha & Konvensi

- Shell = **PowerShell 5.1**, `&&` **tidak** jalan (pakai `;` / `if ($?)`). Venv: `.venv`.
- Jalankan Python via `.venv\Scripts\python.exe` biar dependency (fastapi, opencv, dll) kepakai.
- `.env` ga di-reload oleh `--reload` → restart penuh setelah ubah `.env`.
- CSS di-cache browser → selalu hard reload (Ctrl+F5).
- `chrome-devtools` MCP sering reconnect; page id ganti → `list_pages`/`new_page` lagi kalau "No page found".
- Referensi file:line penting ada di §1.6 & §2; nomor baris bisa bergeser setelah edit.

### Sesi terkait (arsip DB opencode)
- `ses_e62fdd60effeIKM7ILppq5hDhW` — **"Sesi render SpectreMotion gagal: LLM HTTP 503"** (sesi yang dirangkum di sini).
- `ses_e616e64a1ffe3UnBgBzPQ8p6xq` — audit style editor pipeline (@explorer).
- `ses_e6168a569ffe94b09CzMy0a3IR` — Editor UI: add options + align preview (@designer).
- `ses_e6844cfe1ffe9DaaKi2GXCCb8N` — "Analisis proyek" (2026-11-01).
- `ses_e681b49ebffernPOjMexhholUS` — "Redesign SpectreMotion UI total" (@designer).

# Background music (BGM) library

Taruh file BGM di folder ini. Format yang didukung: `.mp3`, `.wav`, `.m4a`,
`.aac`, `.ogg`.

- Nama file (tanpa ekstensi) otomatis jadi nama track di editor.
- Track muncul di `GET /api/bgm/tracks` (urut alfabetis) dan bisa dipilih lewat
  payload render `style_overrides.audio.bgm_track` (isi `id` = nama file).
- File bisa lebih pendek dari klip; renderer otomatis me-loop-nya.
- File di folder ini tidak di-commit (kecuali `.gitkeep`/`README.md`).

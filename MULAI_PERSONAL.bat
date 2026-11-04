@echo off
REM ============================================================
REM  SpectreMotion - VERSI PRIBADI (single-user, tanpa login)
REM  Langsung masuk ke halaman studio, tanpa landing/login.
REM  Dipakai lokal saja. Jangan diekspos ke internet.
REM  Buka: http://127.0.0.1:8080
REM ============================================================
set "SPECTRE_PERSONAL=1"
call "%~dp0JALANKAN_WEB.bat"

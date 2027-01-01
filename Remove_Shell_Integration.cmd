@echo off
setlocal
cd /d "%~dp0"
title GlyphPDF - Remove Shell Integration
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install_Shell_Integration.ps1" -Uninstall
pause

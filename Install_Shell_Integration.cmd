@echo off
setlocal
cd /d "%~dp0"
title GlyphPDF - Install Shell Integration
powershell.exe -NoProfile -ExecutionPolicy Bypass -File "%~dp0Install_Shell_Integration.ps1"
if errorlevel 1 (echo Installation failed. Build the EXE first and retry.)
pause

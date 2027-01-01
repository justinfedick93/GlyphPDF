@echo off
setlocal
cd /d "%~dp0"
title GlyphPDF - Make Release
if not exist ".venv\Scripts\python.exe" (
 echo Run Build_EXE.cmd first.
 pause
 exit /b 1
)
for /f "tokens=2 delims='" %%v in ('findstr /b /c:"VERSION = " app.py') do set "GLYPH_VERSION=%%v"
set "ISCC="
for /d %%d in ("%ProgramFiles(x86)%\Inno Setup*" "%ProgramFiles%\Inno Setup*") do if exist "%%~d\ISCC.exe" set "ISCC=%%~d\ISCC.exe"
if not defined ISCC (
 echo Inno Setup is needed to build the installer. Get it from https://jrsoftware.org/isinfo.php
 pause
 exit /b 1
)
"%ISCC%" installer.iss
if errorlevel 1 (
 echo The installer could not be built.
 pause
 exit /b 1
)
set /p BASE=Web folder the update will be uploaded to (https://.../glyph/): 
set /p NOTES=What changed (one line): 
".venv\Scripts\python.exe" make_release.py "%BASE%" "%NOTES%"
pause

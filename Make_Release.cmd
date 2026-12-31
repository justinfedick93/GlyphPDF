@echo off
setlocal
cd /d "%~dp0"
title Glyph - Make Release
if not exist ".venv\Scripts\python.exe" (
 echo Run Build_EXE.cmd first.
 pause
 exit /b 1
)
set /p BASE=Web folder the update will be uploaded to (https://.../glyph/): 
set /p NOTES=What changed (one line): 
".venv\Scripts\python.exe" make_release.py "%BASE%" "%NOTES%"
pause

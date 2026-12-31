@echo off
setlocal
cd /d "%~dp0"
title Glyph - Build
where py >nul 2>&1
if not errorlevel 1 (set "PY=py -3") else (set "PY=python")
%PY% --version >nul 2>&1
if errorlevel 1 (
 echo ERROR: Python 3 is required to build Glyph.
 pause
 exit /b 1
)
if not exist ".venv\Scripts\python.exe" (
 %PY% -m venv .venv
 if errorlevel 1 goto :fail
)
set "VENV=.venv\Scripts\python.exe"
"%VENV%" -m pip install --upgrade pip
if errorlevel 1 goto :fail
"%VENV%" -m pip install -r requirements.txt
if errorlevel 1 goto :fail
"%VENV%" -m PyInstaller --noconfirm --clean --onefile --windowed --name Glyph --icon "glyph.ico" --add-data "glyph.ico;." --add-data "glyph.png;." --add-data "config.json;." app.py
if errorlevel 1 goto :fail
echo.
copy /y "Logging_Plan.gfl" "dist\Logging_Plan.gfl" >nul
echo SUCCESS: %CD%\dist\Glyph.exe
echo Send that one file to your tech. Nothing else needs installing.
echo To publish it as an update, run Make_Release.cmd next.
pause
exit /b 0
:fail
echo.
echo BUILD FAILED. Review errors above.
pause
exit /b 1

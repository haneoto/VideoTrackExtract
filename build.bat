@echo off
cd /d "%~dp0"
set PY=
where py >nul 2>nul
if not errorlevel 1 set PY=py
if "%PY%"=="" set PY=python

echo [1/2] Installing dependencies...
%PY% -m pip install --upgrade pyside6-essentials pyinstaller
if errorlevel 1 goto fail

echo [2/2] Building exe...
%PY% -m PyInstaller --noconfirm --clean --onefile --windowed ^
  --name VideoTrackExtract ^
  --icon app.ico ^
  --add-data "app.ico;." ^
  --exclude-module PySide6.QtNetwork ^
  --exclude-module PySide6.QtQml ^
  --exclude-module PySide6.QtQuick ^
  --exclude-module PySide6.QtPdf ^
  video_track_extract.py
if errorlevel 1 goto fail

echo.
echo Done: dist\VideoTrackExtract.exe
echo Put ffmpeg.exe and ffprobe.exe next to the exe.
goto end

:fail
echo.
echo Build failed. See the error above.

:end
echo.
pause

@echo off
setlocal
cd /d "%~dp0"

python -m pip install --upgrade pip
python -m pip install -r requirements.txt

python -m PyInstaller --noconfirm --clean --onefile --windowed --collect-all customtkinter --name "DownloadSongForLazyPipl" app.py

echo.
if exist "dist\DownloadSongForLazyPipl.exe" (
  echo Build OK: dist\DownloadSongForLazyPipl.exe
) else (
  echo Build failed.
  exit /b 1
)

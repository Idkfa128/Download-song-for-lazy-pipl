@echo off
setlocal
cd /d "%~dp0"

python -m pip install --disable-pip-version-check --upgrade pip
python -m pip install --disable-pip-version-check -r requirements.txt

python -m PyInstaller --noconfirm --clean build.spec

echo.
if exist "dist\DownloadSongForLazyPipl.exe" (
  copy /Y "dist\DownloadSongForLazyPipl.exe" "DownloadSongForLazyPipl.exe" >nul
  echo Build OK: dist\DownloadSongForLazyPipl.exe
  echo Copied to: DownloadSongForLazyPipl.exe
) else (
  echo Build failed.
  exit /b 1
)

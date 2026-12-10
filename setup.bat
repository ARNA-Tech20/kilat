@echo off
chcp 65001 >nul
title Kilat - Pemasangan
cd /d "%~dp0"
echo.
echo  ==== KILAT : pemasangan satu klik ====
echo.
where python >nul 2>nul || (echo [!] Python tidak dijumpai. Pasang dari python.org dan tanda "Add python.exe to PATH". & pause & exit /b 1)

echo [1/4] Memasang pustaka Python...
python -m pip install --upgrade pip >nul
python -m pip install --upgrade -r requirements.txt || (echo [!] Gagal pasang pustaka & pause & exit /b 1)

if not exist tools mkdir tools
if exist tools\aria2c.exe (
  echo [2/4] aria2 sudah ada.
) else (
  echo [2/4] Memuat turun enjin aria2 ^(~2 MB^)...
  powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $z=Join-Path $env:TEMP 'aria2.zip'; $x=Join-Path $env:TEMP 'aria2x'; Invoke-WebRequest 'https://github.com/aria2/aria2/releases/download/release-1.37.0/aria2-1.37.0-win-64bit-build1.zip' -OutFile $z; Expand-Archive -Force $z $x; Copy-Item (Get-ChildItem $x -Recurse -Filter aria2c.exe | Select-Object -First 1).FullName 'tools\'" || echo [!] aria2 gagal dimuat turun - Kilat masih boleh guna enjin terbina dalam.
)

if exist tools\ffmpeg.exe goto haveff
choice /C YN /M "[3/4] Pasang FFmpeg untuk video HD 1080p+ dan sari kata terbenam (muat turun ~100 MB)?"
if errorlevel 2 goto skipff
powershell -NoProfile -ExecutionPolicy Bypass -Command "$ErrorActionPreference='Stop'; $z=Join-Path $env:TEMP 'ffmpeg.zip'; $x=Join-Path $env:TEMP 'ffmpegx'; Invoke-WebRequest 'https://www.gyan.dev/ffmpeg/builds/ffmpeg-release-essentials.zip' -OutFile $z; Expand-Archive -Force $z $x; Copy-Item (Get-ChildItem $x -Recurse -Filter ffmpeg.exe | Select-Object -First 1).FullName 'tools\'" || echo [!] FFmpeg gagal - video masih boleh dimuat turun dalam kualiti biasa.
goto skipff
:haveff
echo [3/4] FFmpeg sudah ada.
:skipff

if exist "%ProgramFiles%\7-Zip\7z.exe" goto have7z
choice /C YN /M "[4/4] Pasang 7-Zip supaya Kilat boleh ekstrak fail RAR secara automatik?"
if errorlevel 2 goto done
winget install -e --id 7zip.7zip --silent --accept-package-agreements --accept-source-agreements || echo [!] 7-Zip gagal dipasang - ZIP/7z masih boleh diekstrak.
goto done
:have7z
echo [4/4] 7-Zip sudah ada.
:done
echo.
echo  Siap! Jalankan Kilat dengan dua kali klik "Kilat.bat"
echo  atau bina fail .exe dengan "build.bat".
echo.
pause

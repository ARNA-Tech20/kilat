@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo Membina Kilat.exe ...
python -m pip install --upgrade pyinstaller >nul
python -m PyInstaller --noconfirm --onedir --windowed --name Kilat --icon kilat.ico ^
  --add-data "ui;ui" --collect-all yt_dlp --collect-all webview --collect-all miniupnpc --collect-all Crypto --collect-all py7zr --hidden-import pystray._win32 kilat.py || (pause & exit /b 1)
if exist tools xcopy /E /I /Y tools dist\Kilat\tools >nul
xcopy /E /I /Y extension dist\Kilat\extension >nul
echo.
echo Siap! Folder app: dist\Kilat   (jalankan dist\Kilat\Kilat.exe)
echo Boleh salin seluruh folder dist\Kilat ke mana-mana / pin Kilat.exe ke taskbar.
pause

@echo off
chcp 65001 >nul
title Tek dosyalik .exe olusturuluyor
cd /d "%~dp0"
rem Bu dosya, BASLAT.bat en az bir kez calistiktan sonra kullanilmalidir.
set "PY="
py -3 -c "import sys" >nul 2>nul && set "PY=py -3"
if not defined PY python -c "import sys" >nul 2>nul && set "PY=python"
if not defined PY (
  echo Once BASLAT.bat'i calistirip Python'u kurun.
  pause
  exit /b 1
)
echo PyInstaller kuruluyor...
%PY% -m pip install --upgrade --user pyinstaller pillow numpy opencv-python pillow-heif PySide6 send2trash
echo .exe olusturuluyor, birkac dakika surebilir...
%PY% -m PyInstaller --noconfirm --onefile --windowed --name BenzerFotografBul ^
  --icon ikon.ico --add-data "ikon.ico;." --add-data "ikon.png;." ^
  --collect-all pillow_heif uygulama.py
if exist "dist\BenzerFotografBul.exe" (
  copy /y "dist\BenzerFotografBul.exe" "%~dp0BenzerFotografBul.exe" >nul
  rmdir /s /q build >nul 2>nul
  rmdir /s /q dist >nul 2>nul
  del /q BenzerFotografBul.spec >nul 2>nul
  echo.
  echo  Hazir: BenzerFotografBul.exe bu klasorde olusturuldu.
  echo  Artik Python olmayan bilgisayarlarda da cift tiklayarak calistirabilirsiniz.
) else (
  echo  .exe olusturulamadi, yukaridaki hata mesajlarina bakin.
)
pause

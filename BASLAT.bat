@echo off
chcp 65001 >nul
title Benzer Fotograf ve Video Bulucu
cd /d "%~dp0"

rem --- Python'u bul ---
set "PY="
set "PYW="
py -3 -c "import sys" >nul 2>nul && (set "PY=py -3" & set "PYW=pyw -3")
if not defined PY python -c "import sys" >nul 2>nul && (set "PY=python" & set "PYW=pythonw")
if not defined PY (
  echo.
  echo  Bilgisayarinizda Python bulunamadi.
  echo  Acilan sayfadan Python'u indirip kurun.
  echo  ONEMLI: Kurulumun ilk ekraninda "Add python.exe to PATH" kutusunu isaretleyin.
  echo  Kurulum bitince bu dosyaya tekrar cift tiklayin.
  echo.
  start "" "https://www.python.org/downloads/"
  pause
  exit /b 1
)

rem --- Gerekli paketler (sadece ilk seferde kurulur) ---
%PY% -c "import PIL, numpy, cv2, pillow_heif, PySide6, send2trash" >nul 2>nul
if errorlevel 1 (
  echo Ilk calistirma: gerekli paketler kuruluyor, bu birkac dakika surebilir...
  %PY% -m pip install --upgrade --user pillow numpy opencv-python pillow-heif PySide6 send2trash
  %PY% -c "import PIL, numpy, PySide6" >nul 2>nul
  if errorlevel 1 (
    echo.
    echo  Paketler kurulamadi. Internet baglantinizi kontrol edip tekrar deneyin.
    pause
    exit /b 1
  )
)

rem --- Yuz tanima icin yeterince yeni OpenCV gerekli
%PY% -c "import cv2; cv2.FaceDetectorYN; cv2.FaceRecognizerSF" >nul 2>nul
if errorlevel 1 (
  echo OpenCV guncelleniyor ^(yuz tanima icin^)...
  %PY% -m pip install --upgrade --user opencv-python
)

rem --- Uygulamayi ac (siyah pencere kapanir) ---
start "" %PYW% "%~dp0uygulama.py" %*

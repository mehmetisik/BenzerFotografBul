@echo off
cd /d "%~dp0"
powershell -NoProfile -ExecutionPolicy Bypass -Command "$d=[Environment]::GetFolderPath('Desktop'); $s=(New-Object -ComObject WScript.Shell).CreateShortcut((Join-Path $d 'Benzer Fotograf Bulucu.lnk')); $s.TargetPath='%~dp0BASLAT.bat'; $s.WorkingDirectory='%~dp0'; $s.IconLocation='%~dp0ikon.ico,0'; $s.WindowStyle=7; $s.Description='Benzer Fotograf ve Video Bulucu'; $s.Save()"
if errorlevel 1 (
  echo Kisayol olusturulamadi.
  pause
  exit /b 1
)
echo Masaustune "Benzer Fotograf Bulucu" kisayolu eklendi.
timeout /t 3 >nul

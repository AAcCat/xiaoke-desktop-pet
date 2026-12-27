@echo off
setlocal
cd /d "%~dp0"
if /i not "%~1"=="--worker" (
  wscript.exe //nologo "%~dp0Start-Live.vbs"
  exit /b
)
set "deskpet_python=py -3"
where py >nul 2>nul
if errorlevel 1 set "deskpet_python=python"
set "PYTHONUTF8=1"
> "%~dp0startup.log" echo Starting Xiaoke Desktop Pet
%deskpet_python% -c "from media import Image; raise SystemExit(Image is None)" >> "%~dp0startup.log" 2>&1
if errorlevel 1 %deskpet_python% -m pip install --disable-pip-version-check --retries 1 --timeout 8 --upgrade --target "%~dp0image_deps" "Pillow>=10.4" >> "%~dp0startup.log" 2>&1
%deskpet_python% desktop.py --live >> "%~dp0startup.log" 2>&1
exit /b %errorlevel%

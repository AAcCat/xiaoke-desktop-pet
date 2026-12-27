@echo off
setlocal
cd /d "%~dp0"
set "deskpet_python=py -3"
where py >nul 2>nul
if errorlevel 1 set "deskpet_python=python"
%deskpet_python% -c "from media import Image; raise SystemExit(Image is None)"
if errorlevel 1 %deskpet_python% -m pip install --disable-pip-version-check --retries 1 --timeout 8 --upgrade --target "%~dp0image_deps" "Pillow>=10.4"
%deskpet_python% desktop.py --animation-preview
if errorlevel 1 pause

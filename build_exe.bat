@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
  where py >nul 2>nul
  if %errorlevel%==0 (py -3 -m venv .venv) else (python -m venv .venv)
  if errorlevel 1 (
    echo Python 3.10 or newer was not found. Install it from https://www.python.org/downloads/
    pause
    exit /b 1
  )
)
".venv\Scripts\python.exe" -m pip install --upgrade pip
".venv\Scripts\python.exe" -m pip install -r requirements.txt pyinstaller
if errorlevel 1 (
  echo Package installation failed.
  pause
  exit /b 1
)
".venv\Scripts\python.exe" -m PyInstaller --noconfirm --clean --windowed --name LEDStrip ^
  --icon assets\icon.ico --add-data "assets;assets" ^
  --collect-submodules bleak --collect-submodules winrt --collect-all soundcard ^
  --hidden-import mss.windows main.py
if errorlevel 1 (
  echo Build failed.
  pause
  exit /b 1
)
echo.
echo Done: dist\LEDStrip\LEDStrip.exe  (copy the whole dist\LEDStrip folder)
pause

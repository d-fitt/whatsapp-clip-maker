@echo off
setlocal
cd /d "%~dp0"
set "CLIP_PYTHON="
if exist ".runtime\Scripts\python.exe" set "CLIP_PYTHON=.runtime\Scripts\python.exe"
if not defined CLIP_PYTHON if exist "work\runtime\Scripts\python.exe" set "CLIP_PYTHON=work\runtime\Scripts\python.exe"
if not defined CLIP_PYTHON (
  where python.exe >nul 2>&1
  if errorlevel 1 (
    echo Python 3.10 or newer is required. See README.md for setup.
    pause
    exit /b 1
  )
  python -m venv .runtime
  if errorlevel 1 goto failed
  set "CLIP_PYTHON=.runtime\Scripts\python.exe"
)
"%CLIP_PYTHON%" -c "import yt_dlp" >nul 2>&1
if errorlevel 1 (
  echo Installing the YouTube helper for Clip Maker...
  "%CLIP_PYTHON%" -m pip install -r requirements.txt
  if errorlevel 1 echo YouTube lookup is unavailable. Local clips and start links still work.
)
if not exist "work\native-build\player_runtime\EmbeddedPlayer.dll" (
  echo Preparing the embedded YouTube player...
  "%CLIP_PYTHON%" -m pip install -r requirements-build.txt
  if not errorlevel 1 "%CLIP_PYTHON%" build_windows.py --prepare-player
)
"%CLIP_PYTHON%" windows_app.py
if errorlevel 1 goto failed
exit /b 0

:failed
echo Clip Maker could not start. See the message above or README.md.
pause
exit /b 1

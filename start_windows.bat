@echo off
rem Radixyn Notes on a Windows PC. Double-click this file. The first run installs everything (10-20 minutes).
setlocal
cd /d "%~dp0"
title Radixyn Notes

where py >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Get Python 3.11 or newer from python.org and tick "Add python.exe to PATH".
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo Making a private Python folder for the app...
  py -3 -m venv .venv
  if errorlevel 1 goto fail
)

if not exist ".venv\installed-0.7.txt" (
  echo Installing the parts the app needs. This takes a while the first time...
  ".venv\Scripts\python.exe" -m pip install --upgrade pip
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt
  if errorlevel 1 goto fail
  echo ok> ".venv\installed-0.7.txt"
)

if not exist ".env" (
  > ".env" echo DEEPSEEK_API_KEY=
  >> ".env" echo RSUM_DATA_DIR=data
  >> ".env" echo RADIXYN_ACCOUNTS_DB=data/accounts.db
  >> ".env" echo RSUM_PUBLIC_URL=http://localhost:8010
  >> ".env" echo RSUM_DAILY_AI_BUDGET=0.50
  echo.
  echo Notepad will open. Put your DeepSeek key after DEEPSEEK_API_KEY= then save and close Notepad.
  pause
  notepad ".env"
)

where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo.
  echo ffmpeg is missing, so audio and video files won't work ^(PDF, Word and PowerPoint still do^).
  echo To add it, open PowerShell and run:  winget install Gyan.FFmpeg
  echo then close this window and double-click start_windows.bat again.
  echo.
)

echo.
echo Starting Radixyn Notes at http://localhost:8010  (close this window to stop it)
start "" powershell -NoProfile -WindowStyle Hidden -Command "Start-Sleep 6; Start-Process 'http://localhost:8010'"
".venv\Scripts\python.exe" -m uvicorn app.main:app --host 127.0.0.1 --port 8010
pause
exit /b 0

:fail
echo.
echo Something went wrong above. Copy the red or last lines and send them to Claude.
pause
exit /b 1

@echo off
cd /d %~dp0
where ffmpeg >nul 2>nul
if errorlevel 1 (
  echo ffmpeg nahi mila. MOV/HEVC video padhne ke liye ffmpeg zaroori hai.
  where winget >nul 2>nul
  if not errorlevel 1 (
    echo winget se ffmpeg install kar raha hun...
    winget install --id Gyan.FFmpeg -e --accept-source-agreements --accept-package-agreements
    echo.
    echo Install ho gaya ho to ye window band karke run.bat dobara chalao.
    pause
    exit /b
  ) else (
    echo Command Prompt me chalao: winget install Gyan.FFmpeg
    echo Phir run.bat dobara chalao.
    pause
    exit /b
  )
)
if not exist .venv (
  py -m venv .venv
)
.venv\Scripts\python -m pip install -q -r requirements.txt
.venv\Scripts\python app.py
pause

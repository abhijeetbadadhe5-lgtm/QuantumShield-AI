@echo off
setlocal
cd /d "%~dp0"
title QuantumShield AI
if "%QS_PORT%"=="" set QS_PORT=8501

where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install Python 3.11 or newer from https://www.python.org/downloads/
  echo ^(tick "Add python.exe to PATH" in the installer^), then run this file again.
  pause
  exit /b 1
)

if not exist ".venv\Scripts\python.exe" (
  echo First run: preparing QuantumShield. This takes a minute and needs internet once.
  python -m venv .venv
  if errorlevel 1 ( echo Could not create the environment. & pause & exit /b 1 )
)

if not exist ".venv\.installed" (
  ".venv\Scripts\python.exe" -m pip install -r requirements.txt --disable-pip-version-check --quiet
  if errorlevel 1 ( echo Installing the components failed. Check your internet connection and run again. & pause & exit /b 1 )
  echo ok> ".venv\.installed"
)

echo.
echo QuantumShield is starting at http://localhost:%QS_PORT%
echo Keep this window open while you use it. Close it to stop QuantumShield.
echo.
if not defined QS_NO_BROWSER start "" "http://localhost:%QS_PORT%"
".venv\Scripts\python.exe" -m streamlit run app\streamlit_app.py --server.address 127.0.0.1 --server.port %QS_PORT% --server.headless true --browser.gatherUsageStats false
pause

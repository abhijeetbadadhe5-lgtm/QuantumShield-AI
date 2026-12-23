# One-time setup. Run from the project folder:  .\setup.ps1
$ErrorActionPreference = "Stop"
python --version
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install --upgrade pip
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -m pytest -q
Write-Host "`nSetup done. Start the app with:  .\run.ps1"

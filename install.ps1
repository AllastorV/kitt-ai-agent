$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
Write-Host "K.I.T.T. AI Agent setup" -ForegroundColor Red
if (Get-Command uv -ErrorAction SilentlyContinue) {
    uv venv --python 3.11 .venv
    uv pip install --python .venv\Scripts\python.exe -r requirements.txt
} elseif (Get-Command py -ErrorAction SilentlyContinue) {
    py -3.11 -m venv .venv
    .venv\Scripts\python.exe -m pip install --upgrade pip
    .venv\Scripts\python.exe -m pip install -r requirements.txt
} else {
    Write-Host "Python 3.11 or uv is required: https://www.python.org/downloads/ or https://docs.astral.sh/uv/" -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
}
if (-not (Test-Path .venv\Scripts\pythonw.exe)) {
    Write-Host "Setup failed." -ForegroundColor Yellow
    Read-Host "Press Enter to close"
    exit 1
}
Write-Host "Setup complete. Starting K.I.T.T." -ForegroundColor Green

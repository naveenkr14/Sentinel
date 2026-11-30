# Start Sentinel from its own project root using the project virtual environment.
$projectRoot = Split-Path -Parent $PSScriptRoot
$python = Join-Path $projectRoot '.venv\Scripts\python.exe'
if (-not (Test-Path -LiteralPath $python)) {
    throw "Sentinel Python environment not found at $python"
}

Start-Process -FilePath $python -WorkingDirectory $projectRoot -ArgumentList '-m', 'uvicorn', 'app.main:app', '--app-dir', (Join-Path $projectRoot 'backend'), '--host', '127.0.0.1', '--port', '8000', '--reload'
Set-Location (Join-Path $projectRoot 'frontend')
npm run dev

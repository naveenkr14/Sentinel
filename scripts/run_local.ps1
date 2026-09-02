# Start the Sentinel API and Vite dashboard in two PowerShell processes.
Start-Process powershell -ArgumentList '-NoExit', '-Command', 'uvicorn app.main:app --app-dir backend --reload'
Set-Location frontend
npm run dev

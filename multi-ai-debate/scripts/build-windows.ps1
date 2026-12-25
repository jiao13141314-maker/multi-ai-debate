
$ErrorActionPreference = "Stop"
Write-Host "Building shared frontend..."
Push-Location "$PSScriptRoot/../web"
npm install
npm run build
Pop-Location

Write-Host "Building bundled local backend..."
Push-Location "$PSScriptRoot/../server"
python -m pip install -r requirements.txt pyinstaller
pyinstaller --onefile --name debate-server --distpath ../web/src-tauri/binaries --add-data "../web/dist;web/dist" main.py
Pop-Location

Push-Location "$PSScriptRoot/../web"
npx tauri build
Pop-Location
Write-Host "Installer is under web/src-tauri/target/release/bundle/"

# Собирает dist\Shotter\Shotter.exe и установщик dist\Shotter-Windows-Setup.exe. Запускать в Windows.
param([string]$Version = "0.0.0")
$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m PyInstaller --noconfirm --clean --windowed --name Shotter --icon assets\Shotter.ico `
  --add-data "assets\Shotter.ico;assets" --distpath dist --workpath build main.py
if ($LASTEXITCODE) { throw "PyInstaller: $LASTEXITCODE" }
& "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe" "/DVersion=$Version" packaging\shotter.iss
if ($LASTEXITCODE) { throw "Inno Setup: $LASTEXITCODE" }

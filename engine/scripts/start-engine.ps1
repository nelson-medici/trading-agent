# scripts/start-engine.ps1
# Script para iniciar el engine con logging
# Mata instancias previas del engine antes de arrancar
$ErrorActionPreference = "Continue"

# Kill previous engine instances (python processes running src.cli.main)
$existing = Get-WmiObject Win32_Process | Where-Object {
    $_.Name -eq "python.exe" -and $_.CommandLine -like "*src.cli.main*run*"
}
if ($existing) {
    Write-Host "[engine] Matando instancia previa del engine..."
    $existing | ForEach-Object {
        Stop-Process -Id $_.ProcessId -Force -ErrorAction SilentlyContinue
        Write-Host "[engine] Killed PID $($_.ProcessId)"
    }
    Start-Sleep -Seconds 2
}

# El pull ya lo hizo launch-engine.ps1; no repetirlo.

$logDir = Join-Path $PSScriptRoot "..\logs"
if (-not (Test-Path $logDir)) { New-Item -ItemType Directory -Path $logDir | Out-Null }
$date = Get-Date -Format "yyyy-MM-dd"
$logFile = Join-Path $logDir "engine-$date.log"
Set-Location (Join-Path $PSScriptRoot "..")
Write-Host "[engine] Starting engine... (log: $logFile)"
# Consola y log en UTF-8: sin esto PowerShell relee la salida del engine como cp1252 y los
# acentos/flechas llegan rotos al Tee y al archivo.
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"
poetry run python -m src.cli.main run *>&1 | Tee-Object -FilePath $logFile -Append

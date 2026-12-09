# scripts/start-recorder.ps1
# Graba libro de órdenes, flujo y liquidaciones de Binance en engine\data\book.
# Corre en su propia ventana, separado del engine. Si se corta, se relanza solo.
$ErrorActionPreference = "Continue"
[Console]::OutputEncoding = [System.Text.Encoding]::UTF8
$env:PYTHONUTF8 = "1"
$Host.UI.RawUI.WindowTitle = "Quant.Agent · Recorder"
Set-Location (Join-Path $PSScriptRoot "..")
while ($true) {
    Write-Host "[recorder] iniciando... (Ctrl+C dos veces para salir)"
    poetry run python -m src.research.book_recorder
    Write-Host "[recorder] el proceso terminó; reintento en 10 segundos"
    Start-Sleep -Seconds 10
}

# Forzar detención si hay errores
$ErrorActionPreference = "Stop"

# Moverse a la carpeta donde está este script
Set-Location $PSScriptRoot

Write-Host "=========================================" -ForegroundColor Cyan
Write-Host "  INICIANDO AGENTE MINDRIFT" -ForegroundColor Cyan
Write-Host "=========================================" -ForegroundColor Cyan

Write-Host "[1/3] Activando entorno virtual..." -ForegroundColor Yellow
if (Test-Path ".\.venv\Scripts\Activate.ps1") {
    & ".\.venv\Scripts\Activate.ps1"
} else {
    Write-Host "ERROR: No se encontró .venv. Crea el entorno virtual primero." -ForegroundColor Red
    pause
    exit
}

Write-Host "[2/3] Iniciando Edge con CDP..." -ForegroundColor Yellow
if (Test-Path ".\scripts\start_edge_cdp.ps1") {
    Start-Process powershell -ArgumentList "-ExecutionPolicy Bypass -File `"$PSScriptRoot\scripts\start_edge_cdp.ps1`""
} else {
    Write-Host "ADVERTENCIA: No se encontró scripts\start_edge_cdp.ps1. Abre Edge con CDP manualmente." -ForegroundColor DarkYellow
}

Write-Host "[3/3] Esperando 2 segundos y lanzando la GUI..." -ForegroundColor Yellow
Start-Sleep -Seconds 2
Start-Process python -ArgumentList "`"$PSScriptRoot\launcher\launcher.py`""

Write-Host "¡Agente iniciado con éxito! Puedes cerrar esta ventana." -ForegroundColor Green
pause

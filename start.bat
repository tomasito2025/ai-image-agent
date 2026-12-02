@echo off
cd /d "%~dp0"

REM Usar python del venv si existe, si no usar el del sistema
if exist ".venv\Scripts\python.exe" (
    set PYTHON=.venv\Scripts\python.exe
) else (
    set PYTHON=python
    echo ADVERTENCIA: No se encontro .venv, usando python del sistema.
)

REM Lanzar la GUI del agente
start "" %PYTHON% launcher\launcher.py

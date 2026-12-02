@echo off
REM Cambiar al directorio donde está este archivo
cd /d "%~dp0"

echo.
echo  =============================================
echo    AI IMAGE EVALUATOR  --  MINDRIFT
echo  =============================================
echo.

REM ── Verificar entorno virtual ─────────────────────────────────────────────
if not exist ".venv\Scripts\activate.bat" (
    echo  AVISO: No se encontro un entorno virtual utilizable.
    echo  Se intentara usar el Python instalado en el sistema.
)
set "PYTHON_CMD=.venv\Scripts\python.exe"
"%PYTHON_CMD%" -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo  AVISO: El entorno .venv esta roto. Buscando Python del sistema...
    set "PYTHON_CMD=%LOCALAPPDATA%\Python\bin\python.exe"
    if not exist "%LOCALAPPDATA%\Python\bin\python.exe" set "PYTHON_CMD=python.exe"
    "%LOCALAPPDATA%\Python\bin\python.exe" -c "import sys" >nul 2>&1
    if errorlevel 1 (
        python.exe -c "import sys" >nul 2>&1
        if errorlevel 1 (
            echo  ERROR: No se encontro un interprete de Python funcional.
            echo  Reinstala Python 3.12/3.13 y vuelve a crear .venv.
            pause
            exit /b 1
        )
        set "PYTHON_CMD=python.exe"
    )
)

REM ── Seleccion de Modo de Decision ─────────────────────────────────────────
echo  =============================================
echo    MODO DE DECISION
echo  =============================================
echo.
echo    [1]  AUTONOMO
echo         La IA analiza y envia automaticamente
echo.
echo    [2]  ASISTIDO  (Human-in-the-Loop)
echo         La IA recomienda, TU decides
echo.
echo  =============================================
echo.

:ask_mode
set "DECISION_MODE="
set /p DECISION_MODE="  Ingresa tu eleccion (1 o 2): "

if "%DECISION_MODE%"=="1" (
    echo.
    echo  Aplicando modo AUTONOMO...
    "%PYTHON_CMD%" scripts\set_mode.py true
    if errorlevel 1 (
        echo  ERROR al actualizar .env
        pause
        exit /b 1
    )
    goto launch
)

if "%DECISION_MODE%"=="2" (
    echo.
    echo  Aplicando modo ASISTIDO...
    "%PYTHON_CMD%" scripts\set_mode.py false
    if errorlevel 1 (
        echo  ERROR al actualizar .env
        pause
        exit /b 1
    )
    goto launch
)

echo.
echo  [!] Opcion invalida. Ingresa 1 o 2.
echo.
goto ask_mode

:launch
echo.
echo  =============================================
echo  [1/3] Verificando Pillow para imagenes...
echo  =============================================
"%PYTHON_CMD%" -c "from PIL import Image" 2>nul
if errorlevel 1 (
    echo  Instalando Pillow...
    "%PYTHON_CMD%" -m pip install Pillow -q
)

echo.
echo  =============================================
echo  [2/3] Iniciando Edge con CDP...
echo  =============================================
if exist "scripts\start_edge_cdp.ps1" (
    start "" powershell -ExecutionPolicy Bypass -File "scripts\start_edge_cdp.ps1"
) else (
    echo  INFO: start_edge_cdp.ps1 no encontrado.
    echo  INFO: Si Edge ya esta activo con CDP, continua normalmente.
)

echo.
echo  =============================================
echo  [3/3] Abriendo AI Image Evaluator GUI...
echo  =============================================
timeout /t 2 /nobreak >nul
start "" "%PYTHON_CMD%" "launcher\launcher.py"

echo.
echo  Listo! La interfaz se abrira en un momento.
timeout /t 3 /nobreak >nul
echo.
echo  Si deseas detener el agente manualmente, usa la GUI o cierra la ventana.
echo  Presiona una tecla para cerrar este terminal (la ejecución del agente continúa en la GUI si ya fue iniciada).
pause >nul

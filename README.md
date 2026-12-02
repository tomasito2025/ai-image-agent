# AI-Image-Agent

Resumen mínimo para ejecutar y probar el proyecto localmente (Windows).

Requisitos
- Windows 10/11
- Python 3.10+ in `.venv` (project uses `.venv` folder)
- Microsoft Edge installed

Configuración
1. Copiar `.env.example` a `.env` y ajustar variables: `VISION_PROVIDER`, `VISION_API_KEY`, `VISION_BASE_URL` (ej: `https://api.bluesminds.com/v1`), `VISION_MODEL` etc.
2. No poner claves en Git. `.env` y `.env.*` están en `.gitignore`.

Iniciar con doble clic
- Doble clic `start.bat` en la raíz del proyecto. Esto abre el launcher GUI.

Launcher (GUI)
- `launcher\launcher.py` (Tkinter) muestra estado y botones: `INICIAR`, `DETENER`, `ABRIR LOGS`.
- `INICIAR`: arranca Edge con CDP (usa `scripts\start_edge_cdp.ps1`) y lanza el agente (`.venv\Scripts\python.exe -m app.main`).
- `DETENER`: detiene el proceso del agente y solicita detener Edge (intenta cerrar las instancias con el profile `.browser-profile`).
- `ABRIR LOGS`: abre la carpeta `logs`.

Ejecutar tests
- Usar el Python de la venv:

```
.venv\Scripts\python.exe -m pytest -q
```

Logs
- Archivo principal: `logs/agent.log`.
- El launcher muestra un tail (lectura en vivo) del log para ver eventos.

Problemas comunes de CDP
- Si Edge no inicia con CDP, verificar que no haya otra instancia usando el mismo puerto 9222.
- `scripts\start_edge_cdp.ps1` crea/usa `.browser-profile` por defecto.

Detener manual
- Desde el GUI `DETENER` o matar el proceso Python que ejecuta `app.main`.

## 🚀 Instalación y Ejecución (Usuario Final)

### 1. Variables de Entorno (.env)
Antes de ejecutar, asegúrate de haber configurado tu archivo `.env` (puedes copiar el contenido de `.env.example`).
Revisa especialmente las variables de tu proveedor de visión y la variable `AUTO_SUBMIT` según el comportamiento que desees.

### 2. Ejecución (Opción 1: Archivo BAT)
Simplemente haz **doble clic** en el archivo `start_agent.bat` en la raíz del proyecto.
Esto abrirá una terminal que:
- Activa el entorno virtual.
- Inicia Microsoft Edge con el puerto de depuración (CDP).
- Abre la interfaz gráfica (GUI) del agente.

### 3. Ejecución (Opción 2: Script PowerShell - Recomendado)
Si tienes problemas con el archivo `.bat`, puedes usar el script de PowerShell:
1. Haz **clic derecho** sobre `start_agent.ps1` y selecciona **"Ejecutar con PowerShell"**.
2. Si Windows bloquea la ejecución por políticas de seguridad, abre una terminal de PowerShell como administrador y ejecuta:
   ```powershell
   Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned
   ```
   Luego intenta ejecutar el script nuevamente.

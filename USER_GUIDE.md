# Inicio rapido

## Primera vez

1. Abre PowerShell en C:\AI-Image-Agent.
2. Ejecuta: Copy-Item .env.example .env
3. Verifica Codex: codex login status

## Cada sesion

1. Ejecuta: powershell -ExecutionPolicy Bypass -File .\scripts\start_edge_cdp.ps1
2. En Edge inicia sesion en Mindrift, abre el proyecto y manten Edge abierto.
3. En otra terminal, desde C:\AI-Image-Agent, ejecuta: python -m app.main
4. Para trabajar con Codex en este proyecto ejecuta: codex

Codex y Edge tienen autenticaciones separadas. No copies tokens de Codex al archivo .env.
En modo CDP el agente conecta inmediatamente y no pide ENTER.
El agente mantiene una sola conexion CDP y espera cambios de DOM mediante eventos de Playwright; no usa pausas fijas entre tareas.
Los diagnosticos y las capturas completas estan desactivados en produccion. Para una ejecucion manual y deliberada usa `DIAGNOSTICS_ENABLED=true`; las capturas requieren ademas `DIAGNOSTIC_CAPTURES_ENABLED=true`.
El objetivo operativo es de 15 s. La inferencia depende de un proveedor visual real.

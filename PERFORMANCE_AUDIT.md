# Performance audit

Baseline real observado en Edge/Mindrift (2026-08-10): 16.5 s total; `wait_for_external_task` consumió 12.037 s y terminó en error porque la tarea visual no expone las imágenes como `document.images`.

| Archivo | Función | Operación | Tiempo potencial/medido | Impacto | Recomendación |
|---|---|---|---:|---|---|
| `app/diagnostics/external_task.py` | `wait_for_external_task` | polling + extracción incompatible | 12.037 s medidos | crítico | condición DOM única y snapshot compatible con canvas/background |
| `app/browser/manager.py` | `start/close` | Playwright/CDP por comando | ~1-3 s por ejecución observada | alto | sesión persistente, conectar una vez |
| `app/diagnostics/page_mapper.py` | `main` | screenshots full-page y mapa HTML | 2.0-5.6 s medidos | alto | retirar del camino crítico |
| `app/diagnostics/external_task.py` | `find_external_control` | múltiples round-trips por candidato | proporcional a controles/frames | alto | una evaluación por frame |
| `app/diagnostics/external_task.py` | `launch_external_from_ui` | fallback con sleep fijo de 2 s | 2 s | alto | evento `page` + condición DOM |
| `app/main.py` | `main` | polling periódico, sin procesamiento real | continuo | crítico funcional | MutationObserver y pipeline real |
| `app/automation/pipeline.py` | `process` | lee body y luego vuelve a leer DOM | 2 round-trips | medio | `TaskContext` de snapshot único |
| `app/task/extractor.py` | métodos públicos | snapshot repetido por método | 1 round-trip por llamada | medio | aceptar/reutilizar snapshot/contexto |
| `app/vision/mock_provider.py` | `analyze_task` | mock | 0 s artificial | crítico funcional | proveedor real requerido |
| `app/diagnostics/phase_capture.py` | `main` | sleeps 8+3 s y networkidle | >=11 s | crítico diagnóstico | eventos y elemento requerido |

Presupuestos: detection 0.1 s, capture 0.5 s, readiness 1.0 s local, extraction 0.3 s, vision 1.5 s, execution 0.5 s. La latencia externa se reporta separadamente.

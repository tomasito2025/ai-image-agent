# Clasificación de Errores, Bugs y Fallos — AI-Image-Agent

Registro consolidado de los errores detectados en el pipeline de visión
(parse → scoring → decisión) y en la extracción de tareas. Cada entrada
tiene estado (`FIXED` / `OPEN`) y categoría para poder medir dónde falla
el sistema por separado.

## Categorías de fallo

| Código | Categoría | Descripción |
|--------|-----------|-------------|
| PARSE  | Parseo de respuesta | El VLM devolvió texto no-JSON o JSON roto |
| SCORE  | Cálculo de score | Pesos/derivación de scores incorrectos o faltantes |
| TIE    | Empate / ambigüedad | Confianza 0.50 injustificada o empates mal resueltos |
| CONF   | Calibración de confianza | Confianza alta sin evidencia (o drift vs recomputo) |
| PROMPT | Extracción de prompt | Ruido UI, prompt vacío o mal normalizado |
| REF    | Imágenes de referencia | No se pasaron todas las referencias o se ignoró el estilo |
| IMG    | Extracción de imágenes | 0 imágenes (carga asíncrona / DOM no listo) |
| STYLE  | Estilo del artista | El juez ignora el estilo indicado en el prompt |
| META   | Copia de plantilla | El modelo copia valores de ejemplo del prompt |

---

## Bugs detectados (histórico)

### 1. `cannot import name 'SCORE_WEIGHTS'` — `ImportError` — FIXED
- **Categoría:** SCORE
- **Síntoma:** `cascade_provider.py` importaba `SCORE_WEIGHTS` de
  `evaluator_engine`, pero no estaba definido allí.
- **Causa raíz:** se movió la lógica de scoring sin mover la constante.
- **Corrección:** se definió `SCORE_WEIGHTS` en `evaluator_engine.py`.

### 2. Empate 50/50 con imágenes distintas — FIXED
- **Categoría:** SCORE / TIE
- **Síntoma:** cuando el modelo devolvía `evaluacion_1/evaluacion_2`
  (coherencia/calidad) sin el bloque `scores`, todo caía a 50 → empate.
- **Causa raíz:** `_image_score_dict` solo leía `imagen_N.scores`.
- **Corrección:** `_image_score_dict` deriva los scores desde
  `evaluacion_N.coherencia_pct/calidad_pct` y penaliza artifacts.

### 3. Modelo copia valores de ejemplo del template — FIXED
- **Categoría:** META
- **Síntoma:** el VLM devolvía literalmente `coherencia 95/85`,
  `calidad 90/88`, `puntuacion 9.2`, `confidence 0.92` y el texto
  placeholder "Explicación directa en español…".
- **Causa raíz:** `SYSTEM_EVALUATOR_PROMPT` tenía valores de ejemplo concretos.
- **Corrección:** placeholders `null`/`""` + reglas "REGLAS ANTI-COPIA".

### 4. Solo se pasaba la primera imagen de referencia — FIXED
- **Categoría:** REF
- **Síntoma:** se enviaba `references[0]` en vez de todas las referencias.
- **Corrección:** `b64_ref = references` (lista completa) en `pipeline.py`,
  y `build_payload`/providers soportan listas con labels
  `Reference Style Image {i}`.

### 5. Ruido de UI contaminaba el prompt — FIXED
- **Categoría:** PROMPT
- **Síntoma:** el prompt incluía "Contextual hint reference image",
  "Generated image", "Vote result", etc.
- **Corrección:** `_UI_NOISE_RE` en `lab.py::_normalize_prompt`.

### 6. Respuesta truncada / no-JSON — FIXED
- **Categoría:** PARSE
- **Síntoma:** `Vision provider returned non-JSON: '{…"LIGHTING\n'`.
- **Causa raíz:** el modelo copiaba el prompt multilínea con saltos de
  línea **reales** dentro de strings JSON (`Invalid control character`)
  y además la respuesta se truncaba.
- **Corrección:** `_sanitize_control_chars` (escapa `\n`/`\r`/`\t` dentro
  de strings) + reparación de JSON truncado en `_parse_json`.

### 7. `reasoning_content` corrompía el JSON — FIXED
- **Categoría:** PARSE
- **Síntoma:** el modelo devolvía el prompt copiado en `reasoning_content`
  y el JSON real en `content`; al concatenarlos el JSON se rompía.
- **Corrección:** `_extract_text` prefiere `content` si es JSON válido.

### 8. "insufficient evidence" (0 imágenes) — FIXED
- **Categoría:** IMG
- **Síntoma:** `IMAGE_EXTRACTION_UNCERTAIN` por `Prepared 0/0 images`;
  las imágenes cargaban de forma asíncrona y el snapshot corría antes.
- **Corrección:** reintento de extracción (hasta 3 veces, espera 1.5s) en
  `pipeline.py::process` antes de declarar fallo.

### 9. Drift de confianza en decisión registrada — OPEN (observación)
- **Categoría:** CONF
- **Síntoma:** en `logs/decisions.jsonl` hay registros donde la confianza
  registrada (0.8–0.92) no coincide con el recomputo actual (0.50), y
  viceversa. Son decisiones grabadas con lógica previa.
- **Acción:** no bloqueante; el tester de replay los marca para auditar.
  Indica que la calibración de confianza debe verificarse contra un
  benchmark humano (MLLM-Judge).

### 10. Estilo del artista no domina la decisión — OPEN (mitigado)
- **Categoría:** STYLE
- **Síntoma:** la recomendación elegía la imagen por color/objeto y
  descartaba el estilo del artista ("Stylized oil painting", "by X").
- **Mitigación:** se añadió la regla de estilo en `SYSTEM_EVALUATOR_PROMPT`.
- **Pendiente:** falta medir con benchmark si la regla es suficiente;
  requiere grounding por requisito (ver `vlm_judge/schemas/`).

### 11. Collage truncado / eco del prompt en modelos de contexto chico — FIXED (Alpha 2.40)
- **Categoría:** PARSE / META
- **Síntoma:** el modelo nano (`nvidia/llama-3.1-nemotron-nano-vl-8b-v1`)
  en modo collage devolvía el reporte completo `SYSTEM_EVALUATOR_PROMPT`
  truncado a mitad de string, o directamente ecoaba el `prompt_original`,
  produciendo `non-JSON` → `VISION_FAILED`.
- **Causa raíz:** el schema de salida completo exige un JSON muy grande
  (descripciones, objects/attributes/artifacts por imagen, evaluaciones y
  recomendación) que el modelo pequeño trunca con `max_tokens` bajo.
- **Corrección:** nuevo `SYSTEM_COMPACT_PROMPT` + `build_compact_collaged_payload`
  que piden únicamente `{answer, confidence, safety, reasoning}`. El modo
  collage (`_analyze_collaged_calls`) ahora usa este schema mínimo.

### 12. Salida no-JSON irrecuperable se perdía — FIXED (Alpha 2.40)
- **Categoría:** PARSE
- **Síntoma:** si el collage devolvía texto no-JSON con una respuesta
  explícita embebida, el sistema fallaba en vez de recuperarla.
- **Corrección:** `_extract_answer_from_text` (regex) recupera la respuesta
  explícita (`answer`/`imagen_ganadora`/`winner`) con confianza 0.6. Nunca
  fabrica una respuesta si no hay token explícito (sigue lanzando `non-JSON`).

### 13. Verificación humana (CAPTCHA) solo en el tester — FIXED (Alpha 2.40)
- **Categoría:** PROMPT / flujo
- **Síntoma:** el agente principal (`app/main.py`) no esperaba gates de
  verificación humana antes de hacer submit.
- **Corrección:** `LabRuntime.wait_for_human_clear` (movido del tester) y
  llamado en `handle_result` antes de `runtime.execute`. Bail rápido (~4 polls)
  si no hay gate.

### 14. Modelo de contexto chico no se detectaba proactivamente — FIXED (Alpha 2.40)
- **Categoría:** META / eficiencia
- **Síntoma:** el modelo nano (`nvidia/llama-3.1-nemotron-nano-vl-8b-v1`) no
  estaba en la lista de modelos de 1 imagen, así que se intentaba una llamada
  de dos imágenes que fallaba con HTTP 400 (`input tokens > 16383`) antes de
  pasar al collage. Eso desperdiciaba una llamada por tarea.
- **Corrección:** `_is_collage_model()` detecta modelos de contexto chico /
  1-imagen (`nemotron-nano`, `llama-3.2-*-vision`) y enruta directo al collage
  compacto tanto en el modelo fast como en el plus. El path de Plus además
  maneja `_is_small_context_error` como fallback.

## Alpha 2.40 — Evidence-based judge (vlm_judge)

Flujo `requirements → evidence → comparison → decision` implementado en
`app/vision/evidence_judge.py` siguiendo los schemas de `vlm_judge/schemas/`:

1. `compile_requirements` (determinista): prompt → lista de `req_N`
   verificables (sujeto principal crítico, colores, specs, estilo, restricciones).
2. Evidencia por imagen (VLM, 1 llamada por imagen): `build_evidence_payload`
   verifica cada requisito con `status` true/false/uncertain + `confidence`.
3. `compare_evidence` (determinista): matriz A/B + violaciones críticas.
4. `decide` (determinista): elige por violaciones críticas → score ponderado;
   `ambiguous` cuando el margen es chico (confianza nunca supera 0.55).

Integración: `CascadeVisionProvider._analyze_evidence_based()` (2 llamadas
de una imagen) se usa para modelos de contexto chico cuando
`VISION_EVIDENCE_MODE=true` (default `false` en producción; el tester live lo
activa por defecto). Si falla, cae automáticamente al collage compacto.

---

## Cómo reproducir / medir

```
python scripts/automated_tester.py          # offline, sin red, ~1s
python scripts/tester_live_fast.py --max-tasks 5   # live fast-only contra Mindrift (CDP)
python -m pytest tests -q                    # suite completa
python -m pytest tests/test_vlm_judge_schemas.py -q
```

El tester genera `artifacts/tester_report.json` con la clasificación por
categoría (`synthetic`, `parse`, `replay`, `schema`, `live`).

### Tester live fast-only (`scripts/tester_live_fast.py`)
- Conecta a la pestaña Edge vía CDP (requiere `BROWSER_CDP_MODE=true`).
- Procesa cada tarea de Mindrift SOLO con el modelo `fast`:
  `QWEN_PLUS_MODEL=fast`, `CASCADE_CONFIDENCE_THRESHOLD=1.1` (nunca escala
  a Plus), `VISION_MAX_TOKENS=768` → ~5-15s/tarea.
- Guarda cada decisión en `artifacts/live_corpus.jsonl`, que el tester
  offline re-ejecuta para detectar drift de answer/confianza.

Requiere en `.env`: `BROWSER_CDP_MODE=true`, `QWEN_API_KEY`, `QWEN_BASE_URL`,
`QWEN_FAST_MODEL`.

## Próximos pasos sugeridos
1. Poblar un benchmark humano (MLLM-Judge / VLMEvalKit) para medir
   `pairwise_accuracy`, `spatial_error_rate`, `counting_error_rate`,
   `attribute_error_rate` y `calibration_error`.
2. Implementar el flujo `requirements → evidence → comparison → decision`
   (schemas ya definidos en `vlm_judge/schemas/`).
3. Medir cada etapa por separado en vez del accuracy final.

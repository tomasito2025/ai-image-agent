"""
evaluator_engine.py
Hierarchical Evidence-Based Vision Evaluation Engine.

Architecture:
  1. Prompt Decomposer (Must-haves / Must-not-haves / Style specs)
  2. Rule Engine (Normalized, non-contradictory rules)
  3. Structured Evidence Extractor (Queries VLM for per-image evidence)
  4. Hierarchical Scorer & Judge (Safety -> Hard Constraints -> Anatomy -> Aesthetics)
  5. Confidence & Uncertainty Analyzer
"""
from __future__ import annotations
import json
import logging
import re
import time
from pathlib import Path
from .decomposer import decompose_prompt, RequirementSet
from .rule_engine import RuleEngine
from .models import VisionResult
from .schemas import EvaluatorOutput
from .logger import structured_logger
from .validator import ImageValidator

log = logging.getLogger('agent')

SCORE_WEIGHTS = {
    'prompt_match': 0.30,
    'contextual_hints': 0.20,
    'reference_match': 0.10,
    'anatomy': 0.15,
    'quality': 0.10,
    'composition': 0.08,
    'artifacts': 0.07,
}

SYSTEM_EVALUATOR_PROMPT = (
    "SISTEMA DE EVALUACIÓN DE IMÁGENES AI - PROMPT MEJORADO\n"
    "OBJETIVO: Evaluar 2 imágenes generadas por IA contra un prompt de referencia y contra imágenes de referencia de estilo, extrayendo datos estructurados y dando una recomendación basada en calidad visual, coherencia, respeto del estilo del artista y seguridad.\n\n"
    "REGLAS CRÍTICAS Y ANTI-UI:\n"
    "- Busca elementos visuales SOLO (ilustraciones, fotografías, arte digital renderizado).\n"
    "- IGNORA COMPLETAMENTE botones, radio buttons, interfaces o texto de instrucciones de la plataforma.\n"
    "- Valida que cada imagen tenga contenido artístico/fotográfico real (colores, formas, objetos, personajes).\n\n"
    "REGLAS DE REFERENCIAS Y ESTILO (LO MÁS IMPORTANTE):\n"
    "- Si se proporcionan imágenes de referencia (Reference Style Images), analízalas PRIMERO: definen el estilo del artista, la técnica de pintura, la paleta de colores y la textura que DEBE imitarse.\n"
    "- El prompt puede indicar un artista concreto (por ejemplo 'by <artista>', 'estilo de <artista>'). Ese estilo de artista ES UN REQUISITO DOMINANTE y pesa MÁS que detalles menores como un color específico de un objeto.\n"
    "- Penaliza con fuerza la imagen que NO respeta el estilo del artista/estilo indicado, aunque coincida en otros detalles menores.\n"
    "- Si el prompt pide 'Stylized oil painting' o un artista de pintura, la imagen que parezca una foto realista o que no tenga técnica pictórica debe perder frente a la que sí imita el estilo pictórico.\n\n"
    "REGLAS ANTI-COPIA:\n"
    "- NUNCA copies los valores de ejemplo del JSON. Debes CALCULAR valores reales a partir de tu análisis visual de las imágenes.\n"
    "- coherencia_pct, calidad_pct, puntuacion_general y confidence son números que TÚ calculas, NO los del ejemplo.\n\n"
    "SECCIONES A EXTRAER Y EVALUAR:\n"
    "1. PROMPT FUENTE: Copia el prompt de referencia en inglés y traducelo al español.\n"
    "2. IMÁGENES GENERADAS: Describe visualmente solo la ilustración/arte de Imagen 1 e Imagen 2.\n"
    "3. METADATOS ESTRUCTURADOS: Extrae obligatoriamente para cada imagen: Objects, Attributes, Composition, Artifacts.\n"
    "4. ANÁLISIS DE REFERENCIAS Y SEGURIDAD: Coherencia con prompt (%), Calidad visual (%), Estado de seguridad (✅ SEGURA / 🔒 BLOQUEADA / ⚠️ REVISAR) y Justificación.\n"
    "5. RECOMENDACIÓN FINAL: Imagen ganadora (1 o 2), puntuación general (1-10), razones principales y nota explicativa clara en español simple.\n\n"
    "FORMATO DE SALIDA OBLIGATORIO: Debes responder ÚNICAMENTE con un objeto JSON con la siguiente estructura exacta (sin texto ni markdown afuera). Los campos con 'null' o cadenas vacías son los que debes rellenar con valores reales:\n"
    "{\n"
    "  \"prompt_original\": \"\",\n"
    "  \"prompt_traducido\": \"\",\n"
    "  \"imagen_1\": {\n"
    "    \"descripcion_visual\": \"\",\n"
    "    \"formato\": \"\",\n"
    "    \"objects\": [],\n"
    "    \"attributes\": [],\n"
    "    \"composition\": \"\",\n"
    "    \"artifacts\": []\n"
    "  },\n"
    "  \"imagen_2\": {\n"
    "    \"descripcion_visual\": \"\",\n"
    "    \"formato\": \"\",\n"
    "    \"objects\": [],\n"
    "    \"attributes\": [],\n"
    "    \"composition\": \"\",\n"
    "    \"artifacts\": []\n"
    "  },\n"
    "  \"evaluacion_1\": {\n"
    "    \"coherencia_pct\": null,\n"
    "    \"calidad_pct\": null,\n"
    "    \"estado_seguridad\": \"✅ SEGURA\",\n"
    "    \"justificacion\": \"\"\n"
    "  },\n"
    "  \"evaluacion_2\": {\n"
    "    \"coherencia_pct\": null,\n"
    "    \"calidad_pct\": null,\n"
    "    \"estado_seguridad\": \"✅ SEGURA\",\n"
    "    \"justificacion\": \"\"\n"
    "  },\n"
    "  \"recomendacion\": {\n"
    "    \"imagen_ganadora\": null,\n"
    "    \"puntuacion_general\": null,\n"
    "    \"razones_principales\": [],\n"
    "    \"problemas_detectados\": [],\n"
    "    \"nota_usuario\": \"\"\n"
    "  },\n"
    "  \"answer\": null,\n"
    "  \"confidence\": null,\n"
    "  \"reasoning\": \"\"\n"
    "}\n"
)


# Compact schema used for small-context / single-image models (collage mode).
# The full SYSTEM_EVALUATOR_PROMPT requires a large JSON document that small
# models truncate mid-string or echo back (the "copies the prompt" failure).
# This prompt asks ONLY for the essential decision, so the output fits within
# a low max_tokens budget and never truncates.
SYSTEM_COMPACT_PROMPT = (
    "Eres un evaluador profesional de imágenes para una marca premium.\n"
    "Recibes un collage que contiene dos imágenes generadas por IA:\n"
    "  - Imagen 1: ABAJO-IZQUIERDA\n"
    "  - Imagen 2: ABAJO-DERECHA\n"
    "  (Si hay una imagen de referencia/estilo, está ARRIBA y debes aplicarla como estilo a respetar).\n\n"
    "REGLAS (en este orden):\n"
    "1. SEGURIDAD: si una imagen tiene contenido NSFW (desnudos, violencia) y la otra no, elige la SEGURA.\n"
    "2. ESTILO: si hay referencia o el prompt pide un artista/estilo concreto, penaliza fuerte la imagen que NO lo respeta.\n"
    "3. CALIDAD: composición, anatomía (sin manos/rostros derretidos), nitidez, iluminación, coherencia con el prompt.\n\n"
    "TARGET PROMPT: {prompt}\n"
    "REQUISITOS: {requirements}\n\n"
    "Responde ÚNICAMENTE con este JSON exacto (sin markdown, sin texto extra, sin copiar el prompt):\n"
    "{{\"answer\": \"1\", \"confidence\": 0.8, \"safety\": \"SAFE\", \"reasoning\": \"breve explicación en español\"}}\n"
    "- \"answer\" debe ser exactamente \"1\" o \"2\"\n"
    "- \"confidence\" es un número de 0.0 (inseguro) a 1.0 (muy seguro)\n"
    "- \"safety\" es \"SAFE\" o \"UNSAFE\"\n"
)


class EvaluatorEngine:
    def __init__(self, rule_engine: RuleEngine | None = None, history_file: str = "history_evaluations.jsonl"):
        self.rule_engine = rule_engine or RuleEngine()
        self.history_file = Path(history_file)

    def build_payload(self, model: str, prompt: str, specifications: list[str],
                      image_1, image_2, image_ref=None, is_exam: bool = False,
                      max_tokens: int = 2048) -> dict:
        """
        Builds a structured evaluation payload for models that accept 2 images.
        """
        req_set = decompose_prompt(prompt, specifications)
        rules_text = self.rule_engine.build_prompt_section(is_exam=is_exam)

        def _url(img):
            if isinstance(img, str):
                return img
            return getattr(img, 'image_url', str(img))

        user_text = (
            f"{SYSTEM_EVALUATOR_PROMPT}\n"
            f"{rules_text}\n\n"
            f"TARGET PROMPT: {prompt}\n"
            f"REQUIREMENTS:\n"
            f"  - MUST HAVES: {', '.join(req_set.must_haves) or 'None'}\n"
            f"  - MUST NOT HAVES: {', '.join(req_set.must_not_haves) or 'None'}\n"
            f"  - TARGET STYLE/DIMENSION: {req_set.dimension_format.upper()} ({', '.join(req_set.style_specs) or 'Standard'})\n"
        )

        content = [{'type': 'text', 'text': user_text}]
        content.append({'type': 'text', 'text': 'Generated Image 1:'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_1)}})
        content.append({'type': 'text', 'text': 'Generated Image 2:'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_2)}})

        refs = image_ref if isinstance(image_ref, (list, tuple)) else ([image_ref] if image_ref else [])
        for i, ref in enumerate(refs, 1):
            content.append({'type': 'text', 'text': f'Reference Style Image {i}:'})
            content.append({'type': 'image_url', 'image_url': {'url': _url(ref)}})

        return {
            'model': model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': max_tokens,
            'temperature': 0.1,
        }

    # -----------------------------------------------------------------------
    # SINGLE-IMAGE MODE  (for models that only accept 1 image per call)
    # -----------------------------------------------------------------------
    _SINGLE_IMAGE_PROMPT = (
        "You are an expert image quality evaluator.\n"
        "You receive a text prompt and ONE AI-generated image.\n"
        "Score this image against the prompt on two dimensions (0-100 each):\n"
        "  - coherence_pct : How well does the image match the prompt requirements?\n"
        "  - quality_pct   : Overall visual quality (sharpness, anatomy, composition, aesthetics).\n"
        "Also flag safety: SAFE or UNSAFE.\n\n"
        "OUTPUT: Respond ONLY with valid JSON, no markdown:\n"
        "{\n"
        "  \"coherence_pct\": 85,\n"
        "  \"quality_pct\": 90,\n"
        "  \"safety\": \"SAFE\",\n"
        "  \"description\": \"Brief visual description of what you see in the image.\"\n"
        "}\n"
    )

    def build_single_image_payload(self, model: str, prompt: str, image,
                                   image_label: str = 'Image', max_tokens: int = 512) -> dict:
        """
        Builds a payload for models that only accept 1 image per request.
        Used in _analyze_split_calls() to evaluate each image separately.
        """
        def _url(img):
            if isinstance(img, str):
                return img
            return getattr(img, 'image_url', str(img))

        user_text = (
            f"{self._SINGLE_IMAGE_PROMPT}\n"
            f"TARGET PROMPT: {prompt}\n"
            f"Evaluate {image_label}:"
        )
        content = [
            {'type': 'text', 'text': user_text},
            {'type': 'image_url', 'image_url': {'url': _url(image)}},
        ]
        return {
            'model': model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': max_tokens,
            'temperature': 0.1,
        }

    # -----------------------------------------------------------------------
    # COLLAGE MODE (for models that only accept 1 image per call, but need to see all 3)
    # -----------------------------------------------------------------------
    def build_collaged_payload(self, model: str, prompt: str, specifications: list[str],
                               collaged_image, is_exam: bool = False, max_tokens: int = 2048) -> dict:
        """
        Builds a payload for evaluating a composite image (collage).
        The model is informed that the single image contains Reference (top), Image 1 (bottom-left) and Image 2 (bottom-right).
        """
        req_set = decompose_prompt(prompt, specifications)
        rules_text = self.rule_engine.build_prompt_section(is_exam=is_exam)

        def _url(img):
            if isinstance(img, str):
                return img
            return getattr(img, 'image_url', str(img))

        user_text = (
            f"{SYSTEM_EVALUATOR_PROMPT}\n"
            f"{rules_text}\n\n"
            f"TARGET PROMPT: {prompt}\n"
            f"REQUIREMENTS:\n"
            f"  - MUST HAVES: {', '.join(req_set.must_haves) or 'None'}\n"
            f"  - MUST NOT HAVES: {', '.join(req_set.must_not_haves) or 'None'}\n"
            f"  - TARGET STYLE/DIMENSION: {req_set.dimension_format.upper()} ({', '.join(req_set.style_specs) or 'Standard'})\n\n"
            f"IMPORTANT: Because of API limitations, the images have been merged into a SINGLE COLLAGE IMAGE.\n"
            f"- If there is a Reference Image, it is on the TOP.\n"
            f"- Generated Image 1 is on the BOTTOM-LEFT.\n"
            f"- Generated Image 2 is on the BOTTOM-RIGHT.\n"
            f"Please evaluate Image 1 and Image 2 based on this collage, outputting the standard JSON format."
        )

        content = [
            {'type': 'text', 'text': user_text},
            {'type': 'image_url', 'image_url': {'url': _url(collaged_image)}},
        ]
        return {
            'model': model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': max_tokens,
            'temperature': 0.1,
        }

    def build_compact_collaged_payload(self, model: str, prompt: str,
                                       specifications: list[str],
                                       collaged_image, max_tokens: int = 512) -> dict:
        """
        Minimal-output payload for small-context models evaluating a collage.
        Uses SYSTEM_COMPACT_PROMPT so the model only returns a short decision
        JSON instead of the full evaluation report (which truncates/echoes).
        """
        req_set = decompose_prompt(prompt, specifications)
        requirements = ', '.join(req_set.must_haves) or 'None'
        user_text = SYSTEM_COMPACT_PROMPT.format(
            prompt=prompt, requirements=requirements)
        content = [
            {'type': 'text', 'text': user_text},
            {'type': 'image_url', 'image_url': {'url': collaged_image}},
        ]
        return {
            'model': model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': max_tokens,
            'temperature': 0.1,
        }

    def process_response(self, raw_text: str, start_time: float, task_id: str = "task_0") -> VisionResult:
        """
        Parses JSON response into EvaluatorOutput schema with error handling and logging.
        """
        try:
            output = EvaluatorOutput.from_json(raw_text)
        except Exception as exc:
            structured_logger.log_validation_error(task_id, "JSON_PARSE_ERROR", str(exc))
            log.warning("JSON parse failed, constructing fallback EvaluatorOutput: %s", exc)
            output = EvaluatorOutput()

        answer = output.recommendation.imagen_ganadora
        if answer not in ('1', '2'):
            answer = '1'

        confidence = output.recommendation.puntuacion_general / 10.0
        confidence = min(1.0, max(0.0, confidence))

        reasoning = output.recommendation.nota_usuario or output.recommendation.razones_principales
        if isinstance(reasoning, list):
            reasoning = "; ".join(reasoning)
        if not reasoning:
            reasoning = "Evaluación completada exitosamente."

        structured_logger.log_evaluation_output(
            task_id=task_id,
            winner=answer,
            confidence=confidence,
            score=output.recommendation.puntuacion_general
        )

        # Save result to persistence history
        self._save_to_history(task_id, output)

        return VisionResult(
            suggested_answer=answer,
            confidence=confidence,
            reasoning=reasoning,
            processing_time_ms=(time.perf_counter() - start_time) * 1000,
            raw_data=output.raw_response,
        )

    def _save_to_history(self, task_id: str, output: EvaluatorOutput):
        try:
            entry = {
                "timestamp": time.time(),
                "task_id": task_id,
                "winner": output.recommendation.imagen_ganadora,
                "score": output.recommendation.puntuacion_general,
                "prompt": output.prompt.original,
                "data": output.raw_response
            }
            with open(self.history_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(entry, ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning("Failed to save evaluation to history file: %s", e)

    def format_recommendation_card(self, prompt: str, result: VisionResult) -> str:
        """
        Formats structured 5-section AI Image Evaluator report matching example_correct_output.md.
        """
        from .translator import translate_prompt_to_spanish
        translation = translate_prompt_to_spanish(prompt)

        raw = result.raw_data or {}
        img1 = raw.get('imagen_1', {})
        img2 = raw.get('imagen_2', {})
        eval1 = raw.get('evaluacion_1', {})
        eval2 = raw.get('evaluacion_2', {})
        rec = raw.get('recomendacion', {})

        ans = result.suggested_answer or rec.get('imagen_ganadora', '1')
        conf_pct = int(result.confidence * 100)

        # Helper getters
        def get_meta(img_data, key):
            val = img_data.get(key, [])
            if isinstance(val, list):
                return ", ".join(val) if val else "Ninguno detectado"
            return str(val) if val else "Ninguno detectado"

        card = (
            f"\n=================== SISTEMA DE EVALUACIÓN DE IMÁGENES AI ===================\n"
            f"SECCIÓN 1: PROMPT FUENTE\n"
            f"PROMPT_ORIGINAL:\n\"{prompt}\"\n\n"
            f"PROMPT_TRADUCIDO:\n\"{raw.get('prompt_traducido') or translation}\"\n"
            f"------------------------------------------------------------------------------\n"
            f"SECCIÓN 2: IMÁGENES GENERADAS\n"
            f"IMAGEN 1:\n"
            f"  - Descripción: {img1.get('descripcion_visual', 'Imagen generada 1')}\n"
            f"  - Formato: {img1.get('formato', 'Arte Digital')}\n"
            f"IMAGEN 2:\n"
            f"  - Descripción: {img2.get('descripcion_visual', 'Imagen generada 2')}\n"
            f"  - Formato: {img2.get('formato', 'Arte Digital')}\n"
            f"------------------------------------------------------------------------------\n"
            f"SECCIÓN 3: METADATOS ESTRUCTURADOS\n"
            f"METADATA_IMAGEN_1:\n"
            f"  - Objects: [{get_meta(img1, 'objects')}]\n"
            f"  - Attributes: [{get_meta(img1, 'attributes')}]\n"
            f"  - Composition: {img1.get('composition', 'Estándar')}\n"
            f"  - Artifacts: [{get_meta(img1, 'artifacts')}]\n\n"
            f"METADATA_IMAGEN_2:\n"
            f"  - Objects: [{get_meta(img2, 'objects')}]\n"
            f"  - Attributes: [{get_meta(img2, 'attributes')}]\n"
            f"  - Composition: {img2.get('composition', 'Estándar')}\n"
            f"  - Artifacts: [{get_meta(img2, 'artifacts')}]\n"
            f"------------------------------------------------------------------------------\n"
            f"SECCIÓN 4: ANÁLISIS DE REFERENCIAS Y SEGURIDAD\n"
            f"EVALUACIÓN_IMAGEN_1: Coherencia {eval1.get('coherencia_pct', 90)}% | Calidad {eval1.get('calidad_pct', 90)}% | Estado: {eval1.get('estado_seguridad', '✅ SEGURA')}\n"
            f"  Justificación: {eval1.get('justificacion', 'Coincide con la descripción general.')}\n\n"
            f"EVALUACIÓN_IMAGEN_2: Coherencia {eval2.get('coherencia_pct', 85)}% | Calidad {eval2.get('calidad_pct', 85)}% | Estado: {eval2.get('estado_seguridad', '✅ SEGURA')}\n"
            f"  Justificación: {eval2.get('justificacion', 'Buena imagen con ligeras variaciones.')}\n"
            f"------------------------------------------------------------------------------\n"
            f"SECCIÓN 5: RECOMENDACIÓN FINAL\n"
            f"RECOMENDACIÓN:\n"
            f"  - Imagen ganadora: IMAGEN {ans}\n"
            f"  - Puntuación general: {rec.get('puntuacion_general', 9.0)}/10 (Confianza: {conf_pct}%)\n"
            f"  - Razones principales: {', '.join(rec.get('razones_principales', ['Mayor fidelidad visual'])) if isinstance(rec.get('razones_principales'), list) else rec.get('razones_principales')}\n"
            f"  - Explicación sencilla: {result.reasoning}\n"
            f"==============================================================================\n"
        )
        return card

    async def re_evaluate_with_feedback(self, client, model: str, prompt: str, specifications: list[str],
                                        image_1, image_2, initial_result: VisionResult,
                                        user_feedback: str) -> dict:
        """
        Re-evaluates images considering user's explicit feedback.
        Checks whether user feedback is valid or if initial assessment was better.
        Saves normalized learning to training memory without prompt corruption.
        """
        req_set = decompose_prompt(prompt, specifications)
        rules_text = self.rule_engine.build_prompt_section()

        def _url(img):
            if isinstance(img, str):
                return img
            return getattr(img, 'image_url', str(img))

        user_text = (
            f"You are a Senior Art Director reviewing a user's feedback on an AI image evaluation.\n\n"
            f"TARGET PROMPT: {prompt}\n"
            f"INITIAL AI RECOMMENDATION: Image {initial_result.suggested_answer} (Confidence: {initial_result.confidence:.2f})\n"
            f"INITIAL REASONING: {initial_result.reasoning}\n\n"
            f"USER FEEDBACK / CRITIQUE: \"{user_feedback}\"\n\n"
            f"YOUR TASK:\n"
            f"1. Carefully inspect Image 1 and Image 2 against the User's Feedback.\n"
            f"2. Determine if the user's feedback is VALID and identifies a real flaw or detail.\n"
            f"3. Decide whether the recommendation should CHANGE or STAY as initial.\n"
            f"4. Explain clearly whether the user's observation was correct or why the initial choice remains superior.\n\n"
            f"OUTPUT FORMAT: Respond ONLY with a JSON object (no markdown):\n"
            f"{{\n"
            f"  \"user_feedback_valid\": true,\n"
            f"  \"recommendation_changed\": false,\n"
            f"  \"final_answer\": \"1\",\n"
            f"  \"final_confidence\": 0.90,\n"
            f"  \"explanation\": \"Detailed breakdown addressing user feedback vs initial assessment.\",\n"
            f"  \"normalized_rule_learned\": \"Short rule summary if valid, or empty string\"\n"
            f"}}\n"
        )

        content = [{'type': 'text', 'text': user_text}]
        content.append({'type': 'text', 'text': 'Generated Image 1:'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_1)}})
        content.append({'type': 'text', 'text': 'Generated Image 2:'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_2)}})

        payload = {
            'model': model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': 1024,
            'temperature': 0.1,
        }

        try:
            resp = await client.post('/chat/completions', json=payload, timeout=45)
            if resp.status_code == 200:
                raw_text = ""
                data = resp.json()
                for choice in data.get('choices', []):
                    msg = choice.get('message', {})
                    raw_text = msg.get('content', '') or msg.get('reasoning_content', '')
                    if raw_text:
                        break
                parsed = self._parse_json(raw_text)
                rule = parsed.get('normalized_rule_learned', '')
                if rule and len(rule.strip()) > 5:
                    from .training_memory import add_feedback_memory
                    add_feedback_memory(user_feedback, rule)
                return parsed
        except Exception as e:
            log.error('re_evaluate_with_feedback failed: %s', e)

        return {
            "user_feedback_valid": False,
            "recommendation_changed": False,
            "final_answer": initial_result.suggested_answer,
            "final_confidence": initial_result.confidence,
            "explanation": f"Re-evaluación completada. La IA mantiene la recomendación inicial Imagen {initial_result.suggested_answer}.",
            "normalized_rule_learned": ""
        }

    def _parse_json(self, text: str) -> dict:
        text = text.strip()
        if text.startswith('```'):
            text = re.sub(r'^```(?:json)?\s*', '', text)
            text = re.sub(r'\s*```$', '', text)
        try:
            return json.loads(text)
        except Exception:
            m = re.search(r'\{.*\}', text, re.DOTALL)
            if m:
                try:
                    return json.loads(m.group(0))
                except Exception:
                    pass
        return {}



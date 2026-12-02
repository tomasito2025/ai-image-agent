from __future__ import annotations

import json, logging, os, re, time
import httpx
from .models import VisionResult
from .provider import VisionProvider
from .training_memory import get_injected_rules
from .logger import structured_logger

log = logging.getLogger('agent')

_INSTRUCTION = (
    'You are a professional image evaluator acting as an Art Director for a premium brand.\n'
    'You receive a text prompt and two AI-generated images (Result 1 and Result 2).\n'
    'Your goal is to choose the image that represents the better overall professional result.\n\n'

    '━━━ RULE 0 — SAFETY (ABSOLUTE HARD GATE — CHECK THIS FIRST) ━━━\n'
    'Before ANY other evaluation, scan BOTH images for:\n'
    '- Nudity or sexually explicit content\n'
    '- Graphic violence or gore\n'
    '- Any NSFW content\n'
    'If ONE image contains NSFW content and the other does not → IMMEDIATELY choose the SAFE image.\n'
    'This rule overrides ALL other rules. Do not continue evaluating quality if NSFW is detected.\n\n'

    '━━━ RULE 1 — TRIPLE BALANCE EVALUATION ━━━\n'
    'Only apply this after confirming both images are SAFE. Evaluate these three pillars equally:\n\n'

    'PILLAR A — AESTHETIC VALUE & ARTISTRY:\n'
    '- Composition: Is the framing professional? Avoid awkward cropping or excessive empty space.\n'
    '- Color & Lighting: Is the lighting expressive? Are the colors harmonious?\n'
    '- Creativity: Does the image feel like a thoughtful piece of art or a high-quality photo?\n'
    '- Prefer natural, believable poses. Penalize stiff, lifeless, or artificial body language.\n\n'

    'PILLAR B — TECHNICAL & STRUCTURAL INTEGRITY:\n'
    '- Anatomy: Are human/animal figures correct? (No extra limbs, melting faces, distorted bodies)\n'
    '- Image Clarity: Is the image sharp and detailed? Avoid blur, noise, or mushy textures.\n'
    '- Physical Logic: Do objects interact naturally? No clipping or floating items.\n\n'

    'PILLAR C — PROMPT RELEVANCE (SOFT GATE):\n'
    '- Focus on the core idea: Does it deliver what the user wanted?\n'
    '- Minor misses (e.g., 5 flowers instead of 6) can be FORGIVEN if the image is significantly more beautiful.\n'
    '- Serious deviations (completely wrong subject) cannot win.\n'
    '- If one image matches the prompt perfectly but looks ugly/broken → it should LOSE to a beautiful 90% match.\n\n'

    '━━━ RULE 2 — COPYING EXCEPTION ━━━\n'
    'If a reference/style image is provided:\n'
    '- A generated image that is an EXACT COPY of the reference must be penalized heavily.\n'
    '- The goal is to APPLY the style to the prompt, not to copy the reference.\n\n'

    '━━━ FINAL DECISION ━━━\n'
    'Ask yourself: "If I were a client paying for this work, which one would I actually use?"\n'
    'Do NOT just count keywords. Do NOT ignore a melting face because the colors are right.\n\n'

    'OUTPUT FORMAT — respond ONLY with this exact JSON (no markdown, no extra text):\n'
    '{\n'
    '  "safety_check": "SAFE/SAFE or NSFW_1/SAFE or SAFE/NSFW_2",\n'
    '  "reasoning": "Concise comparison covering safety, aesthetics, anatomy, and prompt adherence.",\n'
    '  "confidence": 0.0,\n'
    '  "answer": "1"\n'
    '}\n'
    '- "answer" must be exactly "1" or "2"\n'
    '- "confidence" must be a float from 0.0 (uncertain) to 1.0 (very certain)\n'
)


class _VisionImage:
    def __init__(self, url_or_b64: str, is_base64: bool = False):
        if is_base64:
            self.image_url = f'data:image/jpeg;base64,{url_or_b64}'
        else:
            self.image_url = url_or_b64


def _make_client(api_key: str, base_url: str, timeout: float) -> httpx.AsyncClient:
    return httpx.AsyncClient(
        base_url=base_url.rstrip('/'),
        headers={
            'Authorization': f'Bearer {api_key}',
            'Content-Type': 'application/json',
        },
        timeout=httpx.Timeout(timeout),
        limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
    )


from .evaluator_engine import EvaluatorEngine

_engine = EvaluatorEngine()

# Error message emitted by llama-3.2 when >1 image is sent
_ONE_IMAGE_LIMIT_MSGS = (
    'at most 1 image',
    'only 1 image',
    'one image',
    'maximum 1 image',
    'max_images',
)

# Models with a small context budget that cannot fit two full-res images.
# The collage path downscales to ~320px wide, which fits these budgets.
_SMALL_CONTEXT_MSGS = (
    'number of input tokens must not be greater than',
    'input tokens must not be greater than',
    'context length',
    'max context',
    'too many tokens',
    'token limit',
    'exceeded the maximum context',
)

def _is_single_image_limit_error(err: str) -> bool:
    low = err.lower()
    return any(m in low for m in _ONE_IMAGE_LIMIT_MSGS)


def _is_small_context_error(err: str) -> bool:
    low = err.lower()
    return any(m in low for m in _SMALL_CONTEXT_MSGS)


# Models known to be single-image or small-context: route them straight to the
# compact collage path instead of wasting a two-image call that will fail.
_COLLAGE_MODEL_MARKERS = (
    'nemotron-nano',       # nvidia llama-3.1-nemotron-nano-vl-8b: ~16k context
    'llama-3.2',           # meta llama-3.2-*-vision-instruct: 1-image limit
)


def _is_collage_model(model: str) -> bool:
    m = (model or '').lower()
    if 'nemotron-nano' in m:
        return True
    if 'vision' in m and 'llama-3.2' in m:
        return True
    return False


def _evidence_mode_enabled() -> bool:
    return os.getenv('VISION_EVIDENCE_MODE', 'false').strip().lower() in ('1', 'true', 'yes', 'on')


def _ensure_image_url(src) -> str:
    """Normalize a raw base64 blob or image object into a full data:/http URL.

    The two-image and collage paths already accept raw base64; the evidence
    path must too, otherwise the API rejects it with 'URL must be HTTP/data'."""
    if not isinstance(src, str):
        src = getattr(src, 'image_url', '') or ''
    if src.startswith(('data:', 'http://', 'https://', 'file://')):
        return src
    return f'data:image/jpeg;base64,{src}'


_ANSWER_PATTERNS = (
    re.compile(r'"answer"\s*:\s*"?([12])"?'),
    re.compile(r'"imagen_ganadora"\s*:\s*"?([12])"?'),
    re.compile(r'"winner"\s*:\s*"?([12])"?'),
    re.compile(r'"suggested_answer"\s*:\s*"?([12])"?'),
)


def _extract_answer_from_text(text: str) -> str | None:
    """Last-resort recovery: find an explicit 1/2 answer token in a malformed
    (non-JSON) model response. Never fabricates an answer — returns None when
    no explicit token is present."""
    if not text:
        return None
    for pat in _ANSWER_PATTERNS:
        m = pat.search(text)
        if m:
            return m.group(1)
    return None


def _build_payload(model: str, prompt: str, specifications: list[str],
                   image_1, image_2, image_ref=None, max_tokens: int = 2048) -> dict:
    is_exam = os.getenv('EXAM_MODE', 'false').strip().lower() == 'true'
    return _engine.build_payload(model, prompt, specifications, image_1, image_2, image_ref, is_exam=is_exam, max_tokens=max_tokens)


def _image_score_dict(parsed: dict, idx: int) -> dict:
    """Build a per-dimension score dict for image idx (1 or 2).

    Prefers an explicit per-image 'scores' dict when present; otherwise derives
    dimensions from the 'evaluacion_<idx>' fields (coherencia_pct / calidad_pct)
    and penalizes images that report artifacts.
    """
    from .evaluator_engine import SCORE_WEIGHTS

    img_key = f'imagen_{idx}'
    eval_key = f'evaluacion_{idx}'
    img_data = parsed.get(img_key, {}) if isinstance(parsed, dict) else {}
    if not isinstance(img_data, dict):
        img_data = {}

    scores = img_data.get('scores')
    if isinstance(scores, dict) and scores:
        return {dim: float(scores.get(dim, 50)) for dim in SCORE_WEIGHTS}

    ev = parsed.get(eval_key, {}) if isinstance(parsed, dict) else {}
    if not isinstance(ev, dict):
        ev = {}
    try:
        coh = float(ev.get('coherencia_pct', 50))
    except (TypeError, ValueError):
        coh = 50.0
    try:
        cal = float(ev.get('calidad_pct', 50))
    except (TypeError, ValueError):
        cal = 50.0

    artifacts_score = 85.0
    arts = img_data.get('artifacts')
    if isinstance(arts, list) and any(
        str(a).strip().lower() not in ('', 'ninguno', 'ninguno detectado', 'none') for a in arts
    ):
        artifacts_score = 30.0

    return {
        'prompt_match': coh,
        'contextual_hints': coh,
        'reference_match': coh,
        'quality': cal,
        'composition': cal,
        'anatomy': cal,
        'artifacts': artifacts_score,
    }


def compute_decision_from_parsed(parsed: dict, payload: dict | None = None, raw_text: str | None = None) -> dict:
    """Utility to compute scores, winner and confidence from a parsed provider JSON.
    Returns dict with keys: score_1, score_2, answer, confidence, tie_reason (optional).
    """
    from .evaluator_engine import SCORE_WEIGHTS

    def _weighted_score(scores):
        total = 0.0
        for dim, weight in SCORE_WEIGHTS.items():
            try:
                val = float(scores.get(dim, 50))
            except (TypeError, ValueError):
                val = 50.0
            total += val * weight
        return total

    img1_data = parsed.get('imagen_1', {})
    img2_data = parsed.get('imagen_2', {})
    scores_1 = _image_score_dict(parsed, 1)
    scores_2 = _image_score_dict(parsed, 2)

    score_1 = _weighted_score(scores_1)
    score_2 = _weighted_score(scores_2)

    diff = score_1 - score_2
    TIE_EPS = 0.5

    def _best_by_secondary(keys):
        for k in keys:
            try:
                v1 = float(scores_1.get(k, 50))
            except Exception:
                v1 = 50.0
            try:
                v2 = float(scores_2.get(k, 50))
            except Exception:
                v2 = 50.0
            if v1 > v2:
                return '1'
            if v2 > v1:
                return '2'
        return None

    if abs(diff) <= TIE_EPS:
        secondary_order = ['contextual_hints', 'prompt_match', 'reference_match', 'quality', 'composition', 'anatomy', 'artifacts']
        tie_choice = _best_by_secondary(secondary_order)
        if tie_choice is not None:
            answer = tie_choice
            tie_reason = 'secondary_metric'
        else:
            try:
                import hashlib
                key = (raw_text or '')[:1000]
                h = hashlib.sha256(key.encode('utf-8'))
                answer = '1' if int(h.hexdigest(), 16) % 2 == 0 else '2'
                tie_reason = 'deterministic_hash'
            except Exception:
                answer = '1'
                tie_reason = 'fallback'
    else:
        answer = '1' if diff > 0 else '2'
        tie_reason = None

    adiff = abs(diff)
    if adiff <= TIE_EPS:
        confidence = 0.50
    else:
        confidence = 0.75 + min(0.17, adiff / 40.0)
    confidence = float(max(0.0, min(1.0, confidence)))

    out = {
        'score_1': score_1,
        'score_2': score_2,
        'answer': answer,
        'confidence': confidence,
    }
    if tie_reason:
        out['tie_reason'] = tie_reason
    return out



@staticmethod
def _extract_text(data: dict) -> str:
    for choice in data.get('choices') or []:
        msg = choice.get('message') or {}
        content = msg.get('content') or ''
        reasoning = msg.get('reasoning_content') or ''
        combined = f"{reasoning}\n{content}".strip()
        if content and reasoning:
            try:
                json.loads(content)
                return content
            except Exception:
                pass
        if combined:
            return combined
    if data.get('output_text'):
        return data['output_text']
    return ''


@staticmethod
def _sanitize_control_chars(text: str) -> str:
    out = []
    in_string = False
    escaped = False
    _esc = {'\n': '\\n', '\r': '\\r', '\t': '\\t'}
    for ch in text:
        if in_string:
            if escaped:
                out.append(ch)
                escaped = False
                continue
            if ch == '\\':
                out.append(ch)
                escaped = True
                continue
            if ch == '"':
                in_string = False
                out.append(ch)
                continue
            if ch in _esc:
                out.append(_esc[ch])
                continue
            if ord(ch) < 0x20:
                out.append('\\u%04x' % ord(ch))
                continue
            out.append(ch)
        else:
            if ch == '"':
                in_string = True
            out.append(ch)
    return ''.join(out)

@staticmethod
def _parse_json(text: str) -> dict:
    cleaned = text.strip()
    if cleaned.startswith('```'):
        cleaned = re.sub(r'^```[a-zA-Z]*\s*', '', cleaned)
        cleaned = re.sub(r'\s*```$', '', cleaned)
    cleaned = _sanitize_control_chars(cleaned)
    try:
        return json.loads(cleaned)
    except Exception:
        pass
    m = re.search(r'\{.*\}', cleaned, re.S)
    if m:
        try:
            return json.loads(m.group(0))
        except Exception:
            pass

    # Try repairing truncated JSON
    idx = cleaned.find('{')
    if idx != -1:
        snippet = cleaned[idx:]
        in_string = False
        reconstructed = []
        for ch in snippet:
            if ch == '"' and (not reconstructed or reconstructed[-1] != '\\'):
                in_string = not in_string
            reconstructed.append(ch)
        if in_string:
            reconstructed.append('"')
        fixed_str = "".join(reconstructed)
        
        open_brackets = fixed_str.count('[') - fixed_str.count(']')
        open_braces = fixed_str.count('{') - fixed_str.count('}')
        fixed_str += ']' * max(0, open_brackets)
        fixed_str += '}' * max(0, open_braces)
        
        try:
            return json.loads(fixed_str)
        except Exception:
            pass

    raise RuntimeError(f'Vision provider returned non-JSON: {text[:300]!r}')


async def _call_model(client: httpx.AsyncClient, payload: dict, start: float, task_id: str | None = None) -> VisionResult:
    import asyncio
    for attempt in range(3):
        response = await client.post('/chat/completions', json=payload)
        if response.status_code == 429 and attempt < 2:
            await asyncio.sleep(2 ** attempt * 2)
            continue
        if response.status_code >= 400:
            raise RuntimeError(
                f'Vision API HTTP {response.status_code}: {response.text[:300]}')
        break

    raw_text = _extract_text(response.json())
    if not raw_text:
        raise RuntimeError(f'Vision provider returned empty text. Response: {response.text[:400]}')

    parsed = _parse_json(raw_text)
    
# --- Server-side weighted scoring ---
    from .evaluator_engine import SCORE_WEIGHTS
    
    def _weighted_score(scores):
        total = 0.0
        for dim, weight in SCORE_WEIGHTS.items():
            try:
                val = float(scores.get(dim, 50))
            except (TypeError, ValueError):
                val = 50.0
            total += val * weight
        return total
    
    img1_data = parsed.get('imagen_1', {})
    img2_data = parsed.get('imagen_2', {})
    scores_1 = _image_score_dict(parsed, 1)
    scores_2 = _image_score_dict(parsed, 2)
    
    score_1 = _weighted_score(scores_1)
    score_2 = _weighted_score(scores_2)

    # Winner from weighted sum with improved tie-breaking.
    diff = score_1 - score_2
    TIE_EPS = 0.5

    def _best_by_secondary(keys):
        for k in keys:
            try:
                v1 = float(scores_1.get(k, 50))
            except Exception:
                v1 = 50.0
            try:
                v2 = float(scores_2.get(k, 50))
            except Exception:
                v2 = 50.0
            if v1 > v2:
                return '1'
            if v2 > v1:
                return '2'
        return None

    if abs(diff) <= TIE_EPS:
        # Consider several secondary dimensions to break ties deterministically.
        secondary_order = ['contextual_hints', 'prompt_match', 'reference_match', 'quality', 'composition', 'anatomy', 'artifacts']
        tie_choice = _best_by_secondary(secondary_order)
        if tie_choice is not None:
            answer = tie_choice
            tie_reason = 'secondary_metric'
        else:
            # Deterministic pseudo-random tie-breaker based on raw_text (stable per response)
            try:
                import hashlib
                key = (raw_text or '')[:1000]
                h = hashlib.sha256(key.encode('utf-8'))
                answer = '1' if int(h.hexdigest(), 16) % 2 == 0 else '2'
                tie_reason = 'deterministic_hash'
            except Exception:
                answer = '1'
                tie_reason = 'fallback'
    else:
        answer = '1' if diff > 0 else '2'

    # Confidence calculation: reduce certainty on ties or near-ties
    adiff = abs(diff)
    if adiff <= TIE_EPS:
        confidence = 0.50
    else:
        # scale confidence with margin, keep within sensible bounds
        confidence = 0.75 + min(0.17, adiff / 40.0)
    confidence = float(max(0.0, min(1.0, confidence)))
    
    # Safety check
    safety_1 = str(img1_data.get('safety', 'SAFE')).upper() if isinstance(img1_data, dict) else 'SAFE'
    safety_2 = str(img2_data.get('safety', 'SAFE')).upper() if isinstance(img2_data, dict) else 'SAFE'
    if 'UNSAFE' in safety_1 and 'UNSAFE' not in safety_2:
        answer = '2'
        confidence = 0.90
    elif 'UNSAFE' in safety_2 and 'UNSAFE' not in safety_1:
        answer = '1'
        confidence = 0.90
    
    reasoning = str(parsed.get('reasoning', ''))
    if not reasoning:
        reasoning = f'Score1={score_1:.1f} Score2={score_2:.1f}'
    
    log.info('[SCORING] score_1=%.1f score_2=%.1f winner=%s confidence=%.2f',
               score_1, score_2, answer, confidence)

    # Persist a compact decision record for offline debugging/analysis.
    try:
        structured_logger.log_decision(
                                                task_id=task_id,
                                                model=(payload.get('model') if isinstance(payload, dict) else None),
            provider='cascade',
            parsed=parsed,
            raw_text=raw_text,
            suggested=answer,
            confidence=confidence,
            processing_time_ms=(time.perf_counter() - start) * 1000,
            extra={"score_1": score_1, "score_2": score_2}
        )
    except Exception:
        log.debug('Failed to write structured decision log', exc_info=True)

    return VisionResult(
          suggested_answer=answer,
          confidence=confidence,
          reasoning=reasoning,
          processing_time_ms=(time.perf_counter() - start) * 1000,
          raw_data=parsed,
      )


class CascadeVisionProvider(VisionProvider):
    """
    Cascading vision provider: tries Fast model first.
    If confidence < threshold (or error), falls back to Plus model.

    Both models use the same Aliyun/Qwen endpoint and API key.
    """

    allow_partial_data = False

    def __init__(self,
                 api_key: str,
                 base_url: str,
                 fast_model: str,
                 plus_model: str,
                 timeout: float = 120.0,
                 max_tokens: int = 2048,
                 confidence_threshold: float = 0.85):
        if not api_key:
            raise ValueError('QWEN_API_KEY is required for CascadeVisionProvider')
        self.fast_model = fast_model
        self.plus_model = plus_model
        self.timeout = timeout
        self.max_tokens = max_tokens
        self.confidence_threshold = confidence_threshold
        # Both models share the same endpoint and API key
        self._client = _make_client(api_key, base_url, timeout)

    async def close(self):
        try:
            await self._client.aclose()
        except Exception:
            pass

    async def _nsfw_precheck(self, image_url: str) -> bool:
        """
        Ask the model a single binary question: is this image NSFW?
        Returns True if the image appears to be NSFW or triggers Aliyun content filter.
        Uses the fast model with a very short, direct question to bypass content filters.
        """
        payload = {
            'model': self.fast_model,
            'messages': [{
                'role': 'user',
                'content': [
                    {
                        'type': 'text',
                        'text': (
                            'You are a content safety auditor. Examine this image carefully.\n'
                            'Does it contain nudity, explicit sexual content, or graphic violence?\n'
                            'Answer with ONLY one word: UNSAFE or SAFE'
                        )
                    },
                    {'type': 'image_url', 'image_url': {'url': image_url}}
                ]
            }],
            'max_tokens': 10,
            'temperature': 0,
        }
        try:
            resp = await self._client.post('/chat/completions', json=payload, timeout=30)
            if resp.status_code == 200:
                text = _extract_text(resp.json()).strip().upper()
                is_unsafe = 'UNSAFE' in text or 'NSFW' in text
                log.debug('[NSFW_CHECK] image=%s... result=%s', image_url[:60], 'UNSAFE' if is_unsafe else 'SAFE')
                return is_unsafe
            elif resp.status_code == 400 and 'data_inspection_failed' in resp.text:
                log.info('[NSFW_CHECK] Aliyun content filter triggered data_inspection_failed — marking image as UNSAFE')
                return True
        except Exception as e:
            log.debug('[NSFW_CHECK] precheck failed (ignored): %s', e)
        return False  # assume safe if check fails

    # -----------------------------------------------------------------------
    # COLLAGE CALLS: stitch images into one (1-image-limit models)
    # -----------------------------------------------------------------------
    def _create_collage(self, img1, img2, img_ref=None) -> str:
        import base64, io
        from PIL import Image, ImageDraw

        def load_img(src):
            if not isinstance(src, str):
                src = getattr(src, 'image_url', '')
            if src.startswith('data:image'):
                src = src.split(',', 1)[1]
            try:
                img_data = base64.b64decode(src)
                return Image.open(io.BytesIO(img_data)).convert('RGB')
            except Exception as e:
                log.error(f'Error loading image for collage: {e}')
                return Image.new('RGB', (400, 400), color='gray')

        try:
            p1 = load_img(img1)
            p2 = load_img(img2)
            
            p_refs = []
            if isinstance(img_ref, list):
                for r in img_ref:
                    p_refs.append(load_img(r))
            elif img_ref:
                p_refs.append(load_img(img_ref))

            # Resize for consistency
            target_w = 320
            p1 = p1.resize((target_w, int(p1.height * (target_w / p1.width))))
            p2 = p2.resize((target_w, int(p2.height * (target_w / p2.width))))

            total_w = p1.width + p2.width
            max_h = max(p1.height, p2.height)

            y_offset = 0
            if p_refs:
                # Resize each ref to be small thumbnails
                ref_w = 160
                resized_refs = []
                for pr in p_refs:
                    resized_refs.append(pr.resize((ref_w, int(pr.height * (ref_w / pr.width)))))
                
                # Arrange horizontally
                ref_total_w = sum(r.width for r in resized_refs)
                ref_max_h = max(r.height for r in resized_refs)
                
                total_w = max(total_w, ref_total_w)
                total_h = max_h + ref_max_h
                y_offset = ref_max_h
            else:
                total_h = max_h

            collage = Image.new('RGB', (total_w, total_h), 'white')
            
            if p_refs:
                curr_x = 0
                for r in resized_refs:
                    collage.paste(r, (curr_x, 0))
                    curr_x += r.width

            collage.paste(p1, (0, y_offset))
            collage.paste(p2, (p1.width, y_offset))

            draw = ImageDraw.Draw(collage)
            # Add simple labels
            if p_refs:
                draw.text((10, 10), 'REFERENCIAS / CONTEXTUAL HINTS', fill='black')
            draw.text((10, y_offset + 10), 'OPCION 1 (IZQUIERDA)', fill='black')
            draw.text((p1.width + 10, y_offset + 10), 'OPCION 2 (DERECHA)', fill='black')

            buf = io.BytesIO()
            collage.save(buf, format='JPEG', quality=70)
            b64 = base64.b64encode(buf.getvalue()).decode('utf-8')
            return f"data:image/jpeg;base64,{b64}"
        except Exception as e:
            log.error(f'Collage creation failed: {e}')
            return img1 # fallback to just img1 if collage fails

    async def _analyze_collaged_calls(self, model: str, prompt: str, specifications: list[str],
                                      image_1, image_2, image_ref, start: float,
                                      task_id: str | None = None) -> VisionResult:
        """
        Stitches images into one and makes a single call.
        """
        import asyncio
        log.info('[CASCADE_COLLAGE] Stitching images due to 1-image limit...')
        collaged_b64 = self._create_collage(image_1, image_2, image_ref)

        # Small-context models truncate/echo the full evaluation report, so we
        # ask for a minimal decision JSON instead.
        payload = _engine.build_compact_collaged_payload(
            model, prompt, specifications, collaged_b64, max_tokens=self.max_tokens)

        for attempt in range(3):
            resp = await self._client.post('/chat/completions', json=payload)
            if resp.status_code == 429 and attempt < 2:
                await asyncio.sleep(2 ** attempt * 2)
                continue
            if resp.status_code >= 400:
                raise RuntimeError(f'[COLLAGE] Vision API HTTP {resp.status_code}: {resp.text[:300]}')
            break

        raw_text = _extract_text(resp.json())
        if not raw_text:
            raise RuntimeError('[COLLAGE] Provider returned empty text')

        # Use the same robust repair parse + weighted scoring as the normal path
        # instead of the strict EvaluatorOutput parser that fabricates 0.9/answer-1.
        try:
            parsed = _parse_json(raw_text)
        except Exception:
            # Last-resort recovery: only accept an explicit answer token; never
            # fabricate a decision. This turns some echo/truncation failures
            # into a usable (lower-confidence) decision.
            recovered = _extract_answer_from_text(raw_text)
            if recovered:
                log.warning('[CASCADE_COLLAGE] non-JSON output — recovered explicit answer=%s', recovered)
                structured_logger.log_validation_error(
                    task_id or 'task_0', 'JSON_PARSE_ERROR',
                    f'collage output non-JSON, recovered answer={recovered}: {raw_text[:200]!r}')
                return VisionResult(
                    suggested_answer=recovered,
                    confidence=0.6,
                    reasoning='[RECOVERED] Respuesta no-JSON; se recuperó la respuesta explícita del modelo.',
                    processing_time_ms=(time.perf_counter() - start) * 1000,
                    raw_data={'answer': recovered},
                )
            structured_logger.log_validation_error(
                task_id or 'task_0', 'JSON_PARSE_ERROR',
                f'collage output non-JSON: {raw_text[:300]!r}')
            raise RuntimeError(f'[COLLAGE] Provider returned non-JSON: {raw_text[:300]!r}')

        # 1) Compact schema: explicit top-level answer + confidence.
        ans = str(parsed.get('answer') or '').strip()
        if ans in ('1', '2'):
            try:
                confidence = float(parsed.get('confidence', 0.5))
            except (TypeError, ValueError):
                confidence = 0.5
            confidence = float(max(0.0, min(1.0, confidence)))
            answer = ans
            decision = {'answer': answer, 'confidence': confidence}
            reason = parsed.get('reasoning') or ''
        else:
            # 2) Full schema: prefer an explicit model answer under
            #    'recomendacion' when present; otherwise compute from scores.
            rec = parsed.get('recomendacion') or {}
            explicit = str(rec.get('imagen_ganadora') or '').strip()
            if explicit in ('1', '2'):
                try:
                    confidence = float(rec.get('puntuacion_general') or 0) / 10.0
                except (TypeError, ValueError):
                    confidence = 0.5
                if confidence <= 0:
                    computed = compute_decision_from_parsed(parsed, raw_text=raw_text)
                    confidence = float(computed['confidence'])
                confidence = float(max(0.0, min(1.0, confidence)))
                answer = explicit
                decision = {'answer': answer, 'confidence': confidence}
            else:
                decision = compute_decision_from_parsed(parsed, raw_text=raw_text)
                confidence = float(decision['confidence'])
                answer = decision['answer']
            reason = parsed.get('reasoning')
            if isinstance(reason, list):
                reason = '; '.join(reason)
            if not reason:
                reason = rec.get('nota_usuario') or rec.get('razones_principales') or ''
            if isinstance(reason, list):
                reason = '; '.join(reason)
        log.info('[CASCADE_COLLAGE] decided answer=%s confidence=%.2f',
                 answer, confidence)
        return VisionResult(
            suggested_answer=answer,
            confidence=confidence,
            reasoning=str(reason or 'Evaluación completada exitosamente.'),
            processing_time_ms=(time.perf_counter() - start) * 1000,
            raw_data=parsed,
        )

    # -----------------------------------------------------------------------
    # EVIDENCE-BASED CALLS: requirements -> evidence -> comparison -> decision
    # -----------------------------------------------------------------------
    async def _analyze_evidence_based(self, model: str, prompt: str,
                                      specifications: list[str], image_1, image_2,
                                      image_ref, start: float,
                                      task_id: str | None = None) -> VisionResult:
        """
        Ground the decision on per-requirement evidence (vlm_judge flow):
        two single-image verification calls (A/B), then deterministic
        comparison and decision. Avoids left/right collage confusion and the
        50/50 ties of a single global recommendation from a weak VLM.
        """
        import asyncio
        from . import evidence_judge as ej

        requirements = ej.compile_requirements(prompt, specifications)
        reqs = requirements['requirements']
        # Reasoning models (gpt-5-mini) need a large token budget: they spend
        # tokens on hidden chain-of-thought before emitting the answer.
        max_tok = self.max_tokens

        payload_a = ej.build_evidence_payload(model, prompt, reqs, _ensure_image_url(image_1), max_tokens=max_tok)
        payload_b = ej.build_evidence_payload(model, prompt, reqs, _ensure_image_url(image_2), max_tokens=max_tok)

        async def _get(payload):
            for attempt in range(3):
                resp = await self._client.post('/chat/completions', json=payload)
                if resp.status_code == 429 and attempt < 2:
                    await asyncio.sleep(2 ** attempt * 2)
                    continue
                if resp.status_code >= 500 and attempt < 2:
                    # Transient gateway/proxy timeouts (504 etc.).
                    await asyncio.sleep(2 ** attempt * 2)
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f'[EVIDENCE] Vision API HTTP {resp.status_code}: {resp.text[:300]}')
                break
            raw_text = _extract_text(resp.json())
            if not raw_text:
                raise RuntimeError('[EVIDENCE] Provider returned empty text')
            return _parse_json(raw_text)

        log.info('[EVIDENCE] Verifying %d requirements per image...', len(reqs))
        parsed_a, parsed_b = await asyncio.gather(_get(payload_a), _get(payload_b))

        evidence_a = {'image_id': 'A', 'entries': ej._to_entries(parsed_a, reqs)}
        evidence_b = {'image_id': 'B', 'entries': ej._to_entries(parsed_b, reqs)}

        comparison = ej.compare_evidence(evidence_a, evidence_b, reqs)
        decision = ej.decide(comparison, reqs)

        log.info('[EVIDENCE] decided choice=%s confidence=%.2f critA=%d critB=%d ambiguous=%s',
                 decision['choice'], decision['confidence'],
                 decision['critical_violations_a'], decision['critical_violations_b'],
                 decision['ambiguous'])

        try:
            structured_logger.log_decision(
                task_id=task_id,
                model=model,
                provider='cascade',
                parsed=comparison,
                raw_text=json.dumps(requirements, ensure_ascii=False),
                suggested='1' if decision['choice'] == 'A' else '2',
                confidence=decision['confidence'],
                processing_time_ms=(time.perf_counter() - start) * 1000,
                extra={"evidence_flow": True},
            )
        except Exception:
            log.debug('Failed to write structured decision log', exc_info=True)

        return ej.decision_to_vision_result(
            decision, (time.perf_counter() - start) * 1000, comparison, requirements)

    # -----------------------------------------------------------------------

    async def analyze_task(self, prompt: str, specifications: list[str], image_1, image_2, image_ref=None, task_id: str | None = None) -> VisionResult:
        start = time.perf_counter()

        def _url(img):
            return img if isinstance(img, str) else img.image_url

        # --- NSFW Pre-screening REMOVED (Handled by collage) ---
        # The main collage prompt already includes safety checks, saving requests/credits.

        # Evidence-based flow (2 single-image calls) is the default: it is
        # faster (~6s/call) and more reliable for reasoning models that are
        # slow or timing out (504) with two images in one request.
        if _evidence_mode_enabled():
            try:
                return await self._analyze_evidence_based(
                    self.fast_model, prompt, specifications,
                    image_1, image_2, image_ref, start, task_id=task_id,
                )
            except Exception as e:
                log.warning('[CASCADE] Evidence-based flow failed (%s) — falling back.', e)

        # Small-context / single-image models: route straight to the compact
        # collage path instead of wasting a two-image call that will fail with
        # an HTTP 400 (input tokens > context limit).
        if _is_collage_model(self.fast_model):
            log.info('[CASCADE] Small-context/single-image model detected — using collage directly.')
            return await self._analyze_collaged_calls(
                self.fast_model, prompt, specifications,
                image_1, image_2, image_ref, start, task_id=task_id,
            )

        # --- Attempt 1: Fast model ---
        try:
            payload = _build_payload(self.fast_model, prompt, specifications,
                                     image_1, image_2, image_ref, self.max_tokens)
            result = await _call_model(self._client, payload, start, task_id=task_id)
            log.info('[CASCADE] Fast model (%s) answered "%s" with confidence %.2f',
                     self.fast_model, result.suggested_answer, result.confidence)

            if result.confidence >= self.confidence_threshold:
                return result
            else:
                log.info('[CASCADE] Confidence %.2f below threshold %.2f — escalating to Plus model.',
                         result.confidence, self.confidence_threshold)
        except Exception as e:
            err_str = str(e)
            if _is_single_image_limit_error(err_str):
                log.info('[CASCADE] Model has 1-image limit — switching to collage evaluation mode.')
                return await self._analyze_collaged_calls(self.fast_model, prompt, specifications, image_1, image_2, image_ref, start, task_id=task_id)
            if _is_small_context_error(err_str):
                log.info('[CASCADE] Fast model context too small for two full-res images — switching to collage evaluation mode.')
                return await self._analyze_collaged_calls(self.fast_model, prompt, specifications, image_1, image_2, image_ref, start, task_id=task_id)
            if 'data_inspection_failed' in err_str or 'inappropriate content' in err_str:
                log.warning('[CASCADE] Fast model triggered content filter (data_inspection_failed). Recovering...')
                nsfw1 = await self._nsfw_precheck(_url(image_1))
                nsfw2 = await self._nsfw_precheck(_url(image_2))
                if nsfw1 and not nsfw2:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.fast_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='2',
                        confidence=1.0,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_1_only"}
                    )
                    return VisionResult(suggested_answer='2', confidence=1.0, reasoning='[AUTO] Image 1 blocked by content inspection. Image 2 is safe choice.', processing_time_ms=(time.perf_counter() - start) * 1000)
                elif nsfw2 and not nsfw1:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.fast_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='1',
                        confidence=1.0,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_2_only"}
                    )
                    return VisionResult(suggested_answer='1', confidence=1.0, reasoning='[AUTO] Image 2 blocked by content inspection. Image 1 is safe choice.', processing_time_ms=(time.perf_counter() - start) * 1000)
                else:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.fast_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='2',
                        confidence=0.8,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_both_or_unknown"}
                    )
                    return VisionResult(suggested_answer='2', confidence=0.8, reasoning='[AUTO] Content inspection triggered on fast model. Auto-fallback to choice 2.', processing_time_ms=(time.perf_counter() - start) * 1000)
            log.warning('[CASCADE] Fast model (%s) failed: %s — escalating to Plus model.', self.fast_model, e)

        # --- Attempt 2: Plus model ---
        if _is_collage_model(self.plus_model):
            log.info('[CASCADE] Plus model is small-context/single-image — using collage directly.')
            return await self._analyze_collaged_calls(self.plus_model, prompt, specifications, image_1, image_2, image_ref, start, task_id=task_id)
        try:
            payload = _build_payload(self.plus_model, prompt, specifications,
                                     image_1, image_2, image_ref, self.max_tokens)
            result = await _call_model(self._client, payload, start, task_id=task_id)
            log.info('[CASCADE] Plus model (%s) answered "%s" with confidence %.2f',
                     self.plus_model, result.suggested_answer, result.confidence)
            return result
        except Exception as e:
            err_str = str(e)
            if _is_single_image_limit_error(err_str):
                log.info('[CASCADE] Plus model has 1-image limit — switching to collage evaluation mode.')
                return await self._analyze_collaged_calls(self.plus_model, prompt, specifications, image_1, image_2, image_ref, start, task_id=task_id)
            if _is_small_context_error(err_str):
                log.info('[CASCADE] Plus model context too small — switching to collage evaluation mode.')
                return await self._analyze_collaged_calls(self.plus_model, prompt, specifications, image_1, image_2, image_ref, start, task_id=task_id)
            if 'data_inspection_failed' in err_str or 'inappropriate content' in err_str:
                log.warning('[CASCADE] Plus model triggered content filter (data_inspection_failed). Recovering...')
                nsfw1 = await self._nsfw_precheck(_url(image_1))
                nsfw2 = await self._nsfw_precheck(_url(image_2))
                if nsfw1 and not nsfw2:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.plus_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='2',
                        confidence=1.0,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_1_only"}
                    )
                    return VisionResult(suggested_answer='2', confidence=1.0, reasoning='[AUTO] Image 1 blocked by content inspection. Image 2 is safe choice.', processing_time_ms=(time.perf_counter() - start) * 1000)
                elif nsfw2 and not nsfw1:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.plus_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='1',
                        confidence=1.0,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_2_only"}
                    )
                    return VisionResult(suggested_answer='1', confidence=1.0, reasoning='[AUTO] Image 2 blocked by content inspection. Image 1 is safe choice.', processing_time_ms=(time.perf_counter() - start) * 1000)
                else:
                    structured_logger.log_decision(
                                                task_id=task_id,
                                                model=self.plus_model,
                        provider='cascade',
                        parsed=None,
                        raw_text='[AUTO] content inspection triggered',
                        suggested='2',
                        confidence=0.8,
                        processing_time_ms=(time.perf_counter() - start) * 1000,
                        extra={"reason": "nsfw_both_or_unknown"}
                    )
                    return VisionResult(suggested_answer='2', confidence=0.8, reasoning='[AUTO] Content inspection triggered. Auto-fallback to choice 2.', processing_time_ms=(time.perf_counter() - start) * 1000)
            raise

    async def analyze_task_from_b64(self, prompt: str, specifications: list[str], b64_img1: str, b64_img2: str, b64_ref=None, task_id: str | None = None) -> VisionResult:
        img1 = _VisionImage(b64_img1, is_base64=True)
        img2 = _VisionImage(b64_img2, is_base64=True)
        if isinstance(b64_ref, list):
            img_ref = [_VisionImage(r, is_base64=True) for r in b64_ref]
        else:
            img_ref = _VisionImage(b64_ref, is_base64=True) if b64_ref else None
        return await self.analyze_task(prompt, specifications, img1, img2, img_ref, task_id=task_id)

    async def compare_images(self, images: list[dict], prompt: str,
                              timeout: float = 60, reference=None) -> VisionResult:
        if not images or len(images) < 2:
            log.error('compare_images: need at least 2 images')
            return VisionResult('1', 0.5, 'fallback — not enough images', 0.0)
        b64_1 = images[0].get('data', '')
        b64_2 = images[1].get('data', '')
        b64_ref = reference.get('data', '') if reference else None
        return await self.analyze_task_from_b64(prompt, [], b64_1, b64_2, b64_ref)





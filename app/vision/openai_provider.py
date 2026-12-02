from __future__ import annotations

import json, logging, re, time
import httpx
from .models import VisionResult
from .provider import VisionProvider
from .logger import structured_logger

log = logging.getLogger('agent')

DEFAULT_BASE_URL = 'https://api.openai.com/v1'
DEFAULT_MODEL    = 'nvidia/llama-3.1-nemotron-nano-vl-8b-v1'

_INSTRUCTION = (
    'You are an expert image quality evaluator for an AI annotation task.\n'
    'You will receive up to THREE images: Result 1, Reference (target), and Result 2.\n'
    'You will also receive a reference description / prompt and evaluation criteria.\n\n'
    'Your task: decide which generated image (Result 1 or Result 2) BETTER matches the Reference image and prompt.\n\n'
    'CRITICAL PRIORITY RULES (Style vs. Prompt):\n'
    '- If the prompt does NOT contradict the Style Reference: Both results must match all style criteria and all prompt requirements equally.\n'
    '- If the prompt explicitly CONTRADICTS the Style Reference (e.g. style is B&W but prompt says "red dress"): The PROMPT takes priority.\n'
    '- Quality Exception: Low resolution/poor quality in the Style Reference is NOT part of the style. Do not favor blurry/low-quality generated images.\n'
    '- Copying Exception: The generated image MUST NOT be an exact copy of the Style Reference. Penalize images that just copy the reference instead of adapting the style to the prompt.\n\n'
    'EVALUATION CRITERIA:\n'
    '1. PROMPT ADHERENCE: Does the image follow the user\'s prompt exactly? (Takes priority in case of conflict).\n'
    '2. STYLE MATCH: Compare Photographic (textures, lighting, color, contrast) or Illustration aspects against the Reference.\n'
    '3. ANATOMY ERRORS: Human anatomy errors (wrong fingers, distorted faces, extra limbs) are MAJOR flaws. Penalize them heavily.\n'
    '4. OVERALL QUALITY: General visual appeal and lack of artifacts.\n\n'
    'PROCESS: You MUST use chain-of-thought. In the "reasoning" field, analyze the Reference image, then Result 1, then Result 2. Finally, state which is better.\n\n'
    'Respond ONLY with a JSON object — no prose, no markdown fences:\n'
    '{\n'
    '  "reasoning": "Step 1: Analyze Reference. Step 2: Analyze Result 1. Step 3: Analyze Result 2. Step 4: Compare and apply Priority Rules.",\n'
    '  "confidence": 0.0-1.0,\n'
    '  "answer": "1" or "2"\n'
    '}\n\n'
    'Rules:\n'
    '- "reasoning" MUST be written first so you can think before deciding.\n'
    '- "answer" must be exactly "1" or "2"\n'
    '- "confidence" is a float from 0.0 (total guess) to 1.0 (certain)\n'
)


class _VisionImage:
    """Thin adapter so base64 data or raw URLs both work in _build_payload."""
    def __init__(self, url_or_b64: str, is_base64: bool = False):
        if is_base64:
            self.image_url = f'data:image/jpeg;base64,{url_or_b64}'
        else:
            self.image_url = url_or_b64


class OpenAIVisionProvider(VisionProvider):
    """
    OpenAI-compatible chat/completions vision client.
    Works with BluesMinds, OpenAI, or any compatible gateway.

    Always returns VisionResult with:
      .suggested_answer  →  "1" or "2"
      .confidence        →  float 0.0-1.0
      .reasoning         →  str
      .processing_time_ms → float
    """

    allow_partial_data = False

    def __init__(self, api_key, model=DEFAULT_MODEL, timeout=60.0,
                 client=None, base_url=DEFAULT_BASE_URL, max_tokens=512):
        if not api_key:
            raise ValueError('VISION_API_KEY is required')
        self.model      = model
        self.max_tokens = max_tokens
        self.client     = client or httpx.AsyncClient(
            base_url=(base_url or DEFAULT_BASE_URL).rstrip('/'),
            headers={
                'Authorization': f'Bearer {api_key}',
                'Content-Type': 'application/json',
            },
            timeout=httpx.Timeout(timeout),
            limits=httpx.Limits(max_connections=10, max_keepalive_connections=5),
        )

    async def close(self):
        try:
            await self.client.aclose()
        except Exception:
            pass

    # ── internal ─────────────────────────────────────────────────────────────

    def _build_payload(self, prompt: str, specifications: list[str],
                       image_1, image_2, image_ref=None) -> dict:
        criteria = '; '.join(specifications or []) or 'none provided'
        text = f'{_INSTRUCTION}\nPrompt: {prompt}\nCriteria: {criteria}'
        # Support both _VisionImage objects and plain strings
        def _url(img):
            if isinstance(img, str):
                return img
            return img.image_url

        content = [{'type': 'text', 'text': text}]
        
        content.append({'type': 'text', 'text': 'Result 1 (left):'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_1)}})
        
        refs = image_ref if isinstance(image_ref, (list, tuple)) else ([image_ref] if image_ref else [])
        for i, ref in enumerate(refs, 1):
            content.append({'type': 'text', 'text': f'Reference Image {i} (the target style to match):'})
            content.append({'type': 'image_url', 'image_url': {'url': _url(ref)}})
            
        content.append({'type': 'text', 'text': 'Result 2 (right):'})
        content.append({'type': 'image_url', 'image_url': {'url': _url(image_2)}})

        return {
            'model': self.model,
            'messages': [{'role': 'user', 'content': content}],
            'max_tokens': self.max_tokens,
            'temperature': 0,
        }

    @staticmethod
    def _extract_text(data: dict) -> str:
        for choice in data.get('choices') or []:
            msg = choice.get('message') or {}
            content = msg.get('content')
            if isinstance(content, str) and content.strip():
                return content
            if isinstance(content, list):
                joined = ''.join(p.get('text', '') for p in content if isinstance(p, dict))
                if joined.strip():
                    return joined
        if data.get('output_text'):
            return data['output_text']
        return ''.join(
            c.get('text', '')
            for o in data.get('output', [])
            for c in o.get('content', [])
            if c.get('type') in ('output_text', 'text')
        )

    @staticmethod
    def _parse_json(text: str) -> dict:
        cleaned = text.strip()
        if cleaned.startswith('```'):
            cleaned = re.sub(r'^```[a-zA-Z]*\s*', '', cleaned)
            cleaned = re.sub(r'\s*```$', '', cleaned)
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
        raise RuntimeError(f'Vision provider returned non-JSON: {text[:200]!r}')

    async def _post_and_parse(self, payload: dict, start: float) -> VisionResult:
        import asyncio
        max_retries = 3
        for attempt in range(max_retries):
            response = await self.client.post('/chat/completions', json=payload)
            if response.status_code == 429 and attempt < max_retries - 1:
                wait_time = 2 ** attempt * 2
                log.warning('Vision API 429 Too Many Requests. Retrying in %ds...', wait_time)
                await asyncio.sleep(wait_time)
                continue
            if response.status_code >= 400:
                raise RuntimeError(
                    f'Vision API HTTP {response.status_code}: {response.text[:300]}')
            break
            
        raw_text = self._extract_text(response.json())
        parsed   = self._parse_json(raw_text)
        answer   = str(parsed.get('answer', '')).strip()
        if answer not in ('1', '2'):
            # Try to salvage: look for "left"/"right" or "first"/"second"
            raw = answer.lower()
            if any(k in raw for k in ('left', 'first', 'one', 'result 1', 'image 1')):
                answer = '1'
            elif any(k in raw for k in ('right', 'second', 'two', 'result 2', 'image 2')):
                answer = '2'
            else:
                raise RuntimeError(f'Vision provider returned invalid answer: {answer!r}')
        try:
            confidence = min(1.0, max(0.0, float(parsed.get('confidence', 0.5))))
        except (TypeError, ValueError):
            confidence = 0.5
        processing_ms = (time.perf_counter() - start) * 1000

        # Log decision for offline analysis
        try:
            structured_logger.log_decision(
                model=self.model,
                provider='openai',
                parsed=parsed,
                raw_text=raw_text,
                suggested=answer,
                confidence=confidence,
                processing_time_ms=processing_ms,
            )
        except Exception:
            log.debug('Failed to write structured decision log', exc_info=True)

        return VisionResult(
            suggested_answer  = answer,
            confidence        = confidence,
            reasoning         = str(parsed.get('reasoning', '')),
            processing_time_ms = processing_ms,
            raw_data = parsed,
        )

    # ── public API ────────────────────────────────────────────────────────────

    async def analyze_task(self, prompt: str, specifications: list[str],
                           image_1, image_2, image_ref=None) -> VisionResult:
        """
        Primary method: accepts _VisionImage objects or raw URL/base64 strings.
        Returns VisionResult always.
        """
        start   = time.perf_counter()
        payload = self._build_payload(prompt, specifications, image_1, image_2, image_ref)
        return await self._post_and_parse(payload, start)

    async def analyze_task_from_b64(self, prompt: str, specifications: list[str],
                                     b64_img1: str, b64_img2: str, b64_ref=None) -> VisionResult:
        """
        Convenience wrapper: accepts raw base64 JPEG strings.
        Used by pipeline.process().
        """
        img1 = _VisionImage(b64_img1, is_base64=True)
        img2 = _VisionImage(b64_img2, is_base64=True)
        if isinstance(b64_ref, (list, tuple)):
            img_ref = [_VisionImage(r, is_base64=True) for r in b64_ref]
        else:
            img_ref = _VisionImage(b64_ref, is_base64=True) if b64_ref else None
        return await self.analyze_task(prompt, specifications, img1, img2, img_ref)

    # kept for backward-compat but now also returns VisionResult
    async def compare_images(self, images: list[dict], prompt: str,
                              timeout: float = 60, reference=None) -> VisionResult:
        """
        Legacy / pipeline entry-point.
        images: [{'index':0,'data':'<base64>'}, {'index':1,'data':'<base64>'}]
        Now returns VisionResult (not a plain dict).
        """
        if not images or len(images) < 2:
            log.error('compare_images: need at least 2 images')
            return VisionResult('1', 0.5, 'fallback — not enough images', 0.0)
        b64_1 = images[0].get('data', '')
        b64_2 = images[1].get('data', '')
        b64_ref = reference.get('data', '') if reference else None
        return await self.analyze_task_from_b64(prompt, [], b64_1, b64_2, b64_ref)

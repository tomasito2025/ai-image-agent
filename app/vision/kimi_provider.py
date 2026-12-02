from __future__ import annotations

import json, logging, re, time
import httpx
from .models import VisionResult
from .provider import VisionProvider
from .logger import structured_logger

log = logging.getLogger('agent')

DEFAULT_BASE_URL = 'https://api.tokenrouter.com/v1'
DEFAULT_MODEL    = 'moonshot-v1-32k-vision-preview' # Or Kimi K3 equivalent

_INSTRUCTION = (
    'You are a rigorous and objective expert in computer vision and image quality evaluation.\n'
    'You will be provided with a reference prompt, an optional reference image, and up to two generated images (Result 1 and Result 2).\n\n'
    'CRITICAL RULES AGAINST HALLUCINATION:\n'
    '- Describe EXACTLY and ONLY what you see in the images.\n'
    '- If you cannot see a specific detail clearly, explicitly state "Detail X is not visible" instead of guessing.\n'
    '- Do NOT imagine elements that are not present. Do NOT assume context beyond the pixels.\n'
    '- Focus on strict visual evidence.\n\n'
    'EVALUATION STEPS:\n'
    'Step 1: Analyze the Prompt. What is the explicit subject, style, lighting, and composition requested?\n'
    'Step 2: Describe Result 1 using strict criteria (Subject, Sharpness, Color, Anatomy, Artifacts, Text, Composition).\n'
    'Step 3: Describe Result 2 using the same strict criteria.\n'
    'Step 4: Compare both images point-by-point against the Prompt.\n'
    '   - If a prompt specifies a detail and one image lacks it, penalize it.\n'
    '   - If human anatomy is distorted (extra fingers, weird faces), penalize it heavily.\n'
    'Step 5: Conclude which image BETTER matches the prompt and criteria.\n\n'
    'OUTPUT FORMAT:\n'
    'You MUST respond ONLY with a JSON object. No markdown formatting, no code blocks, no prose.\n'
    '{\n'
    '  "reasoning": "Step 1... Step 2... Step 3... Step 4... Step 5...",\n'
    '  "confidence": 0.0 to 1.0,\n'
    '  "answer": "1" or "2"\n'
    '}\n'
)

class _VisionImage:
    def __init__(self, url_or_b64: str, is_base64: bool = False):
        if is_base64:
            self.image_url = f'data:image/jpeg;base64,{url_or_b64}'
        else:
            self.image_url = url_or_b64

class KimiVisionProvider(VisionProvider):
    """
    TokenRouter/Kimi-compatible vision provider.
    """

    allow_partial_data = False

    def __init__(self, api_key, model=DEFAULT_MODEL, timeout=60.0,
                 client=None, base_url=DEFAULT_BASE_URL, max_tokens=1024):
        if not api_key:
            raise ValueError('KIMI_API_KEY is required')
        self.model      = model or DEFAULT_MODEL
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

    def _build_payload(self, prompt: str, specifications: list[str],
                       image_1, image_2, image_ref=None) -> dict:
        criteria = '; '.join(specifications or []) or 'none provided'
        text = f'{_INSTRUCTION}\n\nTarget Prompt: {prompt}\nCriteria: {criteria}'
        
        def _url(img):
            if isinstance(img, str): return img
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
            'temperature': 0, # Force deterministic/analytical
        }

    @staticmethod
    def _extract_text(data: dict) -> str:
        for choice in data.get('choices') or []:
            msg = choice.get('message') or {}
            content = msg.get('content') or ''
            reasoning = msg.get('reasoning_content') or ''
            
            # Si hay reasoning y content, idealmente el JSON está en content.
            # Pero si content está vacío o no es JSON válido, usamos ambos.
            combined = f"{reasoning}\n{content}".strip()
            if combined:
                return combined
        if data.get('output_text'):
            return data['output_text']
        return ''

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
            
        text = self._extract_text(response.json())
        if not text:
            raise RuntimeError(f"Vision provider returned empty text. Raw API response: {response.text[:500]}")
        parsed   = self._parse_json(text)
        answer   = str(parsed.get('answer', '')).strip()
        if answer not in ('1', '2'):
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

        # Log decision for offline analysis (non-destructive)
        try:
            structured_logger.log_decision(
                model=self.model,
                provider='kimi',
                parsed=parsed,
                raw_text=text,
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

    async def analyze_task(self, prompt: str, specifications: list[str],
                           image_1, image_2, image_ref=None) -> VisionResult:
        start   = time.perf_counter()
        payload = self._build_payload(prompt, specifications, image_1, image_2, image_ref)
        return await self._post_and_parse(payload, start)

    async def analyze_task_from_b64(self, prompt: str, specifications: list[str],
                                     b64_img1: str, b64_img2: str, b64_ref=None) -> VisionResult:
        img1 = _VisionImage(b64_img1, is_base64=True)
        img2 = _VisionImage(b64_img2, is_base64=True)
        if isinstance(b64_ref, (list, tuple)):
            img_ref = [_VisionImage(r, is_base64=True) for r in b64_ref]
        else:
            img_ref = _VisionImage(b64_ref, is_base64=True) if b64_ref else None
        return await self.analyze_task(prompt, specifications, img1, img2, img_ref)

    async def compare_images(self, images: list[dict], prompt: str,
                              timeout: float = 60, reference=None) -> VisionResult:
        if not images or len(images) < 2:
            log.error('compare_images: need at least 2 images')
            return VisionResult('1', 0.5, 'fallback — not enough images', 0.0)
        b64_1 = images[0].get('data', '')
        b64_2 = images[1].get('data', '')
        b64_ref = reference.get('data', '') if reference else None
        return await self.analyze_task_from_b64(prompt, [], b64_1, b64_2, b64_ref)

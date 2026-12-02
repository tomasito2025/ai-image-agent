"""
translator.py
Translates English prompts to Spanish using the Qwen VLM API.
If the API is unavailable, falls back to keyword-based translation.
The original English prompt is NEVER modified — only the display copy is translated.
"""
from __future__ import annotations
import logging
import os
import re

log = logging.getLogger('agent')


def translate_prompt_to_spanish(prompt: str) -> str:
    """
    Translates an English prompt to Spanish.
    Uses Qwen API when available, falls back to keyword mapping.
    Returns the translated text for display only.
    """
    if not prompt or not prompt.strip():
        return ""

    # Try real API translation first
    try:
        result = _api_translate(prompt)
        if result and result.strip() and result.strip() != prompt.strip():
            return result.strip()
    except Exception as e:
        log.debug('[TRANSLATOR] API translation failed, using fallback: %s', e)

    # Fallback: keyword-based translation
    return _keyword_translate(prompt)


def _api_translate(prompt: str) -> str:
    """Call Qwen API synchronously for translation."""
    import httpx

    api_key  = os.getenv('QWEN_API_KEY') or os.getenv('VISION_API_KEY', '')
    base_url = os.getenv('QWEN_BASE_URL') or os.getenv('VISION_BASE_URL', 'https://api.bluesminds.com/v1')
    model    = os.getenv('QWEN_FAST_MODEL') or os.getenv('VISION_MODEL', 'meta/llama-3.2-11b-vision-instruct')

    if not api_key:
        return ''

    payload = {
        'model': model,
        'messages': [{
            'role': 'user',
            'content': (
                'Translate this image generation prompt from English to Spanish. '
                'Keep technical terms and proper nouns as-is. '
                'Reply ONLY with the Spanish translation, no explanations:\n\n'
                f'{prompt}'
            )
        }],
        'max_tokens': 256,
        'temperature': 0.1,
    }

    with httpx.Client(
        base_url=base_url.rstrip('/'),
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        timeout=15.0
    ) as client:
        resp = client.post('/chat/completions', json=payload)
        if resp.status_code == 200:
            data = resp.json()
            for choice in data.get('choices', []):
                text = choice.get('message', {}).get('content', '').strip()
                if text:
                    return text
    return ''


def translate_reasoning_to_spanish(reasoning: str) -> str:
    """
    Translates and SIMPLIFIES the AI reasoning to Spanish.
    Makes it easy to understand — like explaining to a 10-year-old.
    """
    if not reasoning or not reasoning.strip():
        return ""

    try:
        result = _api_simplify_reasoning(reasoning)
        if result and result.strip():
            return result.strip()
    except Exception as e:
        log.debug('[TRANSLATOR] Reasoning simplification failed: %s', e)

    return reasoning  # return original as fallback


def _api_simplify_reasoning(reasoning: str) -> str:
    """Call Qwen to simplify and translate reasoning to Spanish."""
    import httpx

    api_key  = os.getenv('QWEN_API_KEY') or os.getenv('VISION_API_KEY', '')
    base_url = os.getenv('QWEN_BASE_URL') or os.getenv('VISION_BASE_URL', 'https://api.bluesminds.com/v1')
    model    = os.getenv('QWEN_FAST_MODEL') or os.getenv('VISION_MODEL', 'meta/llama-3.2-11b-vision-instruct')

    if not api_key:
        return ''

    payload = {
        'model': model,
        'messages': [{
            'role': 'user',
            'content': (
                'Translate and simplify this AI image evaluation reasoning to Spanish. '
                'Use simple words, like explaining to a 10-year-old child. '
                'Use short sentences. Use emojis to make it fun and clear. '
                'Keep it under 150 words. Format with bullet points if possible.\n\n'
                f'REASONING:\n{reasoning[:600]}'
            )
        }],
        'max_tokens': 300,
        'temperature': 0.2,
    }

    with httpx.Client(
        base_url=base_url.rstrip('/'),
        headers={'Authorization': f'Bearer {api_key}', 'Content-Type': 'application/json'},
        timeout=15.0
    ) as client:
        resp = client.post('/chat/completions', json=payload)
        if resp.status_code == 200:
            data = resp.json()
            for choice in data.get('choices', []):
                text = choice.get('message', {}).get('content', '').strip()
                if text:
                    return text
    return ''


def _keyword_translate(prompt: str) -> str:
    """Keyword-based fallback translation (very basic)."""
    replacements = [
        # Dimensions & styles
        ('3D rendered', '3D renderizado'),
        ('flat lay', 'composición plana'),
        ('isometric view', 'vista isométrica'),
        ('flat illustration', 'ilustración plana'),
        ('vector icon', 'ícono vectorial'),
        ('hand-drawn', 'dibujado a mano'),
        ('oil painting', 'pintura al óleo'),
        ('watercolor', 'acuarela'),
        ('photorealistic', 'fotorrealista'),
        ('cartoon', 'caricatura'),
        # Colors
        ('white background', 'fondo blanco'),
        ('black background', 'fondo negro'),
        ('gradient background', 'fondo degradado'),
        ('lilac-to-peach', 'lila a durazno'),
        # Subjects
        ('A realistic', 'Una imagen realista de'),
        ('photograph of', 'fotografía de'),
        ('portrait of', 'retrato de'),
        ('woman wearing', 'mujer con'),
        ('man wearing', 'hombre con'),
        ('French bulldog', 'bulldog francés'),
        ('black-coated', 'de pelaje negro'),
        # Nature & objects
        ('autumn hiking theme', 'temática de senderismo de otoño'),
        ('objects', 'objetos'),
        ('background', 'fondo'),
        ('no text', 'sin texto'),
        ('no watermark', 'sin marca de agua'),
    ]

    translated = prompt
    for eng, esp in replacements:
        pattern = re.compile(re.escape(eng), re.IGNORECASE)
        translated = pattern.sub(esp, translated)

    if translated == prompt:
        return f"[Traducción no disponible — Prompt original: {prompt[:200]}]"

    return translated

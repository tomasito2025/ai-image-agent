from .openai_provider import OpenAIVisionProvider
from .mock_provider import MockVisionProvider
from .kimi_provider import KimiVisionProvider
from .cascade_provider import CascadeVisionProvider
import os

def create_vision_provider(config):
    """Create a vision provider. Supports config keys in either UPPER_SNAKE or lower snake.
    """
    name = getattr(config, 'VISION_PROVIDER', None) or getattr(config, 'vision_provider', '')
    name = (name or '').lower().strip()
    if name in ('', 'none'):
        return None

    if name in ('openai', 'bluesminds', 'openai-compatible'):
        api_key = getattr(config, 'VISION_API_KEY', None) or getattr(config, 'vision_api_key', None)
        model = getattr(config, 'VISION_MODEL', None) or getattr(config, 'vision_model', None)
        timeout = getattr(config, 'VISION_TIMEOUT', None) or getattr(config, 'vision_timeout', 15.0)
        base_url = getattr(config, 'VISION_BASE_URL', None) or getattr(config, 'vision_base_url', None)
        max_tokens = getattr(config, 'VISION_MAX_TOKENS', None) or getattr(config, 'vision_max_tokens', 512)
        return OpenAIVisionProvider(api_key, model or None, timeout, base_url=base_url, max_tokens=max_tokens)
        
    if name == 'kimi':
        api_key = getattr(config, 'KIMI_API_KEY', None) or getattr(config, 'kimi_api_key', None) or os.getenv('KIMI_API_KEY')
        model = getattr(config, 'KIMI_MODEL', None) or getattr(config, 'kimi_model', None) or os.getenv('KIMI_MODEL', 'moonshot-v1-32k-vision-preview')
        timeout = getattr(config, 'VISION_TIMEOUT', None) or getattr(config, 'vision_timeout', 60.0)
        base_url = getattr(config, 'KIMI_BASE_URL', None) or getattr(config, 'kimi_base_url', None) or os.getenv('KIMI_BASE_URL', 'https://api.tokenrouter.com/v1')
        max_tokens = getattr(config, 'VISION_MAX_TOKENS', None) or getattr(config, 'vision_max_tokens', 1024)
        return KimiVisionProvider(api_key, model, timeout, base_url=base_url, max_tokens=max_tokens)

    if name == 'cascade':
        api_key    = os.getenv('QWEN_API_KEY') or os.getenv('VISION_API_KEY', '')
        base_url   = os.getenv('QWEN_BASE_URL') or os.getenv('VISION_BASE_URL', 'https://api.bluesminds.com/v1')
        fast_model = os.getenv('QWEN_FAST_MODEL') or os.getenv('VISION_MODEL', 'meta/llama-3.2-11b-vision-instruct')
        plus_model = os.getenv('QWEN_PLUS_MODEL') or os.getenv('VISION_MODEL', 'meta/llama-3.2-11b-vision-instruct')
        timeout    = float(os.getenv('VISION_TIMEOUT', '120'))
        max_tokens = int(os.getenv('VISION_MAX_TOKENS', '2048'))
        threshold  = float(os.getenv('CASCADE_CONFIDENCE_THRESHOLD', '0.85'))
        return CascadeVisionProvider(
            api_key=api_key,
            base_url=base_url,
            fast_model=fast_model,
            plus_model=plus_model,
            timeout=timeout,
            max_tokens=max_tokens,
            confidence_threshold=threshold,
        )

    return MockVisionProvider()


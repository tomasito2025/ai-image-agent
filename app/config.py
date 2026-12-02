import os
from dataclasses import dataclass
from pathlib import Path

def _load_env_file(path='.env'):
    env_path=Path(path)
    if not env_path.is_file(): return
    for raw in env_path.read_text(encoding='utf-8-sig').splitlines():
        line=raw.strip()
        if not line or line.startswith('#') or '=' not in line: continue
        name,value=line.split('=',1)
        os.environ.setdefault(name.strip(),value.strip().strip(chr(34)).strip(chr(39)))

_load_env_file()

def _float(name, default):
    try: return float(os.getenv(name, default))
    except ValueError: return float(default)
def _bool(name, default): return os.getenv(name, str(default)).strip().lower() in ('1', 'true', 'yes', 'on')
def _int(name, default):
    try: return int(os.getenv(name, default))
    except ValueError: return int(default)

@dataclass(frozen=True)
class Config:
    app_environment: str = os.getenv("APP_ENV", "production").strip().lower()
    diagnostics_enabled: bool = _bool("DIAGNOSTICS_ENABLED", False)
    diagnostic_captures_enabled: bool = _bool("DIAGNOSTIC_CAPTURES_ENABLED", False)
    browser_cdp_mode: bool = _bool("BROWSER_CDP_MODE", False)
    browser_cdp_url: str = os.getenv("BROWSER_CDP_URL", "http://127.0.0.1:9222").strip()
    browser_cdp_page_pattern: str = os.getenv("BROWSER_CDP_PAGE_PATTERN", "mindrift.toloka.ai").strip()
    browser_channel: str = os.getenv("BROWSER_CHANNEL", "chromium").strip().lower()
    browser_headless: bool = _bool("BROWSER_HEADLESS", False)
    browser_context_mode: str = os.getenv("BROWSER_CONTEXT_MODE", "isolated").strip().lower()
    browser_profile_dir: str = os.getenv("BROWSER_PROFILE_DIR", ".browser-profile")
    fast_mode: bool = _bool("FAST_MODE", True)
    task_deadline_seconds: float = _float("TASK_DEADLINE_SECONDS", 15)
    task_poll_interval: float = _float("TASK_POLL_INTERVAL", .1)  # Legacy; event-driven waits ignore it.
    page_load_timeout: int = _int("PAGE_LOAD_TIMEOUT", 8000)
    dom_timeout: int = _int("DOM_TIMEOUT", 1500)
    max_retries: int = _int("MAX_RETRIES", 2)
    max_consecutive_errors: int = _int("MAX_CONSECUTIVE_ERRORS", 5)
    health_check_interval: float = _float("HEALTH_CHECK_INTERVAL", 2)
    max_seen_tasks: int = _int("MAX_SEEN_TASKS", 100)
    embedded_timeout: float = _float('EMBEDDED_TIMEOUT', 12)
    embedded_poll_interval: float = _float('EMBEDDED_POLL_INTERVAL', .1)  # Legacy compatibility.
    external_timeout: float = _float('EXTERNAL_TIMEOUT', 12)
    external_poll_interval: float = _float('EXTERNAL_POLL_INTERVAL', .1)  # Legacy compatibility.
    external_platform_detection_retries: int = _int('EXTERNAL_PLATFORM_DETECTION_RETRIES', 3)
    external_detection_timeout_ms: int = _int('EXTERNAL_DETECTION_TIMEOUT_MS', 8000)
    vision_provider: str = os.getenv('VISION_PROVIDER', 'none').strip()
    vision_api_key: str = os.getenv('VISION_API_KEY', os.getenv('OPENAI_API_KEY', '')).strip()
    vision_base_url: str = os.getenv('VISION_BASE_URL', os.getenv('OPENAI_BASE_URL', 'https://api.openai.com/v1')).strip().rstrip('/')
    vision_model: str = os.getenv('VISION_MODEL', 'nvidia/llama-3.1-nemotron-nano-vl-8b-v1').strip()
    vision_timeout: float = _float('VISION_TIMEOUT', 15)
    vision_max_image_size: int = _int('VISION_MAX_IMAGE_SIZE', 1536)
    vision_max_parallel_images: int = _int('VISION_MAX_PARALLEL_IMAGES', 2)
    vision_max_tokens: int = _int('VISION_MAX_TOKENS', 512)
    vision_min_confidence: float = _float('VISION_MIN_CONFIDENCE', 0.7)
    auto_submit: bool = _bool('AUTO_SUBMIT', False)




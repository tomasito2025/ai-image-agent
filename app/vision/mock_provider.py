import time
from .provider import VisionProvider
from .models import VisionResult
from .logger import structured_logger


class MockVisionProvider(VisionProvider):
    requires_prepared_images=False

    def __init__(self, answer=None, confidence=0, reasoning='Mock provider'):
        self.answer = answer
        self.confidence = confidence
        self.reasoning = reasoning

    async def analyze_task(self, prompt, specifications, image_1, image_2):
        start = time.perf_counter()
        processing_ms = (time.perf_counter() - start) * 1000
        try:
            structured_logger.log_decision(
                model='mock', provider='mock', parsed=None, raw_text=None,
                suggested=str(self.answer), confidence=float(self.confidence), processing_time_ms=processing_ms
            )
        except Exception:
            pass
        return VisionResult(self.answer, self.confidence, self.reasoning, processing_ms)


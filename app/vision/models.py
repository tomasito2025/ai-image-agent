from dataclasses import dataclass, field
from typing import Any, Dict

@dataclass
class VisionResult:
    suggested_answer: str | None
    confidence: float
    reasoning: str
    processing_time_ms: float
    raw_data: Dict[str, Any] = field(default_factory=dict)

    def confidence_level(self): 
        return 'HIGH' if self.confidence >= 0.9 else ('MEDIUM' if self.confidence >= 0.7 else 'LOW')

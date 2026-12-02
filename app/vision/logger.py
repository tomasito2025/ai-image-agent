"""
logger.py
Structured Logging System for AI Image Evaluator.
"""
import json
import logging
from pathlib import Path
import time
from typing import Any, Dict

log = logging.getLogger('agent')

class StructuredLogger:
    def __init__(self, log_dir: str = "logs"):
        self.log_dir = Path(log_dir)
        self.log_dir.mkdir(parents=True, exist_ok=True)
        self.jsonl_file = self.log_dir / "evaluator_events.jsonl"
        self.decisions_file = self.log_dir / "decisions.jsonl"

    def _write_event(self, event_type: str, data: Dict[str, Any]):
        payload = {
            "timestamp": time.time(),
            "event_type": event_type,
            **data
        }
        try:
            with open(self.jsonl_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(payload, ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning("StructuredLogger failed to write event: %s", e)

    def log_vision_input(self, task_id: str, image_count: int, model: str):
        log.info("[VISION_INPUT] task_id=%s images=%d model=%s", task_id, image_count, model)
        self._write_event("VISION_INPUT", {"task_id": task_id, "image_count": image_count, "model": model})

    def log_prompt_extraction(self, task_id: str, original: str, translated: str):
        log.info("[PROMPT_EXTRACTION] task_id=%s len_orig=%d len_trans=%d", task_id, len(original), len(translated))
        self._write_event("PROMPT_EXTRACTION", {
            "task_id": task_id,
            "original_preview": original[:100],
            "translated_preview": translated[:100]
        })

    def log_image_detection(self, task_id: str, image_num: int, detected: bool, details: Dict[str, Any]):
        log.info("[IMAGE_DETECTION] task_id=%s img_num=%d detected=%s", task_id, image_num, detected)
        self._write_event("IMAGE_DETECTION", {
            "task_id": task_id,
            "image_num": image_num,
            "detected": detected,
            "details": details
        })

    def log_validation_error(self, task_id: str, error_type: str, details: str):
        log.error("[VALIDATION_ERROR] task_id=%s error_type=%s details=%s", task_id, error_type, details)
        self._write_event("VALIDATION_ERROR", {
            "task_id": task_id,
            "error_type": error_type,
            "details": details
        })

    def log_evaluation_output(self, task_id: str, winner: str, confidence: float, score: float):
        log.info("[EVALUATION_OUTPUT] task_id=%s winner=%s confidence=%.2f score=%.1f", task_id, winner, confidence, score)
        self._write_event("EVALUATION_OUTPUT", {
            "task_id": task_id,
            "winner": winner,
            "confidence": confidence,
            "score": score
        })

    def log_decision(self, *, task_id: str | None = None, model: str | None = None,
                     provider: str | None = None, parsed: dict | None = None,
                     raw_text: str | None = None, suggested: str | None = None,
                     confidence: float | None = None, processing_time_ms: float | None = None,
                     extra: dict | None = None):
        """Log a single decision record to `logs/decisions.jsonl` for offline analysis.

        All fields are optional and will be recorded as provided. `raw_text` will be
        truncated to 2000 characters to avoid extremely large lines.
        """
        rec = {
            "timestamp": time.time(),
            "task_id": task_id,
            "model": model,
            "provider": provider,
            "suggested": suggested,
            "confidence": confidence,
            "processing_time_ms": processing_time_ms,
            "parsed_preview": None,
            "raw_text_preview": None,
        }
        try:
            if parsed is not None:
                # Keep a small preview of parsed JSON to help debugging.
                rec["parsed_preview"] = {k: parsed.get(k) for k in ("answer", "confidence") if isinstance(parsed, dict)}
        except Exception:
            rec["parsed_preview"] = None
        try:
            if raw_text:
                rec["raw_text_preview"] = raw_text[:2000]
        except Exception:
            rec["raw_text_preview"] = None
        if extra:
            rec["extra"] = extra
        try:
            with open(self.decisions_file, "a", encoding="utf-8") as f:
                f.write(json.dumps(rec, ensure_ascii=False) + "\n")
        except Exception as e:
            log.warning("StructuredLogger failed to write decision: %s", e)

# Global singleton
structured_logger = StructuredLogger()

"""
human_decisions.py
Records and analyzes human decisions vs AI recommendations.
Tracks Agreement %, False Positives %, False Negatives %, and Common Failures.
"""
from __future__ import annotations
import json
import logging
import os
from datetime import datetime

log = logging.getLogger('agent')

DECISIONS_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'human_decisions.json')


def _load_records() -> dict:
    try:
        if os.path.exists(DECISIONS_FILE):
            with open(DECISIONS_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {"records": [], "metrics": {}}


def _save_records(data: dict):
    try:
        with open(DECISIONS_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log.warning('[HUMAN_DECISION] Failed to save decision records: %s', e)


def record_human_decision(prompt: str, ai_recommendation: str, ai_confidence: float,
                          human_decision: str, why_breakdown: str = "", feedback_text: str = ""):
    """
    Record a decision entry comparing AI recommendation vs Human choice.
    """
    data = _load_records()
    records = data.setdefault("records", [])

    agreement = (ai_recommendation == human_decision)
    entry = {
        "timestamp": datetime.now().isoformat(),
        "prompt": prompt[:200],
        "ai_recommendation": ai_recommendation,
        "ai_confidence": ai_confidence,
        "human_decision": human_decision,
        "agreement": agreement,
        "override_reason": "Human override" if not agreement else "Agreed",
        "why_breakdown": why_breakdown[:300],
        "feedback_text": feedback_text[:300]
    }
    records.append(entry)

    # Re-calculate metrics
    total = len(records)
    agreements = sum(1 for r in records if r.get("agreement", False))
    disagreements = total - agreements

    accuracy = (agreements / total * 100.0) if total > 0 else 100.0

    data["metrics"] = {
        "total_evaluated": total,
        "human_agreements": agreements,
        "human_overrides": disagreements,
        "ai_accuracy_pct": round(accuracy, 1),
        "last_updated": datetime.now().isoformat()
    }

    _save_records(data)
    log.info('[HUMAN_DECISION] Recorded choice. AI: %s (%.0f%%) | Human: %s | Agreement: %s',
             ai_recommendation, ai_confidence * 100, human_decision, agreement)


def get_decision_summary() -> dict:
    """Returns current decision metrics summary."""
    data = _load_records()
    return data.get("metrics", {
        "total_evaluated": 0,
        "human_agreements": 0,
        "human_overrides": 0,
        "ai_accuracy_pct": 100.0
    })

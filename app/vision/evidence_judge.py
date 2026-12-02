"""
evidence_judge.py
Evidence-based judge: requirements -> evidence -> comparison -> decision.

The four stages follow the JSON schemas in vlm_judge/schemas/:

  1. compile_requirements  (deterministic)  : prompt -> list of verifiable req_N
  2. evidence per image    (VLM, per-image) : req_N -> status (true/false/uncertain)
  3. compare_evidence      (deterministic)  : A vs B matrix + critical violations
  4. decide                (deterministic)  : choice A/B + confidence + margin

Grounding each decision on per-requirement evidence avoids the "which one just
looks better" drift and the 50/50 ties that a weak VLM produces when asked to
emit a single global recommendation.
"""
from __future__ import annotations

import logging

from .decomposer import decompose_prompt

log = logging.getLogger('agent')

_PRIORITY_WEIGHT = {'critical': 1.0, 'major': 0.7, 'minor': 0.4, 'aesthetic': 0.2}
_STATUS_VALUE = {'true': 1.0, 'uncertain': 0.5, 'false': 0.0}


def _norm_status(s):
    s = str(s or '').strip().lower()
    if s in ('true', 'si', 'yes', 'sí', 'verdadero', '1'):
        return 'true'
    if s in ('false', 'no', 'falso', '0'):
        return 'false'
    return 'uncertain'


def compile_requirements(prompt: str, specifications: list[str] | None = None) -> dict:
    """Deterministic stage 1: turn a prompt into a list of verifiable req_N."""
    reqs = decompose_prompt(prompt, specifications)
    requirements = []

    def add(req_type, description, critical=False, priority='major'):
        idx = len(requirements) + 1
        requirements.append({
            'id': f'req_{idx}',
            'type': req_type,
            'description': description,
            'critical': critical,
            'priority': priority,
            'weight': _PRIORITY_WEIGHT.get(priority, 0.5),
        })
        return requirements[-1]

    # 1. Core subject: the main subject/scene of the prompt must be present.
    add('subject',
        'El sujeto/escena principal descrito en el prompt está presente y coincide',
        critical=True, priority='critical')

    # 2. Concrete attributes (colors, task specifications) extracted from the prompt.
    for mh in reqs.must_haves:
        add('attribute', mh, critical=False, priority='major')

    # 3. Style requirements.
    for ss in reqs.style_specs:
        add('style', ss, critical=False, priority='aesthetic')
    if reqs.dimension_format and reqs.dimension_format != 'any':
        add('style', f'Formato {reqs.dimension_format}', critical=False, priority='major')

    # 4. Negative constraints (hard gates).
    for mnh in reqs.must_not_haves:
        add('negative_constraint', mnh, critical=True, priority='critical')

    return {'prompt_raw': prompt, 'requirements': requirements}


def build_evidence_payload(model: str, prompt: str, requirements: list[dict],
                           image_url: str, max_tokens: int = 512) -> dict:
    """VLM payload for ONE image: verify each requirement against the image."""
    req_lines = [
        f"- {r['id']}: {r['description']} (critico={bool(r.get('critical'))})"
        for r in requirements
    ]
    user_text = (
        "Eres un verificador visual. Te doy UNA imagen y una lista de requisitos.\n"
        "Para cada requisito indica si la imagen lo CUMPLE.\n\n"
        f"PROMPT ORIGINAL: {prompt}\n\n"
        f"REQUISITOS:\n" + "\n".join(req_lines) + "\n\n"
        "Responde UNICAMENTE con JSON (sin markdown, sin texto extra):\n"
        '{"entries": [{"requirement_id": "req_1", "status": "true", "evidence": "breve", "confidence": 0.9}]}\n'
        "- status: 'true'=la imagen CUMPLE el requisito, 'false'=lo VIOLA, 'uncertain'=no se puede determinar.\n"
        "- Incluye EXACTAMENTE una entrada por requisito, en el mismo orden."
    )
    content = [
        {'type': 'text', 'text': user_text},
        {'type': 'image_url', 'image_url': {'url': image_url}},
    ]
    return {
        'model': model,
        'messages': [{'role': 'user', 'content': content}],
        'max_tokens': max_tokens,
        'temperature': 0.0,
    }


def _to_entries(parsed: dict, requirements: list[dict]) -> list[dict]:
    """Normalize a parsed evidence response into ordered entries keyed by req id."""
    raw = parsed.get('entries') if isinstance(parsed, dict) else None
    if not isinstance(raw, list):
        raw = []
    by_id = {}
    for e in raw:
        if not isinstance(e, dict):
            continue
        rid = str(e.get('requirement_id', '')).strip()
        if not rid:
            continue
        by_id[rid] = e
    entries = []
    for r in requirements:
        e = by_id.get(r['id'], {})
        try:
            conf = float(e.get('confidence', 0.7))
        except (TypeError, ValueError):
            conf = 0.7
        entries.append({
            'requirement_id': r['id'],
            'status': _norm_status(e.get('status')),
            'evidence': str(e.get('evidence', '')),
            'confidence': max(0.0, min(1.0, conf)),
        })
    return entries


def compare_evidence(evidence_a: dict, evidence_b: dict,
                     requirements: list[dict]) -> dict:
    """Deterministic stage 3: build the A/B matrix and critical violations."""
    entries_a = {e['requirement_id']: e for e in evidence_a.get('entries', [])}
    entries_b = {e['requirement_id']: e for e in evidence_b.get('entries', [])}

    critical_violations_a = []
    critical_violations_b = []
    matrix = []
    advantages_a = []
    advantages_b = []

    for r in requirements:
        rid = r['id']
        ea = entries_a.get(rid, {})
        eb = entries_b.get(rid, {})
        a_status = _norm_status(ea.get('status'))
        b_status = _norm_status(eb.get('status'))
        matrix.append({'requirement_id': rid, 'a_status': a_status, 'b_status': b_status})

        if r.get('critical'):
            if a_status == 'false':
                critical_violations_a.append(rid)
            if b_status == 'false':
                critical_violations_b.append(rid)

        # Advantage: A strictly beats B on this requirement.
        if _STATUS_VALUE[a_status] > _STATUS_VALUE[b_status]:
            advantages_a.append(f'{rid}: {r["description"]}')
        elif _STATUS_VALUE[b_status] > _STATUS_VALUE[a_status]:
            advantages_b.append(f'{rid}: {r["description"]}')

    return {
        'evidence_a': evidence_a,
        'evidence_b': evidence_b,
        'critical_violations_a': critical_violations_a,
        'critical_violations_b': critical_violations_b,
        'advantages_a': advantages_a,
        'advantages_b': advantages_b,
        'matrix': matrix,
    }


def decide(comparison: dict, requirements: list[dict]) -> dict:
    """Deterministic stage 4: choose A/B from the comparison matrix."""
    matrix = comparison.get('matrix', [])
    rows = {row['requirement_id']: row for row in matrix}

    crit_a = len(comparison.get('critical_violations_a', []))
    crit_b = len(comparison.get('critical_violations_b', []))

    # Weighted score from per-requirement statuses.
    score_a = 0.0
    score_b = 0.0
    total_weight = 0.0
    for r in requirements:
        rid = r['id']
        row = rows.get(rid, {})
        w = float(r.get('weight') or _PRIORITY_WEIGHT.get(r.get('priority', 'major'), 0.5))
        a_status = _norm_status(row.get('a_status'))
        b_status = _norm_status(row.get('b_status'))
        score_a += w * _STATUS_VALUE[a_status]
        score_b += w * _STATUS_VALUE[b_status]
        total_weight += w

    # Accumulate the model's own per-entry evidence confidence.
    ea_by = {e['requirement_id']: e for e in (comparison.get('evidence_a') or {}).get('entries', [])}
    eb_by = {e['requirement_id']: e for e in (comparison.get('evidence_b') or {}).get('entries', [])}
    conf_sum_a = conf_sum_b = 0.0
    n_a = n_b = 0
    for r in requirements:
        rid = r['id']
        try:
            conf_sum_a += float(ea_by.get(rid, {}).get('confidence', 0.7))
            n_a += 1
        except (TypeError, ValueError):
            pass
        try:
            conf_sum_b += float(eb_by.get(rid, {}).get('confidence', 0.7))
            n_b += 1
        except (TypeError, ValueError):
            pass

    if crit_a != crit_b:
        winner = 'A' if crit_a < crit_b else 'B'
        confidence = 0.85 + min(0.15, 0.05 * abs(crit_a - crit_b))
        ambiguous = False
        reason = (
            f'La imagen {winner} tiene menos violaciones críticas '
            f'({crit_a if winner == "A" else crit_b} vs {crit_b if winner == "A" else crit_a}).'
        )
    else:
        margin = abs(score_a - score_b) / total_weight if total_weight else 0.0
        if score_a > score_b:
            winner = 'A'
        elif score_b > score_a:
            winner = 'B'
        else:
            # Exact tie: deterministic hash of the prompt for stability.
            import hashlib
            key = (comparison.get('evidence_a') or {}).get('image_id', 'A')
            h = hashlib.sha256(key.encode('utf-8'))
            winner = 'A' if int(h.hexdigest(), 16) % 2 == 0 else 'B'
        ambiguous = margin < 0.05
        confidence = 0.55 + min(0.40, margin * 5.0)
        reason = (
            f'Score A={score_a:.2f} vs B={score_b:.2f} '
            f'(margin={margin:.3f}). Ventajas A: {len(comparison.get("advantages_a", []))}, '
            f'B: {len(comparison.get("advantages_b", []))}.'
        )

    # Blend in the model's own evidence confidence when available.
    avg_a = conf_sum_a / n_a if n_a else 0.7
    avg_b = conf_sum_b / n_b if n_b else 0.7
    evidence_conf = (avg_a + avg_b) / 2.0
    confidence = max(0.0, min(1.0, 0.7 * confidence + 0.3 * evidence_conf))
    if ambiguous:
        # Ambiguous comparisons must never look certain.
        confidence = min(confidence, 0.55)

    return {
        'choice': winner,
        'confidence': round(confidence, 3),
        'margin': round(abs(score_a - score_b) / total_weight if total_weight else 0.0, 3),
        'critical_violations_a': crit_a,
        'critical_violations_b': crit_b,
        'reasoning': reason,
        'ambiguous': ambiguous,
    }


def decision_to_vision_result(decision: dict, processing_time_ms: float,
                              comparison: dict, requirements: dict):
    """Map an evidence decision (A/B) into a VisionResult (1/2)."""
    from .models import VisionResult
    answer = '1' if decision['choice'] == 'A' else '2'
    return VisionResult(
        suggested_answer=answer,
        confidence=decision['confidence'],
        reasoning=decision['reasoning'],
        processing_time_ms=processing_time_ms,
        raw_data={
            'evidence_decision': decision,
            'comparison': comparison,
            'requirements': requirements,
        },
    )

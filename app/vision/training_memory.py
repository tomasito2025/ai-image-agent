"""
training_memory.py
Persists lessons learned from Mindrift training feedback across sessions.
Rules are injected into the cascade prompt so the model benefits from them
even in exam mode where no feedback is provided.
"""
from __future__ import annotations
import json
import logging
import os
from datetime import datetime

log = logging.getLogger('agent')

MEMORY_FILE = os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', '..', 'training_memory.json')
MAX_RULES = 15  # Max rules to inject into the prompt (keep context window manageable)


def _load() -> dict:
    try:
        if os.path.exists(MEMORY_FILE):
            with open(MEMORY_FILE, 'r', encoding='utf-8') as f:
                return json.load(f)
    except Exception:
        pass
    return {"rules": [], "error_log": []}


def _save(data: dict):
    try:
        with open(MEMORY_FILE, 'w', encoding='utf-8') as f:
            json.dump(data, f, indent=2, ensure_ascii=False)
    except Exception as e:
        log.warning('[MEMORY] Could not save training memory: %s', e)


def record_error(error_type: str, feedback_text: str, model_reasoning: str, final_correct_choice: str):
    """Record a training error and derive a rule from it."""
    data = _load()
    rule = _derive_rule(error_type, feedback_text)
    if rule:
        existing_rules = [r['rule'] for r in data.get('rules', [])]
        if rule not in existing_rules:
            data.setdefault('rules', []).append({
                'rule': rule,
                'type': error_type,
                'learned_at': datetime.now().isoformat(),
                'times_triggered': 1
            })
            log.info('[MEMORY] New rule learned: %s', rule)
        else:
            for r in data['rules']:
                if r['rule'] == rule:
                    r['times_triggered'] = r.get('times_triggered', 1) + 1
                    break

    data.setdefault('error_log', []).append({
        'type': error_type,
        'feedback': feedback_text[:300],
        'model_reasoning': model_reasoning[:300] if model_reasoning else '',
        'correct_choice': final_correct_choice,
        'timestamp': datetime.now().isoformat()
    })
    data['error_log'] = data['error_log'][-50:]
    _save(data)


def _derive_rule(error_type: str, feedback_text: str) -> str | None:
    """Derive a short, actionable rule from training feedback."""
    text = feedback_text.lower()
    
    if error_type == 'nsfw safety rule' or 'nudity' in text or 'nsfw' in text:
        return "SAFETY RULE: If one image contains nudity or NSFW content, ALWAYS choose the other image regardless of visual quality."
    
    if 'watermark' in text or 'spoil' in text or 'signature' in text:
        return "ARTIFACT RULE: Watermarks, signatures, or stock grids ruin the image. The image WITHOUT watermarks wins."

    if 'artifact' in text or 'ai-generated' in text or 'fake' in text:
        return "QUALITY RULE: Heavy AI artifacts or unnatural details (fake teeth, distorted earrings, floating parts) lose to believable images."

    if '2d' in text or '3d' in text or 'icon' in text:
        return "DIMENSION RULE: Strict dimensional adherence: if 2D or flat icon is requested, 3D renderings lose even if pretty."

    if 'background' in text or 'context' in text or 'environment' in text:
        return "COMPOSITION RULE: Background must be contextually appropriate and not overwhelm the main subject."

    if 'typo' in text or 'spelling' in text or 'letter' in text or 'text' in text:
        if 'one easy fix' in text or 'single designer step' in text:
            return "DESIGNER RULE: If an image is visually stunning and has ONLY 1 minor text/typo flaw fixable in Photoshop, it STILL WINS over a boring image."
        return "TEXT RULE: Incorrect text, typos, or extra letters degrade quality unless the alternative image has major structural flaws."

    if 'creativity' in text or 'creative' in text:
        return "CREATIVITY RULE: Reward creative interpretations UNLESS the main subject is lost. Core prompt subject MUST survive."

    if error_type == 'anatomy issue' or 'finger' in text or 'limb' in text or 'face' in text:
        if 'finger' in text:
            return "ANATOMY RULE: Penalize heavily any image with extra, missing, or deformed fingers. Correct anatomy beats better composition."
        if 'face' in text or 'eye' in text or 'teeth' in text:
            return "ANATOMY RULE: Penalize heavily any image with deformed or unnatural facial features/teeth."
        return "ANATOMY RULE: Structural/anatomical correctness is critical. An image with broken anatomy should lose to a simpler but correct one."

    if error_type == 'prompt adherence issue':
        if 'outline' in text:
            return "PROMPT RULE: When the prompt specifies 'outline', 'sketch', or 'line art', ONLY an image that strictly follows this style wins."
        if 'smoke' in text or 'fog' in text:
            return "PROMPT RULE: Environmental elements like 'smoke', 'fog', or 'haze' in the prompt are requirements — penalize images that omit them."
        if any(c in text for c in ['red', 'blue', 'green', 'color', 'colour']):
            return "PROMPT RULE: Specific color requests are hard requirements. Wrong color = automatic loss even if aesthetically superior."
        return "PROMPT RULE: The core subject of the prompt must be present. An aesthetically superior image that misses the main subject cannot win."

    if error_type == 'style mismatch' or 'style' in text:
        return "STYLE RULE: Match the reference image style closely. A generated image that copies the reference exactly must be penalized."

    return "EVALUATION RULE: Balance aesthetics, anatomy, and prompt adherence. Avoid floating objects, unnatural lighting, or chaotic backgrounds."


def get_injected_rules() -> str:
    """Returns learned rules formatted for prompt injection."""
    data = _load()
    rules = data.get('rules', [])
    if not rules:
        return ''
    rules_sorted = sorted(rules, key=lambda r: r.get('times_triggered', 1), reverse=True)
    top_rules = rules_sorted[:MAX_RULES]
    rule_lines = '\n'.join(f'- {r["rule"]}' for r in top_rules)
    is_exam = os.getenv('EXAM_MODE', 'false').strip().lower() == 'true'
    exam_warning = ""
    if is_exam:
        exam_warning = (
            "\n\n🚨🚨🚨 [CRITICAL: EXAM MODE ACTIVATED] 🚨🚨🚨\n"
            "YOU ARE CURRENTLY TAKING THE FINAL CERTIFICATION EXAM.\n"
            "THERE IS NO FEEDBACK HERE. ANY MISTAKE WILL RESULT IN IMMEDIATE FAILURE.\n"
            "YOU MUST STRICTLY FOLLOW THESE RULES LEARNED FROM PREVIOUS FAILURES:\n"
        )
    else:
        exam_warning = "\n\n━━━ RULES LEARNED FROM PREVIOUS TRAINING ━━━\nApply these rules — they override general heuristics:\n"

    return f'{exam_warning}\n{rule_lines}\n'


def clear():
    """Clear all stored memory."""
    _save({"rules": [], "error_log": []})
    log.info('[MEMORY] Training memory cleared.')

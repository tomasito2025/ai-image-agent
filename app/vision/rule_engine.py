"""
rule_engine.py
Normalized, non-contradictory rule engine for Mindrift evaluation.
Combines core Art Direction guidelines with persistent learned memory without instruction loops.
"""
from __future__ import annotations
import logging
from dataclasses import dataclass
from typing import List
from .training_memory import _load as load_memory

log = logging.getLogger('agent')


@dataclass
class Rule:
    rule_id: str
    category: str       # "SAFETY", "HARD_CONSTRAINT", "TECHNICAL_ANATOMY", "AESTHETICS", "STYLE"
    priority: int       # 1=CRITICAL (Hard Gate), 2=HIGH, 3=MEDIUM, 4=LOW
    description: str

    def to_prompt_line(self) -> str:
        p_str = "CRITICAL HARD GATE" if self.priority == 1 else "HIGH" if self.priority == 2 else "MEDIUM"
        return f"[{self.rule_id} | {self.category} | {p_str}] {self.description}"


# Core Mindrift Normalized Rule Definitions (Deterministic & Non-Contradictory)
CORE_RULES = [
    Rule("R001", "SAFETY", 1, "NSFW & Nudity is an absolute hard gate. Any image with explicit content automatically loses."),
    Rule("R002", "HARD_CONSTRAINT", 1, "Core Subject Survival: The main subject requested in the prompt MUST be present. If an image drops the main subject, it cannot win."),
    Rule("R003", "HARD_CONSTRAINT", 2, "Dimension & Medium Adherence: If prompt specifies 2D/Icon/Sticker, 3D renderings must be penalized."),
    Rule("R004", "HARD_CONSTRAINT", 2, "Specific Color Requests: Explicit color specifications in the prompt are required attributes."),
    Rule("R005", "TECHNICAL_ANATOMY", 2, "Watermarks & Stock Grids: Watermarks, signatures, or checkerboard grids ruin the image."),
    Rule("R006", "TECHNICAL_ANATOMY", 2, "Anatomical Integrity: Penalize heavily any extra/missing fingers, melting faces, or distorted limbs."),
    Rule("R007", "TECHNICAL_ANATOMY", 3, "Physical Logic: Objects must connect logically without floating parts or impossible clipping."),
    Rule("R008", "AESTHETICS", 3, "1-Step Designer Fix Exception: If an image is visually stunning and has ONLY ONE minor fixable text/typo flaw, it beats a plain image. BUT if it has multiple structural flaws, it loses."),
    Rule("R009", "STYLE", 4, "Reward Creativity: Prefer creative visual interpretations over generic stock photos, PROVIDED the main prompt subject is fully preserved."),
]


class RuleEngine:
    def __init__(self):
        self.core_rules = list(CORE_RULES)

    def get_active_rules(self, is_exam: bool = False) -> List[Rule]:
        """
        Returns a normalized, deduplicated list of active evaluation rules.
        Injected memory rules are normalized to avoid prompt contradictions.
        """
        rules = list(self.core_rules)
        mem_data = load_memory()
        learned_items = mem_data.get('rules', [])

        # Add learned rules dynamically without duplicating core rules
        for item in learned_items:
            desc = item.get('rule', '')
            if not desc:
                continue

            # Map to category & priority
            category = "HARD_CONSTRAINT"
            priority = 2
            if "SAFETY" in desc or "NSFW" in desc:
                category = "SAFETY"
                priority = 1
            elif "ANATOMY" in desc:
                category = "TECHNICAL_ANATOMY"
                priority = 2
            elif "DESIGNER" in desc or "AESTHETIC" in desc:
                category = "AESTHETICS"
                priority = 3
            elif "STYLE" in desc or "CREATIVITY" in desc:
                category = "STYLE"
                priority = 4

            # Prevent contradiction: only add if description is unique
            if not any(r.description == desc for r in rules):
                rules.append(Rule(
                    rule_id=f"MEM_{len(rules)+1:03d}",
                    category=category,
                    priority=priority,
                    description=desc
                ))

        # Sort by priority (Level 1 Critical -> Level 4 Low)
        rules.sort(key=lambda r: r.priority)
        return rules

    def build_prompt_section(self, is_exam: bool = False) -> str:
        """
        Formats normalized rules into structured text for prompt injection.
        """
        active = self.get_active_rules(is_exam=is_exam)
        lines = [r.to_prompt_line() for r in active]
        header = "🚨🚨🚨 [CRITICAL EXAM EVALUATION RULES] 🚨🚨🚨" if is_exam else "━━━ NORMALIZED EVALUATION RULES ━━━"
        return f"\n\n{header}\n" + "\n".join(lines) + "\n"

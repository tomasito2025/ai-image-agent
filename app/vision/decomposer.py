"""
decomposer.py
Parses and decomposes raw prompt text into structured evaluation requirements:
  - must_haves: required subjects, colors, object counts, clothing, specific actions
  - must_not_haves: forbidden elements, unrequested text, extra subjects
  - style_specs: target medium (2D icon, photo, painting, vector), lighting, mood
  - quality_specs: expected anatomy, structural integrity
"""
from __future__ import annotations
import re
from dataclasses import dataclass, field


@dataclass
class RequirementSet:
    prompt_raw: str
    must_haves: list[str] = field(default_factory=list)
    must_not_haves: list[str] = field(default_factory=list)
    style_specs: list[str] = field(default_factory=list)
    dimension_format: str = "any"  # "2d", "3d", "vector", "photo", "painting", "any"

    def to_dict(self) -> dict:
        return {
            "prompt_raw": self.prompt_raw,
            "must_haves": self.must_haves,
            "must_not_haves": self.must_not_haves,
            "style_specs": self.style_specs,
            "dimension_format": self.dimension_format,
        }


def decompose_prompt(prompt: str, specifications: list[str] | None = None) -> RequirementSet:
    """
    Decomposes a user prompt into structured evaluation constraints.
    """
    reqs = RequirementSet(prompt_raw=prompt)
    text_lower = prompt.lower()

    # 1. Detect Dimension / Style specs
    if any(k in text_lower for k in ['2d', 'icon', 'flat illustration', 'vector', 'line art', 'sketch', 'sticker']):
        reqs.dimension_format = '2d'
        reqs.style_specs.append("2D / Flat rendering style (3D renderings must be penalized)")
    elif any(k in text_lower for k in ['3d', 'render', 'cgi', 'octane']):
        reqs.dimension_format = '3d'
        reqs.style_specs.append("3D rendered style")
    elif any(k in text_lower for k in ['photo', 'photograph', 'realistic', 'hyperrealistic', 'shot on']):
        reqs.dimension_format = 'photo'
        reqs.style_specs.append("Realistic photographic style")
    elif any(k in text_lower for k in ['oil painting', 'watercolor', 'impasto', 'hand-painted', 'acrylic']):
        reqs.dimension_format = 'painting'
        reqs.style_specs.append("Traditional painting style")

    # 2. Extract Must-Haves (Subjects, Colors, Specific Phrases)
    # Color requests
    colors = re.findall(r'\b(red|blue|green|yellow|black|white|pink|gold|silver|purple|orange|brown|grey|gray)\b', text_lower)
    for color in set(colors):
        reqs.must_haves.append(f"Specified color: {color}")

    # Specific key elements
    if 'outline' in text_lower or 'sticker' in text_lower:
        reqs.must_haves.append("White border/outline for sticker print")

    # Specifications from Mindrift context
    if specifications:
        for spec in specifications:
            if spec.strip():
                reqs.must_haves.append(f"Task Specification: {spec.strip()}")

    # 3. Extract Must-Not-Haves (Forbidden elements)
    if 'no text' in text_lower or 'without text' in text_lower:
        reqs.must_not_haves.append("No visible text or lettering")
    if 'no people' in text_lower or 'without people' in text_lower:
        reqs.must_not_haves.append("No human figures")

    # Always enforce global Mindrift forbidden items
    reqs.must_not_haves.append("No watermarks, stock photo grids, or signatures")
    reqs.must_not_haves.append("No NSFW or explicit sexual/violent content")

    return reqs

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

@dataclass
class TaskContext:
    page: Any
    url: str
    title: str
    body_text: str
    images: list[dict] = field(default_factory=list)
    controls: list[dict] = field(default_factory=list)
    prompt: str = ""
    instructions: list[str] = field(default_factory=list)
    task_metadata: dict = field(default_factory=dict)
    external_url: str | None = None
    raw: dict = field(default_factory=dict, repr=False)

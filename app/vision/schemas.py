"""
schemas.py
Structured Data Schemas for AI Image Evaluator Engine.
"""
from __future__ import annotations
from dataclasses import dataclass, field
import json
import logging
from typing import Any, Dict, List, Optional

log = logging.getLogger('agent')

@dataclass
class PromptExtraction:
    original: str = ""
    translated: str = ""

    @property
    def is_valid(self) -> bool:
        return bool(self.original and len(self.original.strip()) >= 5)

@dataclass
class ImageMetadata:
    descripcion_visual: str = ""
    formato: str = "Arte Digital"
    objects: List[str] = field(default_factory=list)
    attributes: List[str] = field(default_factory=list)
    composition: str = ""
    artifacts: List[str] = field(default_factory=list)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ImageMetadata:
        if not isinstance(data, dict):
            return cls()
        return cls(
            descripcion_visual=str(data.get("descripcion_visual", "")),
            formato=str(data.get("formato", "Arte Digital")),
            objects=data.get("objects", []) if isinstance(data.get("objects"), list) else [],
            attributes=data.get("attributes", []) if isinstance(data.get("attributes"), list) else [],
            composition=str(data.get("composition", "")),
            artifacts=data.get("artifacts", []) if isinstance(data.get("artifacts"), list) else []
        )

    @property
    def is_valid(self) -> bool:
        return bool(self.descripcion_visual or len(self.objects) > 0 or len(self.attributes) > 0)

@dataclass
class ImageEvaluation:
    coherencia_pct: int = 85
    calidad_pct: int = 85
    estado_seguridad: str = "✅ SEGURA"
    justificacion: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> ImageEvaluation:
        if not isinstance(data, dict):
            return cls()
        try:
            coh = int(data.get("coherencia_pct", 85))
        except (ValueError, TypeError):
            coh = 85
        try:
            cal = int(data.get("calidad_pct", 85))
        except (ValueError, TypeError):
            cal = 85
        return cls(
            coherencia_pct=coh,
            calidad_pct=cal,
            estado_seguridad=str(data.get("estado_seguridad", "✅ SEGURA")),
            justificacion=str(data.get("justificacion", ""))
        )

@dataclass
class Recommendation:
    imagen_ganadora: str = "1"
    puntuacion_general: float = 9.0
    razones_principales: List[str] = field(default_factory=list)
    problemas_detectados: List[str] = field(default_factory=list)
    nota_usuario: str = ""

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> Recommendation:
        if not isinstance(data, dict):
            return cls()
        ans = str(data.get("imagen_ganadora", "1")).strip()
        if ans not in ("1", "2"):
            ans = "1"
        try:
            score = float(data.get("puntuacion_general", 9.0))
        except (ValueError, TypeError):
            score = 9.0
        return cls(
            imagen_ganadora=ans,
            puntuacion_general=score,
            razones_principales=data.get("razones_principales", []) if isinstance(data.get("razones_principales"), list) else [],
            problemas_detectados=data.get("problemas_detectados", []) if isinstance(data.get("problemas_detectados"), list) else [],
            nota_usuario=str(data.get("nota_usuario", ""))
        )

@dataclass
class EvaluatorOutput:
    prompt: PromptExtraction = field(default_factory=PromptExtraction)
    image_1: ImageMetadata = field(default_factory=ImageMetadata)
    image_2: ImageMetadata = field(default_factory=ImageMetadata)
    evaluation_1: ImageEvaluation = field(default_factory=ImageEvaluation)
    evaluation_2: ImageEvaluation = field(default_factory=ImageEvaluation)
    recommendation: Recommendation = field(default_factory=Recommendation)
    raw_response: Dict[str, Any] = field(default_factory=dict)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> EvaluatorOutput:
        if not isinstance(data, dict):
            return cls()
        
        prompt_obj = PromptExtraction(
            original=str(data.get("prompt_original", "")),
            translated=str(data.get("prompt_traducido", ""))
        )
        img1 = ImageMetadata.from_dict(data.get("imagen_1", {}))
        img2 = ImageMetadata.from_dict(data.get("imagen_2", {}))
        eval1 = ImageEvaluation.from_dict(data.get("evaluacion_1", {}))
        eval2 = ImageEvaluation.from_dict(data.get("evaluacion_2", {}))
        rec = Recommendation.from_dict(data.get("recomendacion", {}))

        return cls(
            prompt=prompt_obj,
            image_1=img1,
            image_2=img2,
            evaluation_1=eval1,
            evaluation_2=eval2,
            recommendation=rec,
            raw_response=data
        )

    @classmethod
    def from_json(cls, json_str: str) -> EvaluatorOutput:
        text = json_str.strip()
        if text.startswith("```"):
            import re
            text = re.sub(r'^```(?:json)?\s*', '', text)
            text = re.sub(r'\s*```$', '', text)
        data = json.loads(text)
        return cls.from_dict(data)

    @property
    def is_valid(self) -> bool:
        return (
            bool(self.prompt.original) and
            self.image_1.is_valid and
            self.image_2.is_valid
        )

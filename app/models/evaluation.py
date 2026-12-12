from datetime import datetime, timezone
from typing import Literal, Optional
from pydantic import BaseModel, ConfigDict, Field, model_validator

PROMPT_LEVELS = ('BASE', 'GUIDED', 'EXPERT')
LEGACY_PROMPT_LEVELS = ('BASE', 'EXPERT')
MODEL_EVALUATOR_TYPES = tuple('MLLM_' + level for level in PROMPT_LEVELS)


class IndexRating(BaseModel):
    model_config = ConfigDict(extra='forbid')
    score: Optional[int] = Field(ge=1, le=5, strict=True)
    is_judgeable: bool = Field(strict=True)
    reason: str = Field(min_length=1, max_length=2000)

    @model_validator(mode='after')
    def consistent_judgment(self):
        if self.is_judgeable != (self.score is not None):
            raise ValueError('Judgeable ratings require a score; unjudgeable ratings require null.')
        return self


class EvaluationOutput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    effective_sidewalk_width: IndexRating
    route_continuity: IndexRating
    physical_obstacles: IndexRating
    surface_quality: IndexRating
    crossing_conditions: IndexRating
    vegetation_greenery: IndexRating
    route_legibility: IndexRating
    vitality_activity: IndexRating
    visual_enclosure: IndexRating
    visual_clutter: IndexRating
    overall_quality: Optional[int] = Field(ge=1, le=5, strict=True)
    visual_evidence_summary: str = Field(min_length=1, max_length=4000)


class EvaluationRecord(EvaluationOutput):
    image_id: str
    evaluator_type: Literal['CITIZEN', 'URBAN_EXPERT']
    evaluator_id: str = Field(min_length=3, max_length=80, pattern=r'^[A-Za-z0-9_-]+$')
    consent: Literal[True]
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

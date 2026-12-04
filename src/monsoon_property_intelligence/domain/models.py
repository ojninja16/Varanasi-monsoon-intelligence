from __future__ import annotations

from datetime import date, datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator


class Confidence(StrEnum):
    HIGH = "high"
    MEDIUM = "medium"
    LOW = "low"
    UNAVAILABLE = "unavailable"


class ExposureRating(StrEnum):
    LOW = "LOW"
    MODERATE = "MODERATE"
    HIGH = "HIGH"
    UNDETERMINED = "UNDETERMINED"


class ExposureFact(BaseModel):
    model_config = ConfigDict(frozen=True)

    field_name: str
    value: float | str | dict[str, Any] | None = None
    unit: str | None = None
    source_dataset: str
    source_date: date
    confidence: Confidence
    method: str
    resolution_m: float | None = Field(default=None, gt=0)
    missing_reason: str | None = None
    computed_at: datetime

    @model_validator(mode="after")
    def validate_availability(self) -> ExposureFact:
        unavailable = self.confidence is Confidence.UNAVAILABLE
        if unavailable and not self.missing_reason:
            raise ValueError("unavailable facts require a missing_reason")
        if unavailable and self.value is not None:
            raise ValueError("unavailable facts cannot carry a value")
        if not unavailable and self.value is None:
            raise ValueError("available facts require a value")
        return self


class RatingResult(BaseModel):
    model_config = ConfigDict(frozen=True)

    rating: ExposureRating
    evidence_confidence: Confidence
    policy_version: str
    rationale: list[str]
    missing_fields: list[str] = Field(default_factory=list)

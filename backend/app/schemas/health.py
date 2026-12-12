"""Boundary models reject invalid health data before it reaches PostgREST."""
from datetime import datetime
from decimal import Decimal
from uuid import UUID
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


class HealthSample(BaseModel):
    model_config = ConfigDict(extra='forbid')
    user_id: UUID
    metric: Literal['steps', 'heart_rate', 'resting_heart_rate', 'spo2', 'calories', 'distance', 'stress', 'weight']
    value: Decimal = Field(ge=0)
    unit: str = Field(min_length=1, max_length=32)
    measured_at: datetime
    source: str = Field(min_length=1, max_length=64)
    device_name: str = 'unknown'
    external_id: str | None = None
    idempotency_key: str = Field(min_length=1, max_length=160)
    raw_payload: dict = Field(default_factory=dict)

    @field_validator('measured_at')
    @classmethod
    def must_have_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('measured_at must include timezone')
        return value

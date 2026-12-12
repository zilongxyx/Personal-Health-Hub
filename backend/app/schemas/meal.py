"""AI-agnostic, user-confirmed meal JSON boundary models."""
from datetime import datetime
from decimal import Decimal
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

CANONICAL_IMAGE_PATH = re.compile(
    r'^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/'
    r'[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}'
    r'\.(?:jpg|jpeg|png|webp|heic)$')


class MealItemInput(BaseModel):
    model_config = ConfigDict(extra='forbid', str_strip_whitespace=True)
    food_name: str = Field(min_length=1, max_length=200)
    estimated_weight_g: Decimal | None = Field(default=None, ge=0)
    calories: Decimal = Field(ge=0)
    protein: Decimal = Field(ge=0)
    carbs: Decimal = Field(ge=0)
    fat: Decimal = Field(ge=0)
    estimated: bool = True
    confidence: Decimal | None = Field(default=None, ge=0, le=1)

    @field_validator('estimated_weight_g', 'calories', 'protein', 'carbs', 'fat', 'confidence')
    @classmethod
    def require_finite(cls, value: Decimal | None) -> Decimal | None:
        if value is not None and not value.is_finite():
            raise ValueError('nutrition values must be finite')
        return value


class MealInput(BaseModel):
    model_config = ConfigDict(extra='forbid')
    meal_type: Literal['breakfast', 'lunch', 'dinner', 'snack']
    eaten_at: datetime
    client_request_id: str = Field(min_length=1, max_length=160)
    items: list[MealItemInput] = Field(min_length=1, max_length=50)
    notes: str | None = Field(default=None, max_length=5000)
    image_path: str | None = None
    estimated: bool = True
    analysis_status: Literal['pending', 'confirmed', 'rejected'] = 'confirmed'

    @field_validator('eaten_at')
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError('eaten_at must include timezone')
        return value

    @field_validator('image_path')
    @classmethod
    def no_absolute_image_url(cls, value: str | None) -> str | None:
        if value is not None and not CANONICAL_IMAGE_PATH.fullmatch(value):
            raise ValueError('image_path must be a single-level owner UUID / random UUID image path')
        return value


def nutrition_totals(items: list[MealItemInput]) -> dict[str, Decimal]:
    return {
        'total_calories': sum((item.calories for item in items), Decimal(0)),
        'total_protein': sum((item.protein for item in items), Decimal(0)),
        'total_carbs': sum((item.carbs for item in items), Decimal(0)),
        'total_fat': sum((item.fat for item in items), Decimal(0)),
    }

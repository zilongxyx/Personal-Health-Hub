"""Server-only configuration loaded from backend/.env or process environment.

Never print secrets or expose this module in browser code. Environment variables override .env.
"""
from pathlib import Path
from uuid import UUID

from pydantic import Field, HttpUrl, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_BACKEND_ENV = Path(__file__).resolve().parents[2] / '.env'


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=_BACKEND_ENV, env_file_encoding='utf-8', extra='ignore')
    supabase_url: HttpUrl
    supabase_secret_key: str = Field(min_length=1, repr=False)
    supabase_jwks_url: HttpUrl | None = None
    health_user_id: UUID | None = None
    timezone: str = 'Asia/Shanghai'
    initial_backfill_days: int = Field(default=30, ge=1, le=365)

    @field_validator('supabase_jwks_url', mode='before')
    @classmethod
    def empty_jwks_url_is_unset(cls, value: object) -> object:
        return None if value == '' else value

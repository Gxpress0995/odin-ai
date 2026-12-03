from functools import lru_cache
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import Field, field_validator, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="ODIN_",
        extra="ignore",
    )

    env: Literal["dev", "test", "prod"] = "dev"
    host: str = "127.0.0.1"
    port: int = 8100
    log_level: str = "INFO"

    django_base_url: str = "http://127.0.0.1:8000"
    django_timeout_s: float = 10.0
    django_max_pages: int = 10

    timezone: str = "Asia/Kolkata"
    # Month the leave year starts (Main-Backend's leave-year anchor). April = 4.
    leave_year_start_month: int = Field(default=4, ge=1, le=12)
    cors_origins: list[str] = ["http://localhost:5173", "http://localhost:5174"]
        # LLM
    llm_provider: Literal["groq", "gemini"] = "groq"
    llm_model: str = "openai/gpt-oss-120b"
    groq_api_key: SecretStr | None = None
    google_api_key: SecretStr | None = None
    llm_temperature: float = 0.0
    llm_max_tokens: int = 2048
    llm_timeout_s: float = 60.0
    llm_max_tool_rounds: int = Field(default=5, ge=1, le=10)
    llm_max_history: int = Field(default=20, ge=0, le=100)  # prior messages kept

    @field_validator("django_base_url")
    @classmethod
    def _strip_slash(cls, v: str) -> str:
        return v.rstrip("/")

    @field_validator("timezone")
    @classmethod
    def _valid_tz(cls, v: str) -> str:
        ZoneInfo(v)  # raises at startup if the timezone is invalid
        return v

    @property
    def tz(self) -> ZoneInfo:
        return ZoneInfo(self.timezone)


@lru_cache
def get_settings() -> Settings:
    return Settings()

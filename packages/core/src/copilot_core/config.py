from functools import lru_cache
from typing import Literal

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Read from environment variables, then from a .env file in the working directory."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+psycopg://copilot:copilot@localhost:5432/copilot"
    redis_url: str = "redis://localhost:6379/0"
    clone_timeout_seconds: int = 300
    # Below Celery's one-hour redelivery window, so a slow job is never started twice.
    index_timeout_seconds: int = 2700
    max_files: int = 5000
    max_file_bytes: int = 500_000
    chunking: Literal["symbol", "fixed"] = "symbol"
    gemini_api_key: str = ""  # without a key, repos get keyword and symbol search only
    # Tried in order: when one is overloaded or out of quota, the next one answers.
    llm_models: str = "gemini-3.5-flash-lite,gemini-3.1-flash-lite"

    # A public demo: visitors can only ask about repos that are already indexed, within limits.
    demo: bool = False
    demo_questions_per_minute: int = 5  # for each visitor
    demo_questions_per_day: int = 200  # for all visitors together
    web_origin: str = ""  # the web app's address, when the API has a different one

    @field_validator("database_url")
    @classmethod
    def _use_psycopg(cls, url: str) -> str:
        """Hosts hand out postgres:// addresses, which SQLAlchemy would give to another driver."""
        scheme, separator, rest = url.partition("://")
        return f"postgresql+psycopg://{rest}" if scheme in ("postgres", "postgresql") else url


@lru_cache
def get_settings() -> Settings:
    return Settings()

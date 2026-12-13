"""Application configuration loaded from environment variables or .env."""

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Runtime settings for the Local Linux Hardware Q&A Assistant."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    ollama_host: str = "http://127.0.0.1:11434"
    ollama_model: str = "qwen2.5:7b-instruct"
    ollama_fallback_model: str = "llama3.2:3b-instruct"

    host: str = "127.0.0.1"
    port: int = 8000

    tool_timeout_s: float = Field(default=5.0, gt=0)
    max_output_bytes: int = Field(default=1_048_576, gt=0)

    hw_replay_dir: Path | None = None
    debug: bool = False

    max_history_turns: int = Field(default=6, ge=1)
    max_tool_rounds: int = Field(default=4, ge=1)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()

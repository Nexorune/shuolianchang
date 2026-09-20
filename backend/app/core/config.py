from functools import lru_cache
from pathlib import Path

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


PROJECT_ROOT = Path(__file__).resolve().parents[3]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(PROJECT_ROOT / ".env", PROJECT_ROOT / "backend" / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    database_url: str = f"sqlite:///{PROJECT_ROOT / 'data' / 'expression_coach.db'}"
    data_dir: Path = PROJECT_ROOT / "data"
    cors_origins: list[str] = Field(
        default_factory=lambda: ["http://localhost:3000", "http://127.0.0.1:3000"]
    )
    analysis_provider: str = "local_mlx"
    whisper_model: str = "mlx-community/whisper-small-mlx"
    feedback_model: str = "mlx-community/Qwen3-4B-Instruct-2507-4bit"
    model_cache_dir: Path = PROJECT_ROOT / "data" / "models"
    analysis_timeout_seconds: int = Field(default=900, ge=30, le=1800)
    feedback_max_tokens: int = Field(default=1400, ge=400, le=3000)
    max_upload_bytes: int = 100 * 1024 * 1024

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_origins(cls, value: object) -> object:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("data_dir", mode="before")
    @classmethod
    def resolve_data_dir(cls, value: object) -> Path:
        path = Path(str(value)).expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()

    @field_validator("model_cache_dir", mode="before")
    @classmethod
    def resolve_model_cache_dir(cls, value: object) -> Path:
        path = Path(str(value)).expanduser()
        return path if path.is_absolute() else (PROJECT_ROOT / path).resolve()


@lru_cache
def get_settings() -> Settings:
    return Settings()

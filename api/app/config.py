"""Application settings, read from environment variables (or ``api/.env``)."""

from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parent.parent

MB = 1024 * 1024


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=API_DIR / ".env", extra="ignore")

    # SQLite for local dev; production uses Postgres (postgresql+psycopg://...).
    database_url: str = f"sqlite:///{(API_DIR / 'dev.db').as_posix()}"

    # Root directory for LocalStorage.
    storage_dir: Path = API_DIR / "storage"

    # JSON list in env, e.g. CORS_ORIGINS='["http://localhost:3000"]'.
    cors_origins: list[str] = ["http://localhost:3000"]

    # Largest PDF accepted by POST /courses/{id}/documents.
    max_upload_bytes: int = 50 * MB
    # Default cap on any other request body (covers the margin-note autosave payload).
    max_json_body_bytes: int = 2 * MB

    # Placeholder identity until Supabase Auth is wired in.
    dev_user_email: str = "dev@marginalia.local"


@lru_cache
def get_settings() -> Settings:
    return Settings()

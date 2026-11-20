"""Application settings, read from environment variables (or ``api/.env``)."""

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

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

    # --- AI provider (app/ai) ---
    # "claude" | "openai_compat" | "fake". Unset: "claude" when ANTHROPIC_API_KEY is set,
    # else "openai_compat" when AI_BACKENDS is set, otherwise "fake" (offline, deterministic)
    # with a loud warning at startup.
    ai_provider: Literal["claude", "openai_compat", "fake"] | None = None
    anthropic_api_key: str | None = None
    ai_model_smart: str = "claude-sonnet-5-5"
    ai_model_fast: str = "claude-haiku-5-5"
    # SDK-level retries (exponential backoff on 408/409/429/5xx and connection errors).
    ai_max_retries: int = 4
    ai_timeout_seconds: float = 120.0
    # Server-side fallback: a declined Sonnet request is re-run on another model.
    # Off by default so evaluation numbers come from one known model.
    ai_server_fallbacks: bool = False

    # --- Free / local backends (app/ai/openai_compat.py, AI_PROVIDER=openai_compat) ---
    # Comma-separated, in fallback order. Known: gemini, groq, openrouter, github, ollama.
    # Dev: "ollama". Free launch tier: e.g. "gemini,groq,openrouter".
    ai_backends: str = ""
    gemini_api_key: str | None = None
    groq_api_key: str | None = None
    openrouter_api_key: str | None = None
    github_token: str | None = None
    ollama_base_url: str = "http://localhost:11434/v1"
    # Per-backend overrides of the preset, as JSON, e.g.
    # {"ollama": {"fast": "qwen2.5:3b", "smart": "qwen2.5:7b", "vision": false}}
    ai_backend_models: dict[str, dict[str, Any]] = {}

    # --- Embeddings ---
    # "voyage" | "local". Unset: "voyage" when VOYAGE_API_KEY is set, otherwise "local"
    # (hashed TF vectors, no network).
    embedder: Literal["voyage", "local"] | None = None
    voyage_api_key: str | None = None
    voyage_model: str = "voyage-3.5"

    # --- Jobs (app/jobs) ---
    # true: jobs run in-process right after the request that created them (no worker needed).
    # false: jobs wait in the DB-backed queue for `python -m app.worker`.
    inline_jobs: bool = True
    job_max_attempts: int = 3
    job_retry_base_seconds: float = 5.0
    job_lease_seconds: float = 600.0

    # --- Ingestion (app/ingest) ---
    # A slide region with fewer extracted characters than this is sent to OCR (if it has
    # images or vector graphics to read).
    ocr_min_chars: int = 12
    ocr_dpi: int = 150


@lru_cache
def get_settings() -> Settings:
    return Settings()

"""Application settings, read from environment variables (or ``api/.env``)."""

import json
import uuid
from functools import lru_cache
from pathlib import Path
from typing import Annotated, Any, Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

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
    dev_user_email: str = "dev@lemma.local"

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
    # Hard circuit breakers checked by TrackedLLM before any uncached model call.
    ai_spend_cap_usd: Annotated[float | None, Field(ge=0)] = None
    ai_call_cap: Annotated[int | None, Field(ge=0)] = None
    ai_daily_spend_cap_usd: Annotated[float | None, Field(ge=0)] = None
    ai_daily_call_cap: Annotated[int | None, Field(ge=0)] = None
    # Per-IP HTTP rate limits on AI/token-spending endpoints (0 disables that window).
    ai_rate_limit_per_minute: Annotated[int, Field(ge=0)] = 30
    ai_rate_limit_per_hour: Annotated[int, Field(ge=0)] = 200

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

    # --- Auth (app/auth) ---
    # "dev": every request is the single dev user (DEV_USER_EMAIL), no login.
    # "supabase": requests need `Authorization: Bearer <Supabase access token>`.
    auth_mode: Literal["dev", "supabase"] = "dev"
    # https://<project-ref>.supabase.co. Signing keys come from
    # {SUPABASE_URL}/auth/v1/.well-known/jwks.json, and the issuer is {SUPABASE_URL}/auth/v1.
    supabase_url: str | None = None
    # Legacy shared secret (HS256 tokens). Only needed while the project still issues them.
    supabase_jwt_secret: str | None = None
    supabase_jwt_audience: str = "authenticated"
    # Override when tokens carry another issuer (e.g. a custom auth domain).
    supabase_jwt_issuer: str | None = None
    # Clock skew allowed on exp / iat / nbf.
    auth_leeway_seconds: float = 10.0
    # The JWKS is cached this long; an unknown `kid` refetches it, at most once per
    # AUTH_JWKS_MIN_REFRESH_SECONDS (so random kids can't hammer Supabase).
    auth_jwks_cache_seconds: float = 600.0
    auth_jwks_min_refresh_seconds: float = 30.0
    auth_jwks_timeout_seconds: float = 5.0
    # Public demo: anonymous GETs may read these courses; every write on them is 403.
    # Comma-separated or a JSON list of course UUIDs.
    demo_course_ids: Annotated[list[uuid.UUID], NoDecode] = []
    # Lock down a public demo server (e.g. single-VM Plan B): blocks course creation,
    # document uploads and persistent writes while keeping read/stateless demo checks live.
    demo_only: bool = False

    # --- PPTX conversion (app/convert) ---
    # Converter name: "soffice" (LibreOffice headless). Tests register fakes.
    pptx_converter: str = "soffice"
    soffice_binary: str = "soffice"
    pptx_convert_timeout_seconds: float = 180.0

    # --- Blob storage backend (app/storage.py, app/storage_supabase.py) ---
    # "local": files under STORAGE_DIR (dev, or a single machine with a volume).
    # "supabase": a private Supabase Storage bucket, shared by the API and the workers.
    storage_backend: Literal["local", "supabase"] = "local"
    supabase_service_role_key: str | None = None
    supabase_storage_bucket: str = "documents"

    @field_validator("demo_course_ids", mode="before")
    @classmethod
    def _parse_id_list(cls, value: Any) -> Any:
        if isinstance(value, str):
            value = value.strip()
            if value.startswith("["):
                return json.loads(value)
            return [part.strip() for part in value.split(",") if part.strip()]
        return value

    @field_validator("supabase_url")
    @classmethod
    def _strip_slash(cls, value: str | None) -> str | None:
        return value.rstrip("/") if value else value

    @model_validator(mode="after")
    def _check_supabase(self) -> "Settings":
        if self.auth_mode == "supabase" and not self.supabase_url:
            raise ValueError("AUTH_MODE=supabase needs SUPABASE_URL")
        if self.storage_backend == "supabase" and not (
            self.supabase_url and self.supabase_service_role_key
        ):
            raise ValueError(
                "STORAGE_BACKEND=supabase needs SUPABASE_URL and SUPABASE_SERVICE_ROLE_KEY"
            )
        return self

    # --- Past papers, answers, quizzes (app/papers, app/quiz) ---
    # false: reference answers and generated quiz questions skip the code-execution verifier
    # (the "verifier on vs off" ablation in PLAN.md section 5).
    verifier_enabled: bool = True
    # Also run the verifier's independent second solution on reference answers (about 2x
    # the verifier cost; the slide checker always does).
    verifier_independent_check: bool = False

    # --- Note checker (app/notecheck) ---
    # Slides from elsewhere in the course (top hybrid-search hits for the note) added to the
    # slides on the pad's own page as reference material.
    notecheck_neighbours: int = 6

    # --- Deployment (docs/DEPLOY.md) ---
    # "production" refuses settings that are only safe on a laptop: AUTH_MODE=dev (every
    # visitor would be the same user) and a SQLite database.
    environment: Literal["development", "production"] = "development"

    @model_validator(mode="after")
    def _check_production(self) -> "Settings":
        if self.environment != "production":
            return self
        if self.auth_mode != "supabase":
            raise ValueError("ENVIRONMENT=production needs AUTH_MODE=supabase")
        if self.database_url.startswith("sqlite"):
            raise ValueError("ENVIRONMENT=production needs a Postgres DATABASE_URL")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()

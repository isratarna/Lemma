"""Verifier settings, read from ``VERIFIER_*`` environment variables (or ``api/.env``)."""

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

API_DIR = Path(__file__).resolve().parents[2]


class VerifierSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="VERIFIER_", env_file=API_DIR / ".env", extra="ignore"
    )

    #: "local" (dev: subprocess + audit hooks, best-effort) or "docker" (production).
    sandbox: Literal["local", "docker"] = "local"
    timeout_s: float = 10.0
    mem_mb: int = 512
    max_output_bytes: int = 64 * 1024

    docker_image: str = "marginalia-verifier:1"
    docker_binary: str = "docker"
    docker_cpus: float = 1.0
    docker_pids_limit: int = 64
    #: e.g. "runsc" to run the sandbox under gVisor.
    docker_runtime: str | None = None

    #: Relative tolerance when comparing a candidate answer with the computed value.
    rel_tol: float = 1e-6
    abs_tol: float = 1e-12
    #: How many times a failing program is sent back to the LLM with its traceback.
    max_retries: int = 2


@lru_cache
def get_verifier_settings() -> VerifierSettings:
    return VerifierSettings()

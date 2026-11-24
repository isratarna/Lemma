"""Configuration, read from environment variables.

``LEMMA_API_URL``   base URL of the Lemma API (default ``http://localhost:8000``)
``LEMMA_TOKEN``     a Supabase access token; optional while the API runs in dev auth mode
``LEMMA_WEB_URL``   base URL of the Lemma web app, used for slide deep links
                    (default ``http://localhost:3000``)
``LEMMA_TIMEOUT``   seconds for one HTTP request (default 60)
``LEMMA_JOB_TIMEOUT``   how long a tool waits for a background job (default 600)
``LEMMA_POLL_INTERVAL`` seconds between job polls (default 2)
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass


class ConfigError(ValueError):
    """An environment variable has an unusable value."""


def _float(env: Mapping[str, str], name: str, default: float, *, minimum: float = 0.0) -> float:
    raw = env.get(name, "").strip()
    if not raw:
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigError(f"{name} must be a number, got {raw!r}") from exc
    if value < minimum:
        raise ConfigError(f"{name} must be at least {minimum:g}, got {raw!r}")
    return value


def _url(env: Mapping[str, str], name: str, default: str) -> str:
    raw = env.get(name, "").strip() or default
    if not raw.startswith(("http://", "https://")):
        raise ConfigError(f"{name} must start with http:// or https://, got {raw!r}")
    return raw.rstrip("/")


@dataclass(frozen=True)
class Config:
    api_url: str = "http://localhost:8000"
    token: str | None = None
    web_url: str = "http://localhost:3000"
    timeout: float = 60.0
    job_timeout: float = 600.0
    poll_interval: float = 2.0

    @classmethod
    def from_env(cls, env: Mapping[str, str] | None = None) -> "Config":
        env = os.environ if env is None else env
        token = env.get("LEMMA_TOKEN", "").strip() or None
        if token and token.lower().startswith("bearer "):
            token = token[7:].strip() or None
        return cls(
            api_url=_url(env, "LEMMA_API_URL", cls.api_url),
            token=token,
            web_url=_url(env, "LEMMA_WEB_URL", cls.web_url),
            timeout=_float(env, "LEMMA_TIMEOUT", cls.timeout, minimum=1.0),
            job_timeout=_float(env, "LEMMA_JOB_TIMEOUT", cls.job_timeout),
            poll_interval=_float(env, "LEMMA_POLL_INTERVAL", cls.poll_interval),
        )

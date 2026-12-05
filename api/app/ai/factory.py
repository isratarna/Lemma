"""Pick the LLM and embedder implementations from settings."""

import logging

from app.ai.base import LLM, Embedder
from app.ai.claude import ClaudeLLM
from app.ai.embeddings import LocalEmbedder, VoyageEmbedder
from app.ai.fake import FakeLLM
from app.ai.openai_compat import PRESETS, FallbackLLM, OpenAICompatLLM
from app.config import Settings

log = logging.getLogger(__name__)


def resolve_provider(settings: Settings) -> str:
    if settings.ai_provider:
        return settings.ai_provider
    if settings.anthropic_api_key:
        return "claude"
    return "openai_compat" if settings.ai_backends.strip() else "fake"


def _backend_key(settings: Settings, name: str) -> str | None:
    return {
        "gemini": settings.gemini_api_key,
        "groq": settings.groq_api_key,
        "openrouter": settings.openrouter_api_key,
        "github": settings.github_token,
    }.get(name)


def make_openai_compat(settings: Settings) -> LLM:
    names = [n.strip().lower() for n in settings.ai_backends.split(",") if n.strip()]
    if not names:
        raise ValueError("AI_PROVIDER=openai_compat needs AI_BACKENDS, e.g. 'ollama'")
    backends: list[OpenAICompatLLM] = []
    for name in names:
        preset = PRESETS.get(name)
        if preset is None:
            raise ValueError(f"Unknown AI backend {name!r}; known: {', '.join(PRESETS)}")
        key = _backend_key(settings, name)
        if preset.needs_key and not key:
            log.warning("AI backend %r has no API key set; skipping it.", name)
            continue
        over = settings.ai_backend_models.get(name, {})
        base_url = settings.ollama_base_url if name == "ollama" else preset.base_url
        backends.append(
            OpenAICompatLLM(
                name=name,
                base_url=over.get("base_url", base_url),
                model_fast=over.get("fast", preset.fast),
                model_smart=over.get("smart", preset.smart),
                api_key=key,
                vision=bool(over.get("vision", preset.vision)),
                timeout=settings.ai_timeout_seconds,
                max_retries=settings.ai_max_retries,
                rate_limit_wait=95.0,
            )
        )
    if not backends:
        raise ValueError(f"None of AI_BACKENDS={settings.ai_backends!r} has an API key set")
    return backends[0] if len(backends) == 1 else FallbackLLM(backends)


def _attach_caps(llm: LLM, settings: Settings) -> LLM:
    if settings.ai_spend_cap_usd is not None:
        llm._spend_cap_usd = settings.ai_spend_cap_usd  # type: ignore[attr-defined]
    if settings.ai_call_cap is not None:
        llm._call_cap = settings.ai_call_cap  # type: ignore[attr-defined]
    if settings.ai_daily_spend_cap_usd is not None:
        llm._daily_spend_cap_usd = settings.ai_daily_spend_cap_usd  # type: ignore[attr-defined]
    if settings.ai_daily_call_cap is not None:
        llm._daily_call_cap = settings.ai_daily_call_cap  # type: ignore[attr-defined]
    return llm


def make_llm(settings: Settings) -> LLM:
    provider = resolve_provider(settings)
    if provider == "openai_compat":
        return _attach_caps(make_openai_compat(settings), settings)
    if provider == "claude":
        return _attach_caps(
            ClaudeLLM(
                api_key=settings.anthropic_api_key,
                model_smart=settings.ai_model_smart,
                model_fast=settings.ai_model_fast,
                max_retries=settings.ai_max_retries,
                timeout=settings.ai_timeout_seconds,
                server_fallbacks=settings.ai_server_fallbacks,
            ),
            settings,
        )
    if settings.ai_provider is None:
        log.warning(
            "\n%s\n  AI_PROVIDER is unset and ANTHROPIC_API_KEY is missing: using FakeLLM.\n"
            "  Topics, OCR and other AI output will be deterministic placeholders.\n"
            "  Set ANTHROPIC_API_KEY, or AI_BACKENDS=ollama for a free local model\n"
            "  (or AI_PROVIDER=fake to silence this).\n%s",
            "!" * 78,
            "!" * 78,
        )
    return _attach_caps(FakeLLM(), settings)


def make_embedder(settings: Settings) -> Embedder:
    choice = settings.embedder or ("voyage" if settings.voyage_api_key else "local")
    if choice == "voyage":
        if not settings.voyage_api_key:
            raise ValueError("EMBEDDER=voyage needs VOYAGE_API_KEY")
        return VoyageEmbedder(settings.voyage_api_key, model=settings.voyage_model)
    return LocalEmbedder()

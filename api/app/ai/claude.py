"""Claude implementation of ``LLM`` (official ``anthropic`` SDK, Messages API).

- Tiers map to models via settings: "smart" -> ``AI_MODEL_SMART`` (claude-sonnet-5-5),
  "fast" -> ``AI_MODEL_FAST`` (claude-haiku-5-5).
- Structured outputs via ``messages.parse(output_format=<pydantic model>)``; the parsed
  object is validated against the schema by the SDK.
- Prompt caching: a long ``system`` (the repeated course context) is sent as a text block with
  ``cache_control`` so repeated calls over the same course read it from cache.
- Retries: the SDK retries connection errors, 408/409/429 and 5xx with exponential backoff
  (``AI_MAX_RETRIES``). A response that fails schema validation is retried once here.
- Refusals: ``stop_reason == "refusal"`` raises ``LLMRefusal``. On models that support it, the
  server-side fallback beta (opt-in: AI_SERVER_FALLBACKS) re-runs a declined request
  on a fallback model.
- Thinking: these models think adaptively by default; we only set ``effort`` (fast: low,
  smart: medium). No sampling parameters (``temperature`` etc. are rejected by the API).
"""

import logging
import time
from typing import Any

import anthropic
import pydantic
from pydantic import BaseModel

from app.ai.base import LLMError, LLMRefusal, LLMResult, Tier, Usage
from app.ai.pricing import claude_cost

log = logging.getLogger(__name__)

# ~512 tokens: the minimum cacheable prefix on current models. Shorter system prompts
# wouldn't be cached anyway, so don't pay the cache-write premium on them.
CACHE_MIN_SYSTEM_CHARS = 2_000

FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models that accept ``fallbacks: "default"`` (Haiku has no server-side fallback).
FALLBACK_MODELS = {
    "claude-sonnet-5-5",
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-fable-5-1",
    "claude-fable-5-2",
}

EFFORT: dict[str, str] = {"fast": "low", "smart": "medium"}


class ClaudeLLM:
    supports_vision = True
    provider = "claude"

    def __init__(
        self,
        *,
        api_key: str | None = None,
        model_smart: str = "claude-sonnet-5-5",
        model_fast: str = "claude-haiku-5-5",
        max_retries: int = 4,
        timeout: float = 120.0,
        client: Any = None,
        server_fallbacks: bool = False,
    ) -> None:
        self.server_fallbacks = server_fallbacks
        self.models: dict[str, str] = {"smart": model_smart, "fast": model_fast}
        # api_key=None lets the SDK resolve credentials (env var or an `ant auth login` profile).
        self.client = client or anthropic.Anthropic(
            api_key=api_key, max_retries=max_retries, timeout=timeout
        )

    # -- helpers ---------------------------------------------------------------------

    def model_for(self, tier: Tier) -> str:
        return self.models[tier]

    def _request(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int
    ) -> dict[str, Any]:
        model = self.model_for(tier)
        system_param: Any = system
        if len(system) >= CACHE_MIN_SYSTEM_CHARS:
            system_param = [
                {"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}
            ]
        content: Any = prompt if isinstance(prompt, str) else list(prompt)
        kwargs: dict[str, Any] = {
            "model": model,
            "max_tokens": max_tokens,
            "system": system_param,
            "messages": [{"role": "user", "content": content}],
            "output_config": {"effort": EFFORT[tier]},
        }
        if self.server_fallbacks and model in FALLBACK_MODELS:
            kwargs["betas"] = [FALLBACK_BETA]
            kwargs["fallbacks"] = "default"
        return kwargs

    def _usage(self, response: Any, requested_model: str, started: float) -> Usage:
        u = response.usage
        served = getattr(response, "model", None) or requested_model
        usage = Usage(
            model=served,
            provider=self.provider,
            input_tokens=u.input_tokens or 0,
            output_tokens=u.output_tokens or 0,
            cache_creation_input_tokens=u.cache_creation_input_tokens or 0,
            cache_read_input_tokens=u.cache_read_input_tokens or 0,
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        usage.cost_usd = claude_cost(
            served,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            cache_creation_input_tokens=usage.cache_creation_input_tokens,
            cache_read_input_tokens=usage.cache_read_input_tokens,
        )
        return usage

    @staticmethod
    def _check_stop(response: Any) -> None:
        if response.stop_reason == "refusal":
            details = getattr(response, "stop_details", None)
            category = getattr(details, "category", None) if details else None
            raise LLMRefusal(f"Model declined the request (category: {category}).")
        if response.stop_reason == "max_tokens":
            raise LLMError("Model output hit max_tokens; raise max_tokens for this call.")

    @staticmethod
    def _text(response: Any) -> str:
        return "".join(b.text for b in response.content if getattr(b, "type", None) == "text")

    def _call(self, method: str, **kwargs: Any) -> Any:
        try:
            return getattr(self.client.beta.messages, method)(**kwargs)
        except (anthropic.BadRequestError, anthropic.AuthenticationError) as exc:
            # Not retryable: bad request shape, invalid key.
            raise LLMError(f"Claude API rejected the request: {exc}") from exc
        except anthropic.PermissionDeniedError as exc:
            raise LLMError(f"Claude API permission denied: {exc}") from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(f"Unknown model or endpoint: {exc}") from exc
        # RateLimitError / InternalServerError / APIConnectionError propagate after the SDK's
        # own retries; the job queue retries the whole job later.

    # -- LLM protocol ----------------------------------------------------------------

    def generate(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int = 2048
    ) -> LLMResult:
        kwargs = self._request(system=system, prompt=prompt, tier=tier, max_tokens=max_tokens)
        started = time.perf_counter()
        response = self._call("create", **kwargs)
        self._check_stop(response)
        return LLMResult(
            text=self._text(response), usage=self._usage(response, kwargs["model"], started)
        )

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]:
        kwargs = self._request(system=system, prompt=prompt, tier=tier, max_tokens=max_tokens)
        total: Usage | None = None
        last_error: Exception | None = None
        for _attempt in range(2):
            started = time.perf_counter()
            try:
                response = self._call("parse", output_format=schema, **kwargs)
            except pydantic.ValidationError as exc:  # parsed but didn't validate
                last_error = exc
                continue
            self._check_stop(response)
            usage = self._usage(response, kwargs["model"], started)
            total = usage if total is None else _add(total, usage)
            parsed = response.parsed_output
            if parsed is None:
                try:
                    parsed = schema.model_validate_json(self._text(response))
                except pydantic.ValidationError as exc:
                    last_error = exc
                    continue
            return parsed, total
        raise LLMError(f"Structured output did not match {schema.__name__}: {last_error}")


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(
        model=b.model,
        provider=b.provider,
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        cache_creation_input_tokens=a.cache_creation_input_tokens + b.cache_creation_input_tokens,
        cache_read_input_tokens=a.cache_read_input_tokens + b.cache_read_input_tokens,
        cost_usd=a.cost_usd + b.cost_usd,
        latency_ms=a.latency_ms + b.latency_ms,
    )

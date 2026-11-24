"""OpenAI-compatible chat backends (free tiers and local Ollama) plus a fallback chain.

One class, ``OpenAICompatLLM``, talks to any ``/chat/completions`` endpoint: Gemini's OpenAI
endpoint, Groq, OpenRouter, GitHub Models, or a local Ollama server. ``FallbackLLM`` tries
several of them in order, so when one free tier hits its rate limit the next one takes over.

- Presets (``PRESETS``) hold each backend's URL and default models. Free-tier model names and
  limits change often: check them before launch and override with ``AI_BACKEND_MODELS``.
- Structured output: the JSON Schema goes in the system prompt and ``response_format`` asks
  for a JSON object (dropped automatically if a backend rejects it). The reply is validated
  with pydantic; one repair attempt is made with the validation error.
- Errors: 429 / 5xx / connection problems raise ``BackendUnavailable`` so the chain moves on.
  Only the last backend in a chain waits out a 429 (up to ``rate_limit_wait`` seconds).
- Cost is recorded as 0: these are free tiers or local models.
"""

import json
import logging
import re
import time
from dataclasses import dataclass
from typing import Any

import httpx2 as httpx
import pydantic
from pydantic import BaseModel

from app.ai.base import LLMError, LLMRefusal, LLMResult, Tier, Usage, prompt_images

log = logging.getLogger(__name__)


class BackendUnavailable(RuntimeError):
    """Rate-limited, overloaded or unreachable. Another backend, or a later retry, may work."""


@dataclass(frozen=True)
class Preset:
    base_url: str
    fast: str
    smart: str
    vision: bool = False
    needs_key: bool = True


# Defaults chosen November 2026. Override any field per backend with AI_BACKEND_MODELS.
PRESETS: dict[str, Preset] = {
    "gemini": Preset(
        base_url="https://generativelanguage.googleapis.com/v1beta/openai",
        fast="gemini-3.5-flash-lite",
        smart="gemini-3.6-flash",
        vision=True,
    ),
    "groq": Preset(
        base_url="https://api.groq.com/openai/v1",
        fast="llama-3.1-8b-instant",
        smart="llama-3.3-70b-versatile",
    ),
    "openrouter": Preset(
        base_url="https://openrouter.ai/api/v1",
        fast="meta-llama/llama-3.3-70b-instruct:free",
        smart="meta-llama/llama-3.3-70b-instruct:free",
    ),
    "github": Preset(
        base_url="https://models.github.ai/inference",
        fast="openai/gpt-4.1-nano",
        smart="openai/gpt-4.1-mini",
        vision=True,
    ),
    "ollama": Preset(
        base_url="http://localhost:11434/v1",
        fast="qwen2.5:3b",
        smart="qwen2.5:7b",
        needs_key=False,
    ),
}

_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)
_FENCE = re.compile(r"^```(?:json)?\s*|\s*```$")


def _to_openai_content(prompt: str | list) -> str | list[dict[str, Any]]:
    """Messages-API style blocks -> OpenAI chat content parts."""
    if isinstance(prompt, str):
        return prompt
    parts: list[dict[str, Any]] = []
    for block in prompt:
        if isinstance(block, str):
            parts.append({"type": "text", "text": block})
        elif block.get("type") == "text":
            parts.append({"type": "text", "text": str(block.get("text", ""))})
        elif block.get("type") == "image":
            src = block["source"]
            url = f"data:{src['media_type']};base64,{src['data']}"
            parts.append({"type": "image_url", "image_url": {"url": url}})
    return parts


def _extract_json(text: str) -> str:
    text = _FENCE.sub("", _THINK.sub("", text).strip()).strip()
    start, end = text.find("{"), text.rfind("}")
    return text[start : end + 1] if start != -1 and end > start else text


class OpenAICompatLLM:
    def __init__(
        self,
        *,
        name: str,
        base_url: str,
        model_fast: str,
        model_smart: str,
        api_key: str | None = None,
        vision: bool = False,
        timeout: float = 120.0,
        max_retries: int = 2,
        rate_limit_wait: float = 30.0,
        client: Any = None,
    ) -> None:
        self.provider = name
        self.supports_vision = vision
        self.models: dict[str, str] = {"fast": model_fast, "smart": model_smart}
        self.url = base_url.rstrip("/") + "/chat/completions"
        self.api_key = api_key
        self.max_retries = max_retries
        self.rate_limit_wait = rate_limit_wait
        self.json_mode = True  # cleared if the backend rejects response_format
        self._client = client or httpx.Client(timeout=timeout)

    def model_for(self, tier: Tier) -> str:
        return self.models[tier]

    # -- HTTP ------------------------------------------------------------------------

    def _post(self, body: dict[str, Any]) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        delay, waited = 1.0, 0.0
        for attempt in range(self.max_retries + 1):
            try:
                res = self._client.post(self.url, json=body, headers=headers)
            except httpx.TransportError as exc:
                if attempt == self.max_retries:
                    raise BackendUnavailable(f"{self.provider}: {exc}") from exc
            else:
                status = res.status_code
                if status == 429:
                    pause = _retry_after(res, delay)
                    if waited + pause > self.rate_limit_wait:
                        raise BackendUnavailable(f"{self.provider}: rate limited (429)")
                    waited += pause
                    time.sleep(pause)
                    delay = min(delay * 2, 30.0)
                    continue
                if status >= 500:
                    if attempt == self.max_retries:
                        raise BackendUnavailable(f"{self.provider}: HTTP {status}")
                elif status >= 400:
                    raise LLMError(f"{self.provider} rejected the request: {status} {res.text}")
                else:
                    return res.json()
            time.sleep(delay)
            delay = min(delay * 2, 30.0)
        raise BackendUnavailable(f"{self.provider}: gave up after retries")

    def _complete(
        self, messages: list[dict[str, Any]], tier: Tier, max_tokens: int, want_json: bool
    ) -> tuple[str, Usage]:
        model = self.model_for(tier)
        body: dict[str, Any] = {"model": model, "messages": messages, "max_tokens": max_tokens}
        if want_json and self.json_mode:
            body["response_format"] = {"type": "json_object"}
        started = time.perf_counter()
        try:
            data = self._post(body)
        except LLMError as exc:
            if "response_format" not in body or "response_format" not in str(exc):
                raise
            log.info("%s rejected response_format; using prompt-only JSON", self.provider)
            self.json_mode = False
            del body["response_format"]
            data = self._post(body)
        choice = (data.get("choices") or [{}])[0]
        finish = choice.get("finish_reason")
        if finish == "content_filter":
            raise LLMRefusal(f"{self.provider} declined the request (content_filter).")
        if finish == "length":
            raise LLMError("Model output hit max_tokens; raise max_tokens for this call.")
        text = _THINK.sub("", (choice.get("message") or {}).get("content") or "").strip()
        u = data.get("usage") or {}
        usage = Usage(
            model=data.get("model") or model,
            provider=self.provider,
            input_tokens=int(u.get("prompt_tokens") or 0),
            output_tokens=int(u.get("completion_tokens") or 0),
            latency_ms=int((time.perf_counter() - started) * 1000),
        )
        return text, usage

    # -- LLM protocol ----------------------------------------------------------------

    def generate(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int = 2048
    ) -> LLMResult:
        messages = [
            {"role": "system", "content": system},
            {"role": "user", "content": _to_openai_content(prompt)},
        ]
        text, usage = self._complete(messages, tier, max_tokens, want_json=False)
        return LLMResult(text=text, usage=usage)

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]:
        schema_json = json.dumps(schema.model_json_schema())
        messages: list[dict[str, Any]] = [
            {
                "role": "system",
                "content": f"{system}\n\nReply with only a JSON object (no prose, no code "
                f"fences) that matches this JSON Schema:\n{schema_json}",
            },
            {"role": "user", "content": _to_openai_content(prompt)},
        ]
        total: Usage | None = None
        last_error: Exception | None = None
        for _attempt in range(2):
            text, usage = self._complete(messages, tier, max_tokens, want_json=True)
            total = usage if total is None else _add(total, usage)
            try:
                return schema.model_validate_json(_extract_json(text)), total
            except pydantic.ValidationError as exc:
                last_error = exc
                messages += [
                    {"role": "assistant", "content": text},
                    {
                        "role": "user",
                        "content": f"That JSON did not match the schema:\n{exc}\n"
                        "Reply again with only the corrected JSON object.",
                    },
                ]
        raise LLMError(f"Structured output did not match {schema.__name__}: {last_error}")


class FallbackLLM:
    """Try each backend in order; move on when one is rate-limited, down or misbehaving."""

    def __init__(self, backends: list[OpenAICompatLLM]) -> None:
        if not backends:
            raise ValueError("FallbackLLM needs at least one backend")
        self.backends = backends
        self.provider = "+".join(b.provider for b in backends)
        self.supports_vision = any(b.supports_vision for b in backends)
        # Only the last backend waits out a 429; the others hand over straight away.
        for b in backends[:-1]:
            b.rate_limit_wait = 0.0

    def model_for(self, tier: Tier) -> str:
        return "|".join(f"{b.provider}:{b.model_for(tier)}" for b in self.backends)

    def _run(self, prompt: str | list, call: Any) -> Any:
        candidates = self.backends
        if prompt_images(prompt):
            candidates = [b for b in self.backends if b.supports_vision]
            if not candidates:
                raise LLMError("No configured backend can read images.")
        last: Exception | None = None
        for backend in candidates:
            try:
                return call(backend)
            except LLMRefusal:
                raise
            except (BackendUnavailable, LLMError) as exc:
                log.warning("AI backend %s failed, trying the next one: %s", backend.provider, exc)
                last = exc
        raise last or LLMError("No backend was tried.")

    def generate(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int = 2048
    ) -> LLMResult:
        return self._run(
            prompt,
            lambda b: b.generate(system=system, prompt=prompt, tier=tier, max_tokens=max_tokens),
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
        return self._run(
            prompt,
            lambda b: b.generate_json(
                system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
            ),
        )


def _retry_after(res: Any, default: float) -> float:
    try:
        return max(float(res.headers.get("retry-after", default)), 0.0)
    except ValueError:
        return default


def _add(a: Usage, b: Usage) -> Usage:
    return Usage(
        model=b.model,
        provider=b.provider,
        input_tokens=a.input_tokens + b.input_tokens,
        output_tokens=a.output_tokens + b.output_tokens,
        latency_ms=a.latency_ms + b.latency_ms,
    )

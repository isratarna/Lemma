"""Provider-neutral interfaces for the AI layer.

Other packages (verifier, learning, ingest) code against ``LLM`` and ``Embedder``
structurally; ``ClaudeLLM`` / ``FakeLLM`` and ``VoyageEmbedder`` / ``LocalEmbedder`` are the
implementations. ``prompt`` may be a plain string or a list of Messages-API content blocks,
e.g. ``[image_block(png_bytes), {"type": "text", "text": "..."}]`` for vision.
"""

import base64
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel

Tier = Literal["fast", "smart"]
InputType = Literal["document", "query"]


@dataclass
class Usage:
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    provider: str = "unknown"
    # True when served from the content-hash result cache (no API call was made).
    cache_hit: bool = False


@dataclass
class LLMResult:
    text: str
    usage: Usage


@runtime_checkable
class LLM(Protocol):
    def generate(
        self,
        *,
        system: str,
        prompt: str | list,
        tier: Tier,
        max_tokens: int = 2048,
    ) -> LLMResult: ...

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]: ...


class LLMError(RuntimeError):
    """A model call failed in a way retrying the same request won't fix."""


class LLMRefusal(LLMError):
    """The model declined the request (``stop_reason == "refusal"``)."""


class SpendCapExceeded(LLMError):
    """The configured LLM spend or uncached-call cap was reached."""


@dataclass
class EmbedResult:
    vectors: list[list[float]]
    usage: Usage = field(default_factory=lambda: Usage(model="unknown"))


@runtime_checkable
class Embedder(Protocol):
    #: Stored next to every vector; vectors from different ``name``s are never compared.
    name: str
    dim: int

    def embed(self, texts: list[str], *, input_type: InputType) -> EmbedResult: ...


def supports_vision(llm: Any) -> bool:
    """Whether ``llm`` can read image blocks. Implementations may set ``supports_vision``."""
    return bool(getattr(llm, "supports_vision", True))


def image_block(png: bytes, media_type: str = "image/png") -> dict[str, Any]:
    return {
        "type": "image",
        "source": {
            "type": "base64",
            "media_type": media_type,
            "data": base64.standard_b64encode(png).decode("ascii"),
        },
    }


def text_block(text: str) -> dict[str, Any]:
    return {"type": "text", "text": text}


def prompt_text(prompt: str | list) -> str:
    """All text in ``prompt`` (image blocks contribute nothing)."""
    if isinstance(prompt, str):
        return prompt
    parts: list[str] = []
    for block in prompt:
        if isinstance(block, str):
            parts.append(block)
        elif isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text", "")))
    return "\n".join(parts)


def prompt_images(prompt: str | list) -> list[dict[str, Any]]:
    if isinstance(prompt, str):
        return []
    return [b for b in prompt if isinstance(b, dict) and b.get("type") == "image"]

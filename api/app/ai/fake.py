"""Deterministic, offline ``LLM`` for tests and key-less local dev.

``generate_json`` fills any pydantic schema with plausible values derived from the prompt:
names and titles come from the prompt's most frequent keywords, descriptions are short
sentences built from them, and ``list[int]`` fields reuse the integers found in the prompt
(so "slide numbers" fields point at slides that exist). For a list of sub-models, the prompt's
integers are split into contiguous groups, one per item. Same input, same output.

``supports_vision`` is False by default, so the ingestion pipeline skips OCR. Tests that
exercise the OCR path construct ``FakeLLM(vision=True)``; image blocks are then answered with
canned text. Every call is appended to ``calls`` for assertions.
"""

import enum
import math
import re
import types
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime
from typing import Any, Literal, Union, get_args, get_origin

import annotated_types
from pydantic import BaseModel
from pydantic.fields import FieldInfo

from app.ai.base import LLMResult, Tier, Usage, prompt_images, prompt_text
from app.ai.text import keywords

NAME_FIELDS = {"name", "title", "label", "topic", "heading", "term"}
PROSE_FIELDS = {
    "description",
    "summary",
    "explanation",
    "rationale",
    "reason",
    "text",
    "answer",
    "feedback",
    "content",
    "body",
    "notes",
    "comment",
}

_INT_RE = re.compile(r"(?<![\w.])\d{1,6}(?![\w.])")


@dataclass
class _Ctx:
    keywords: list[str]
    ints: list[int]
    item: int = 0  # index of the current item in a list of sub-models
    of: int = 1  # number of items in that list


@dataclass
class FakeLLM:
    vision: bool = False
    provider: str = "fake"
    calls: list[dict[str, Any]] = field(default_factory=list)

    @property
    def supports_vision(self) -> bool:
        return self.vision

    def model_for(self, tier: Tier) -> str:
        return f"fake-{tier}"

    def _usage(self, tier: Tier, prompt: str | list, output: str) -> Usage:
        return Usage(
            model=self.model_for(tier),
            provider=self.provider,
            input_tokens=max(1, len(prompt_text(prompt)) // 4),
            output_tokens=max(1, len(output) // 4),
        )

    def generate(
        self, *, system: str, prompt: str | list, tier: Tier, max_tokens: int = 2048
    ) -> LLMResult:
        self.calls.append({"method": "generate", "system": system, "prompt": prompt, "tier": tier})
        text = prompt_text(prompt)
        if prompt_images(prompt) and self.vision:
            out = "Fake OCR text\nTranscribed content of the image region."
        else:
            kws = keywords(text, 6)
            out = "Summary: " + (", ".join(kws) if kws else "no content") + "."
        return LLMResult(text=out[: max_tokens * 4], usage=self._usage(tier, prompt, out))

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Usage]:
        self.calls.append(
            {
                "method": "generate_json",
                "system": system,
                "prompt": prompt,
                "tier": tier,
                "schema": schema,
            }
        )
        text = prompt_text(prompt)
        ints = list(dict.fromkeys(int(m) for m in _INT_RE.findall(text)))
        ctx = _Ctx(keywords=keywords(text, 40) or ["general"], ints=ints)
        obj = schema.model_validate(_fill_model(schema, ctx))
        return obj, self._usage(tier, prompt, obj.model_dump_json())


# -- schema filler ---------------------------------------------------------------------


def _fill_model(model: type[BaseModel], ctx: _Ctx) -> dict[str, Any]:
    return {
        name: _fill(info.annotation, info, name, ctx) for name, info in model.model_fields.items()
    }


def _bounds(info: FieldInfo | None) -> dict[str, float]:
    out: dict[str, float] = {}
    for m in info.metadata if info else []:
        for attr in ("ge", "gt", "le", "lt", "min_length", "max_length"):
            v = getattr(m, attr, None)
            if v is not None:
                out[attr] = v
        if isinstance(m, annotated_types.Len):
            out["min_length"] = m.min_length
            if m.max_length is not None:
                out["max_length"] = m.max_length
    return out


def _words(ctx: _Ctx, offset: int, n: int) -> list[str]:
    kws = ctx.keywords
    return [kws[(offset + j) % len(kws)] for j in range(n)]


def _fill_str(name: str, ctx: _Ctx, b: dict[str, float]) -> str:
    lname = name.lower()
    if lname in NAME_FIELDS or lname.endswith(("_name", "_title")):
        value = " ".join(w.capitalize() for w in _words(ctx, ctx.item * 2, 2))
    elif lname in PROSE_FIELDS or lname.endswith(("_description", "_summary")):
        w = _words(ctx, ctx.item * 2, 3)
        value = f"Covers {w[0]}, {w[1]} and {w[2]}."
    else:
        value = _words(ctx, ctx.item, 1)[0]
    if "min_length" in b and len(value) < b["min_length"]:
        value = value.ljust(int(b["min_length"]), ".")
    if "max_length" in b:
        value = value[: int(b["max_length"])]
    return value


def _fill_number(kind: type, b: dict[str, float]) -> float | int:
    lo = b.get("ge", b.get("gt"))
    hi = b.get("le", b.get("lt"))
    if kind is int:
        value: float = 1
        if lo is not None:
            value = max(value, math.ceil(lo) + (1 if "gt" in b and math.ceil(lo) == lo else 0))
        if hi is not None:
            value = min(value, math.floor(hi) - (1 if "lt" in b and math.floor(hi) == hi else 0))
        return int(value)
    value = 0.5
    if lo is not None and value <= lo:
        value = lo + (1.0 if hi is None else (hi - lo) / 2)
    if hi is not None and value >= hi:
        value = hi - (1.0 if lo is None else (hi - lo) / 2)
    return float(value)


def _list_len(b: dict[str, float], default: int) -> int:
    n = default
    if "min_length" in b:
        n = max(n, int(b["min_length"]))
    if "max_length" in b:
        n = min(n, int(b["max_length"]))
    return n


def _fill(ann: Any, info: FieldInfo | None, name: str, ctx: _Ctx) -> Any:  # noqa: PLR0912
    origin = get_origin(ann)
    b = _bounds(info)

    if origin in (Union, types.UnionType):
        args = [a for a in get_args(ann) if a is not type(None)]
        return _fill(args[0], info, name, ctx) if args else None
    if origin is Literal:
        return get_args(ann)[0]
    if origin in (list, set, frozenset, tuple) or ann in (list, set, tuple):
        args = get_args(ann)
        inner = args[0] if args else str
        if isinstance(inner, type) and issubclass(inner, BaseModel):
            default = max(1, math.ceil(len(ctx.ints) / 4)) if ctx.ints else 3
            n = _list_len(b, min(default, 8))
            items = []
            for i in range(n):
                sub = _Ctx(ctx.keywords, ctx.ints, item=i, of=n)
                items.append(_fill_model(inner, sub))
            return items
        if inner is int:
            if ctx.ints:
                total = len(ctx.ints)
                part = [v for j, v in enumerate(ctx.ints) if j * ctx.of // total == ctx.item]
                values = part or ctx.ints[:1]
            else:
                values = [ctx.item + 1]
            return values[: int(b["max_length"])] if "max_length" in b else values
        n = _list_len(b, 3)
        return [
            _fill(inner, None, name, _Ctx(ctx.keywords, ctx.ints, ctx.item * n + i, ctx.of))
            for i in range(n)
        ]
    if origin is dict or ann is dict:
        return {}
    if isinstance(ann, type):
        if issubclass(ann, BaseModel):
            return _fill_model(ann, ctx)
        if issubclass(ann, enum.Enum):
            return next(iter(ann)).value
        if ann is bool:
            return True
        if ann is int or ann is float:
            return _fill_number(ann, b)
        if ann is str:
            return _fill_str(name, ctx, b)
        if ann is uuid.UUID:
            return str(uuid.UUID(int=ctx.item + 1))
        if ann is datetime:
            return datetime(2026, 1, 1, tzinfo=UTC).isoformat()
        if ann is date:
            return "2026-01-01"
    return None

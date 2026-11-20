"""The slice of the LLM interface the verifier needs, declared structurally.

This mirrors ``app.ai.base.LLM`` without importing it, so the verifier stays a standalone
library: anything with matching ``generate`` / ``generate_json`` methods works, including the
test ``FakeLLM``.
"""

import dataclasses
from typing import Any, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, Field

Tier = Literal["fast", "smart"]


class LLMResultLike(Protocol):
    text: str
    usage: Any


@runtime_checkable
class LLM(Protocol):
    def generate(
        self,
        *,
        system: str,
        prompt: str | list,
        tier: Tier,
        max_tokens: int = 2048,
    ) -> LLMResultLike: ...

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: Tier,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, Any]: ...


def _numeric_fields(usage: Any) -> dict[str, float]:
    if usage is None:
        return {}
    if isinstance(usage, BaseModel):
        data = usage.model_dump()
    elif dataclasses.is_dataclass(usage) and not isinstance(usage, type):
        data = dataclasses.asdict(usage)
    elif isinstance(usage, dict):
        data = usage
    else:
        data = {k: v for k, v in vars(usage).items() if not k.startswith("_")}
    return {k: v for k, v in data.items() if isinstance(v, int | float) and not isinstance(v, bool)}


class UsageTotal(BaseModel):
    """Running sum of every LLM call the verifier made.

    ``totals`` sums whatever numeric fields the provider's ``Usage`` exposes
    (``input_tokens``, ``output_tokens``, ``cost_usd``, ``latency_ms``, ...), so it works with
    any usage shape.
    """

    calls: int = 0
    totals: dict[str, float] = Field(default_factory=dict)

    def add(self, usage: Any) -> None:
        self.calls += 1
        for k, v in _numeric_fields(usage).items():
            self.totals[k] = self.totals.get(k, 0) + v

    def merge(self, other: "UsageTotal") -> None:
        self.calls += other.calls
        for k, v in other.totals.items():
            self.totals[k] = self.totals.get(k, 0) + v

    @property
    def input_tokens(self) -> int:
        return int(self.totals.get("input_tokens", 0))

    @property
    def output_tokens(self) -> int:
        return int(self.totals.get("output_tokens", 0))

    @property
    def cost_usd(self) -> float:
        return float(self.totals.get("cost_usd", 0.0))


def generate_structured[M: BaseModel](
    llm: LLM,
    *,
    system: str,
    prompt: str,
    schema: type[M],
    tier: Tier,
    usage: UsageTotal,
    max_tokens: int = 2048,
) -> M:
    """Call ``llm.generate_json`` and coerce the result to ``schema``; record usage."""
    result, call_usage = llm.generate_json(
        system=system, prompt=prompt, schema=schema, tier=tier, max_tokens=max_tokens
    )
    usage.add(call_usage)
    if isinstance(result, schema):
        return result
    if isinstance(result, BaseModel):
        return schema.model_validate(result.model_dump())
    return schema.model_validate(result)

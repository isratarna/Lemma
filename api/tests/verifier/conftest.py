"""Fixtures for the verifier tests: a scripted fake LLM and sandboxes."""

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import pytest
from pydantic import BaseModel

from app.verifier.config import VerifierSettings
from app.verifier.sandbox.base import SandboxResult
from app.verifier.sandbox.local import LocalSubprocessSandbox
from app.verifier.verify import SolutionProgram


@dataclass
class FakeUsage:
    model: str = "fake"
    input_tokens: int = 100
    output_tokens: int = 50
    cost_usd: float = 0.001
    cache_hit: bool = False


@dataclass
class FakeResult:
    text: str
    usage: FakeUsage = field(default_factory=FakeUsage)


Responder = BaseModel | dict | Callable[[str, str, type[BaseModel]], BaseModel | dict]


class FakeLLM:
    """Returns canned structured outputs in order, recording every call.

    Each scripted item is a model instance, a dict (validated against the requested
    schema), or a callable ``(system, prompt, schema) -> model | dict``.
    """

    def __init__(self, script: list[Responder]) -> None:
        self.script = list(script)
        self.calls: list[dict[str, Any]] = []

    def generate(self, *, system: str, prompt: str | list, tier: str, max_tokens: int = 2048):
        self.calls.append({"system": system, "prompt": prompt, "tier": tier, "schema": None})
        return FakeResult(text="")

    def generate_json(
        self,
        *,
        system: str,
        prompt: str | list,
        schema: type[BaseModel],
        tier: str,
        max_tokens: int = 2048,
    ) -> tuple[BaseModel, FakeUsage]:
        self.calls.append({"system": system, "prompt": prompt, "tier": tier, "schema": schema})
        if not self.script:
            raise AssertionError(f"FakeLLM ran out of scripted responses (call {len(self.calls)})")
        item = self.script.pop(0)
        if callable(item) and not isinstance(item, BaseModel):
            item = item(system, str(prompt), schema)
        if isinstance(item, dict):
            item = schema.model_validate(item)
        return item, FakeUsage()


def program(code: str, reason: str = "compute directly") -> SolutionProgram:
    return SolutionProgram(verifiable=True, reason=reason, code=code)


def prints(value: Any, unit: str | None = None, exact: Any = None) -> str:
    """Source of a program that prints the verifier JSON line."""
    return (
        "import json\n"
        f"print(json.dumps({{'value': {value!r}, 'unit': {unit!r}, 'exact': {exact!r}}}))\n"
    )


class FakeSandbox:
    """Runs nothing: maps code to canned results (default: echo a JSON line in the code)."""

    def __init__(self, results: dict[str, SandboxResult] | None = None) -> None:
        self.results = results or {}
        self.runs: list[str] = []

    def run(self, code: str, timeout_s: float = 10.0, mem_mb: int = 512) -> SandboxResult:
        self.runs.append(code)
        for marker, result in self.results.items():
            if marker in code:
                return result
        return SandboxResult(stdout="", stderr="no canned result", exit_code=1)


@pytest.fixture(scope="session")
def sandbox() -> LocalSubprocessSandbox:
    return LocalSubprocessSandbox(max_output_bytes=16 * 1024)


@pytest.fixture
def vsettings() -> VerifierSettings:
    # Explicit values so a developer's api/.env cannot change test behaviour.
    return VerifierSettings(
        _env_file=None,
        sandbox="local",
        timeout_s=20.0,
        mem_mb=1024,
        max_retries=2,
        rel_tol=1e-6,
        abs_tol=1e-12,
    )

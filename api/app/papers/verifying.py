"""Glue between the API's services and ``app.verifier`` (sandbox choice, settings, results).

Tests (or a deployment) can set ``services.verifier_sandbox`` to any object with the
``Sandbox.run`` method; otherwise ``app.verifier.get_sandbox()`` picks one from
``VERIFIER_SANDBOX``.
"""

import logging
import uuid
from dataclasses import dataclass
from typing import Any

from app.ai.tracking import TrackedLLM
from app.config import Settings
from app.services import Services
from app.verifier import (
    AnswerParseError,
    LocalSubprocessSandbox,
    Sandbox,
    SandboxError,
    get_sandbox,
    get_verifier_settings,
    parse_answer,
)
from app.verifier import verify_answer as _verify_answer
from app.verifier.verify import format_run_output

log = logging.getLogger(__name__)


def assert_safe_verifier_sandbox(settings: Settings) -> None:
    """Refuse ``LocalSubprocessSandbox`` when running a public/production deployment."""
    if (
        settings.environment == "production"
        and settings.verifier_enabled
        and get_verifier_settings().sandbox == "local"
    ):
        raise SandboxError(
            "LocalSubprocessSandbox is disallowed in production; set VERIFIER_SANDBOX=docker "
            "or VERIFIER_ENABLED=false."
        )


def sandbox_for(services: Services) -> Sandbox:
    sandbox = getattr(services, "verifier_sandbox", None)
    if sandbox is None:
        assert_safe_verifier_sandbox(services.settings)
        sandbox = get_sandbox()
        if services.settings.environment == "production" and isinstance(
            sandbox, LocalSubprocessSandbox
        ):
            raise SandboxError(
                "LocalSubprocessSandbox is disallowed in production; set VERIFIER_SANDBOX=docker "
                "or VERIFIER_ENABLED=false."
            )
        services.verifier_sandbox = sandbox  # type: ignore[attr-defined]
    return sandbox


def is_checkable(final_answer: str | None) -> bool:
    """A short final answer the verifier can compare (a number, expression or list)."""
    if not final_answer or not final_answer.strip():
        return False
    try:
        parse_answer(final_answer)
    except AnswerParseError:
        return False
    return True


@dataclass
class VerifierOutcome:
    enabled: bool
    verdict: str | None = None
    reason: str | None = None
    computed: str | None = None
    corrected: str | None = None
    detail: dict[str, Any] | None = None


def _trim(v: Any) -> dict[str, Any]:
    data = v.model_dump(mode="json")
    primary = data.get("primary") or {}
    return {
        "verdict": data["verdict"],
        "reason": data["reason"],
        "computed": data.get("computed"),
        "comparison": data.get("comparison"),
        "solutions_agree": data.get("solutions_agree"),
        "attempts": data.get("attempts"),
        "method": primary.get("reason"),
        "program": primary.get("program"),
        "output": format_run_output(v.primary),
        "usage": data.get("usage"),
        "duration_ms": data.get("duration_ms"),
        "prompt_version": data.get("prompt_version"),
    }


def verify_final(
    services: Services,
    *,
    course_id: uuid.UUID,
    question: str,
    final_answer: str | None,
    context: str | None,
    job_id: uuid.UUID | None = None,
    independent_check: bool | None = None,
) -> VerifierOutcome:
    """Run the verifier on a reference answer's final value, honouring VERIFIER_ENABLED."""
    settings = services.settings
    if not settings.verifier_enabled:
        return VerifierOutcome(enabled=False, reason="verifier disabled (VERIFIER_ENABLED=false)")
    if not is_checkable(final_answer):
        return VerifierOutcome(enabled=True, reason="no numeric or symbolic final answer to check")
    llm = TrackedLLM(
        services.llm, services.sessionmaker, purpose="verify", course_id=course_id, job_id=job_id
    )
    independent = (
        settings.verifier_independent_check if independent_check is None else independent_check
    )
    try:
        v = _verify_answer(
            question,
            final_answer,
            context,
            llm,
            sandbox_for(services),
            independent_check=independent,
        )
    except SandboxError as exc:
        log.warning("Verifier sandbox unavailable: %s", exc)
        return VerifierOutcome(
            enabled=True, verdict="unverifiable", reason=f"sandbox unavailable: {exc}"
        )
    computed = v.computed.display if v.computed else None
    corrected = v.corrected_answer() if v.verdict == "disagrees" else None
    return VerifierOutcome(
        enabled=True,
        verdict=v.verdict,
        reason=v.reason,
        computed=computed,
        corrected=corrected,
        detail=_trim(v),
    )

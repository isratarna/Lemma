"""Re-compute an answer with code and compare it with a candidate answer.

Flow of :func:`verify_answer`:

1. Parse the candidate. If it is not numeric/symbolic (prose, a proof, "see graph") the
   verdict is ``unverifiable`` straight away and no LLM call is made.
2. The LLM (tier ``smart``, structured output) writes a self-contained Python program that
   prints one JSON line ``{"value", "unit", "exact"}``. It never sees the candidate, so it
   cannot simply agree with it.
3. The program runs in the sandbox. A crash, timeout, oversized output or a missing/invalid
   JSON line is sent back to the LLM with the traceback, up to ``max_retries`` times.
4. Optionally a second program is written with a different-method prompt; if the two
   computed values disagree the verdict is ``unverifiable``.
5. The candidate is compared with the computed value (``answers.compare_answers``).
"""

import json
import re
import time
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.verifier import prompts
from app.verifier.answers import (
    Answer,
    AnswerParseError,
    Comparison,
    Tolerance,
    compare_answers,
    display,
    from_computed,
    parse_answer,
)
from app.verifier.config import VerifierSettings, get_verifier_settings
from app.verifier.llm import LLM, Tier, UsageTotal, generate_structured
from app.verifier.sandbox.base import Sandbox, SandboxResult

Verdict = Literal["agrees", "disagrees", "unverifiable"]
Approach = Literal["primary", "independent"]

_MAX_ERROR_CHARS = 3000
_FENCE = re.compile(r"^\s*```(?:python|py)?\s*\n(.*?)\n?```\s*$", re.DOTALL)


class SolutionProgram(BaseModel):
    """Structured output the LLM returns for each program it writes."""

    verifiable: bool = Field(
        description="False for proofs, sketches/plots, explanations or anything without a "
        "checkable numeric or symbolic final answer."
    )
    reason: str = Field(
        default="", description="One sentence: the method used, or why it is not verifiable."
    )
    code: str = Field(
        default="", description="The complete Python program; empty if not verifiable."
    )


class ComputedAnswer(BaseModel):
    """The JSON line a verification program printed, plus a readable form."""

    value: Any
    unit: str | None = None
    exact: Any = None
    display: str


class Attempt(BaseModel):
    number: int
    code: str
    result: SandboxResult
    #: Why the attempt was rejected; None for the successful attempt.
    error: str | None = None


class SolutionRun(BaseModel):
    approach: Approach
    verifiable: bool
    reason: str
    #: The last program written (the successful one when ``output`` is set).
    program: str | None = None
    output: ComputedAnswer | None = None
    attempts: list[Attempt] = Field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.output is not None


class Verification(BaseModel):
    verdict: Verdict
    reason: str
    question: str
    candidate: str | None
    computed: ComputedAnswer | None = None
    comparison: Comparison | None = None
    primary: SolutionRun | None = None
    independent: SolutionRun | None = None
    #: Whether the independent solution agreed with the primary one (None: not run/failed).
    solutions_agree: bool | None = None
    #: Total sandbox runs across both solutions.
    attempts: int = 0
    usage: UsageTotal = Field(default_factory=UsageTotal)
    duration_ms: int = 0
    prompt_version: str = prompts.PROMPT_VERSION

    def corrected_answer(self) -> str | None:
        """The answer to report after verification (used by the verifier-on eval arm).

        The candidate when it agrees or cannot be checked; the computed value when the
        candidate disagrees (or when there was no candidate).
        """
        if self.verdict == "disagrees" or (self.candidate is None and self.computed):
            return self.computed.display if self.computed else None
        return self.candidate


def _strip_fences(code: str) -> str:
    m = _FENCE.match(code)
    return m.group(1) if m else code


def _tail(text: str, limit: int = _MAX_ERROR_CHARS) -> str:
    text = text.strip()
    return text if len(text) <= limit else "...\n" + text[-limit:]


def format_run_output(run: SolutionRun | None, limit: int = 2000) -> str | None:
    """Stdout/stderr from the final sandbox attempt of ``run``, formatted concisely."""
    if run is None or not run.attempts:
        return None
    res = run.attempts[-1].result
    parts: list[str] = []
    if res.stdout and res.stdout.strip():
        parts.append(res.stdout.strip())
    if res.stderr and res.stderr.strip():
        parts.append(f"[stderr]\n{res.stderr.strip()}")
    if not parts:
        return None
    text = "\n".join(parts)
    return text if len(text) <= limit else text[: limit - 4] + "\n..."


def parse_program_output(stdout: str) -> tuple[ComputedAnswer, Answer]:
    """Find the last JSON object line with a ``value`` key and parse it."""
    for raw in reversed(stdout.strip().splitlines()):
        line = raw.strip()
        if not (line.startswith("{") and line.endswith("}")):
            continue
        try:
            data = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(data, dict) or "value" not in data:
            continue
        value, unit, exact = data.get("value"), data.get("unit"), data.get("exact")
        if value is None and exact is None:
            raise AnswerParseError('"value" is null')
        answer = from_computed(value, unit, exact)
        unit_s = unit if isinstance(unit, str) and unit.strip() else None
        return (
            ComputedAnswer(value=value, unit=unit_s, exact=exact, display=display(answer)),
            answer,
        )
    raise AnswerParseError('no JSON line with a "value" key in the output')


def _attempt_error(result: SandboxResult, timeout_s: float) -> str | None:
    if result.timed_out:
        return f"Timed out after {timeout_s:g} s (wall clock). Use a faster method."
    if result.output_truncated:
        return "Printed too much output and was stopped. Print only the final JSON line."
    if result.exit_code != 0:
        return f"Exit code {result.exit_code}.\n{_tail(result.stderr) or '(no stderr)'}"
    return None


def solve(
    question: str,
    context: str | None,
    llm: LLM,
    sandbox: Sandbox,
    *,
    approach: Approach = "primary",
    usage: UsageTotal,
    max_retries: int = 2,
    timeout_s: float = 10.0,
    mem_mb: int = 512,
    tier: Tier = "smart",
) -> tuple[SolutionRun, Answer | None]:
    """Write a program for ``question``, run it, and retry with the traceback on failure."""
    system = prompts.PRIMARY_SYSTEM if approach == "primary" else prompts.INDEPENDENT_SYSTEM
    prompt = prompts.question_prompt(question, context)
    run = SolutionRun(approach=approach, verifiable=True, reason="")
    for number in range(1, max_retries + 2):
        program = generate_structured(
            llm,
            system=system,
            prompt=prompt,
            schema=SolutionProgram,
            tier=tier,
            usage=usage,
            max_tokens=4096,
        )
        run.reason = program.reason
        if not program.verifiable:
            run.verifiable = False
            return run, None
        code = _strip_fences(program.code)
        run.program = code
        if not code.strip():
            error = "The program was empty."
            result = SandboxResult(stdout="", stderr="", exit_code=None)
        else:
            result = sandbox.run(code, timeout_s=timeout_s, mem_mb=mem_mb)
            error = _attempt_error(result, timeout_s)
        answer: Answer | None = None
        if error is None:
            try:
                output, answer = parse_program_output(result.stdout)
            except AnswerParseError as exc:
                error = f"Could not read the result: {exc}.\nOutput was:\n{_tail(result.stdout)}"
            else:
                run.output = output
        run.attempts.append(Attempt(number=number, code=code, result=result, error=error))
        if error is None:
            return run, answer
        prompt = prompts.retry_prompt(question, context, code, error)
    return run, None


def verify_answer(
    question: str,
    candidate: str | None,
    context: str | None,
    llm: LLM,
    sandbox: Sandbox,
    *,
    independent_check: bool = False,
    tolerance: Tolerance | None = None,
    max_retries: int | None = None,
    timeout_s: float | None = None,
    mem_mb: int | None = None,
    tier: Tier = "smart",
    settings: VerifierSettings | None = None,
) -> Verification:
    """Re-compute the answer to ``question`` and judge ``candidate`` against it.

    ``context`` is optional supporting text (e.g. the slide the question came from).
    LLM and sandbox infrastructure errors propagate; everything about the *answer* is
    reported in the returned :class:`Verification`.
    """
    s = settings or get_verifier_settings()
    tol = tolerance or Tolerance(rel=s.rel_tol, abs=s.abs_tol)
    retries = s.max_retries if max_retries is None else max_retries
    t_s = s.timeout_s if timeout_s is None else timeout_s
    m_mb = s.mem_mb if mem_mb is None else mem_mb
    start = time.monotonic()
    usage = UsageTotal()

    def done(verdict: Verdict, reason: str, **kw: Any) -> Verification:
        runs = [r for r in (kw.get("primary"), kw.get("independent")) if r is not None]
        return Verification(
            verdict=verdict,
            reason=reason,
            question=question,
            candidate=candidate,
            usage=usage,
            attempts=sum(len(r.attempts) for r in runs),
            duration_ms=int((time.monotonic() - start) * 1000),
            **kw,
        )

    cand: Answer | None = None
    if candidate is not None:
        try:
            cand = parse_answer(candidate)
        except AnswerParseError as exc:
            return done(
                "unverifiable", f"the candidate is not a numeric or symbolic answer ({exc})"
            )

    common = {
        "usage": usage,
        "max_retries": retries,
        "timeout_s": t_s,
        "mem_mb": m_mb,
        "tier": tier,
    }
    primary, ref = solve(question, context, llm, sandbox, approach="primary", **common)
    if not primary.verifiable:
        return done(
            "unverifiable", f"not checkable by computation: {primary.reason}", primary=primary
        )
    if ref is None:
        return done(
            "unverifiable",
            f"the verification program failed after {len(primary.attempts)} attempt(s)",
            primary=primary,
        )

    independent: SolutionRun | None = None
    agree: bool | None = None
    if independent_check:
        independent, ref2 = solve(question, context, llm, sandbox, approach="independent", **common)
        if ref2 is not None:
            cross = compare_answers(
                ref2, ref, Tolerance(rel=max(tol.rel, 1e-6), abs=tol.abs, allow_rounding=False)
            )
            agree = cross.match
            if agree is not True:
                return done(
                    "unverifiable",
                    f"two independent computations disagree ({cross.reason})",
                    computed=primary.output,
                    primary=primary,
                    independent=independent,
                    solutions_agree=agree,
                )

    extra = {
        "computed": primary.output,
        "primary": primary,
        "independent": independent,
        "solutions_agree": agree,
    }
    if cand is None:
        return done("unverifiable", "no candidate answer given; computed value only", **extra)
    comparison = compare_answers(cand, ref, tol)
    if comparison.match is True:
        return done("agrees", comparison.reason, comparison=comparison, **extra)
    if comparison.match is False:
        return done("disagrees", comparison.reason, comparison=comparison, **extra)
    return done("unverifiable", comparison.reason, comparison=comparison, **extra)

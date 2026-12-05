"""Flag worked numerical examples on slides whose stated result is wrong.

:func:`check_slide_example` asks the LLM to extract worked numerical claims from a slide
(claim, stated value, inputs, and a self-contained question), re-computes each through the
same path as :func:`verify_answer` with the stated value as the candidate, and turns every
``disagrees`` verdict into a :class:`SlideIssue` for the slide errata list.
"""

import time

from pydantic import BaseModel, Field

from app.verifier import prompts
from app.verifier.answers import Tolerance
from app.verifier.config import VerifierSettings
from app.verifier.llm import LLM, Tier, UsageTotal, generate_structured
from app.verifier.sandbox.base import Sandbox
from app.verifier.verify import Verification, format_run_output, verify_answer

DEFAULT_MAX_CLAIMS = 8


class ExtractedClaim(BaseModel):
    claim: str = Field(description="The worked claim, quoted or closely paraphrased.")
    stated_value: str = Field(description="The final value exactly as the slide writes it.")
    inputs: list[str] = Field(default_factory=list, description="Given values it depends on.")
    question: str = Field(
        description="Self-contained question with every input, not revealing the value."
    )


class ExtractedClaims(BaseModel):
    claims: list[ExtractedClaim] = Field(default_factory=list)


class SlideIssue(BaseModel):
    claim: str
    stated: str
    computed: str
    explanation: str
    #: 0..1, how sure we are that the slide (not the verifier) is wrong.
    confidence: float
    inputs: list[str] = Field(default_factory=list)
    program: str | None = None
    output: str | None = None


class ClaimCheck(BaseModel):
    claim: ExtractedClaim
    verification: Verification


class SlideCheck(BaseModel):
    claims: list[ClaimCheck]
    issues: list[SlideIssue]
    usage: UsageTotal
    duration_ms: int


def _confidence(v: Verification) -> float:
    """Heuristic: how likely the slide is really wrong given a ``disagrees`` verdict."""
    score = 0.6
    if v.solutions_agree is True:
        score += 0.25  # two different methods produced the same value
    if v.primary is not None and len(v.primary.attempts) == 1:
        score += 0.05  # the first program ran cleanly
    rel = v.comparison.rel_error if v.comparison else None
    if rel is not None:
        if rel < 0.02:
            score -= 0.2
        elif rel > 0.1:
            score += 0.05
    if v.comparison and "unit" in v.comparison.reason:
        score -= 0.1  # unit handling is the parser's weakest point
    return round(min(0.95, max(0.05, score)), 2)


def _explanation(claim: ExtractedClaim, v: Verification) -> str:
    computed = v.computed.display if v.computed else "?"
    text = f"The slide states {claim.stated_value}, but re-computing gives {computed}"
    if v.comparison and v.comparison.rel_error is not None:
        text += f" (relative difference {v.comparison.rel_error:.2%})"
    text += "."
    if v.primary and v.primary.reason:
        text += f" Method: {v.primary.reason}"
    if v.solutions_agree:
        text += " An independent second method gave the same value."
    return text


def check_slide(
    slide_text: str,
    llm: LLM,
    sandbox: Sandbox,
    *,
    independent_check: bool = True,
    max_claims: int = DEFAULT_MAX_CLAIMS,
    extract_tier: Tier = "fast",
    tolerance: Tolerance | None = None,
    settings: VerifierSettings | None = None,
) -> SlideCheck:
    """Extract and check every worked numerical claim on one slide (full detail)."""
    start = time.monotonic()
    usage = UsageTotal()
    checks: list[ClaimCheck] = []
    issues: list[SlideIssue] = []
    if slide_text.strip():
        extracted = generate_structured(
            llm,
            system=prompts.EXTRACT_SYSTEM.format(max_claims=max_claims),
            prompt=prompts.slide_prompt(slide_text),
            schema=ExtractedClaims,
            tier=extract_tier,
            usage=usage,
        )
        for claim in extracted.claims[:max_claims]:
            if not claim.question.strip() or not claim.stated_value.strip():
                continue
            v = verify_answer(
                claim.question,
                claim.stated_value,
                slide_text,
                llm,
                sandbox,
                independent_check=independent_check,
                tolerance=tolerance,
                settings=settings,
            )
            usage.merge(v.usage)
            checks.append(ClaimCheck(claim=claim, verification=v))
            if v.verdict == "disagrees":
                issues.append(
                    SlideIssue(
                        claim=claim.claim,
                        stated=claim.stated_value,
                        computed=v.computed.display if v.computed else "",
                        explanation=_explanation(claim, v),
                        confidence=_confidence(v),
                        inputs=claim.inputs,
                        program=v.primary.program if v.primary else None,
                        output=format_run_output(v.primary),
                    )
                )
    return SlideCheck(
        claims=checks,
        issues=issues,
        usage=usage,
        duration_ms=int((time.monotonic() - start) * 1000),
    )


def check_slide_example(
    slide_text: str,
    llm: LLM,
    sandbox: Sandbox,
    **kwargs,
) -> list[SlideIssue]:
    """Return the slide's worked numerical claims whose stated value is wrong.

    Keyword arguments are those of :func:`check_slide` (``independent_check`` defaults to
    True here, because a flagged slide error is shown to students).
    """
    return check_slide(slide_text, llm, sandbox, **kwargs).issues

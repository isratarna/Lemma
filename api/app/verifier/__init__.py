"""Answer verifier: re-compute numerical answers with code and flag wrong slide examples.

A pure library (no database, no routes). See ``README.md`` in this package.
"""

from app.verifier.answers import (
    Answer,
    AnswerList,
    AnswerParseError,
    AnswerParts,
    Comparison,
    Quantity,
    Tolerance,
    compare_answers,
    parse_answer,
)
from app.verifier.config import VerifierSettings, get_verifier_settings
from app.verifier.llm import LLM, UsageTotal
from app.verifier.sandbox import (
    DockerSandbox,
    LocalSubprocessSandbox,
    Sandbox,
    SandboxError,
    SandboxResult,
    get_sandbox,
)
from app.verifier.slides import SlideCheck, SlideIssue, check_slide, check_slide_example
from app.verifier.verify import (
    Attempt,
    ComputedAnswer,
    SolutionRun,
    Verification,
    verify_answer,
)

__all__ = [
    "LLM",
    "Answer",
    "AnswerList",
    "AnswerParseError",
    "AnswerParts",
    "Attempt",
    "Comparison",
    "ComputedAnswer",
    "DockerSandbox",
    "LocalSubprocessSandbox",
    "Quantity",
    "Sandbox",
    "SandboxError",
    "SandboxResult",
    "SlideCheck",
    "SlideIssue",
    "SolutionRun",
    "Tolerance",
    "UsageTotal",
    "Verification",
    "VerifierSettings",
    "check_slide",
    "check_slide_example",
    "compare_answers",
    "get_sandbox",
    "get_verifier_settings",
    "parse_answer",
    "verify_answer",
]

"""Coverage: the share of slides the generated notes cite (target 100%), from the app's own
coverage report, which is computed in code from the current slides."""

from typing import Any

from app.notes.generate import course_coverage, generate_notes
from eval.context import EvalContext
from eval.metrics import pct, ratio
from eval.stages import skipped


def _label(gap_slide: Any) -> str:
    return f"#{gap_slide.number} {gap_slide.title or ''}".strip()


def run(ctx: EvalContext) -> dict[str, Any]:
    if ctx.options.generate_notes:
        generate_notes(ctx.services, ctx.course_id)
    report = course_coverage(ctx.services, ctx.course_id)
    if not report.generated:
        return skipped(
            "The course has no study notes yet. Generate them (in the app, or with "
            "--generate-notes) and run again."
        )
    cited = len(report.cited)
    return {
        "status": "ok",
        "total_slides": report.total_slides,
        "slides_with_text": report.slides_with_text,
        "cited": cited,
        "percent_cited": report.percent_cited,
        "skipped_with_reason": len(report.skipped),
        "no_text": len(report.no_text),
        "missing": len(report.missing),
        # Cited, or deliberately skipped with a reason shown to the student: nothing silent.
        "percent_accounted_for": pct(ratio(cited + len(report.skipped), report.slides_with_text)),
        "complete": report.complete,
        "invalid_citations_dropped": report.invalid_citations_dropped,
        "missing_slides": [_label(g.slide) for g in report.missing],
        "skipped_slides": [{"slide": _label(g.slide), "reason": g.reason} for g in report.skipped],
    }

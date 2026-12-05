"""Slide errata: run ``app.verifier.check_slide`` over a deck and store what it disputes.

Only slides with a digit in their text are sent (a slide with no numbers has no worked
numerical claim to check), and a slide whose ``content_hash`` is unchanged since its last
check is skipped unless ``force``. The verifier's independent second solution is on, because
a flagged error is shown to students and sent to the lecturer.
"""

import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from sqlalchemy import delete, select

from app.ai.tracking import TrackedLLM
from app.models import Document, Slide, SlideCheck, SlideIssueRow, utcnow
from app.papers.verifying import sandbox_for
from app.services import Services
from app.verifier import SandboxError, check_slide

log = logging.getLogger(__name__)

_DIGIT = re.compile(r"\d")


@dataclass
class CheckResult:
    slides: int
    checked: int
    skipped_unchanged: int
    claims: int
    issues: int


def check_document(
    services: Services,
    document_id: uuid.UUID,
    *,
    force: bool = False,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> CheckResult:
    with services.sessionmaker() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise LookupError(f"document {document_id} not found")
        course_id = document.course_id
        slides = list(
            session.scalars(
                select(Slide).where(Slide.document_id == document_id).order_by(Slide.number)
            )
        )
        checks = select(SlideCheck).where(SlideCheck.document_id == document_id)
        previous = {c.slide_id: c.content_hash for c in session.scalars(checks)}
        session.expunge_all()

    candidates = [s for s in slides if s.text.strip() and _DIGIT.search(s.text)]
    todo = [s for s in candidates if force or previous.get(s.id) != s.content_hash]
    skipped = len(candidates) - len(todo)
    llm = TrackedLLM(
        services.llm,
        services.sessionmaker,
        purpose="check_slides",
        course_id=course_id,
        document_id=document_id,
        job_id=job_id,
    )
    sandbox = sandbox_for(services)
    claims = issues = 0
    for i, slide in enumerate(todo, start=1):
        text = f"{slide.title or ''}\n{slide.text}".strip()
        try:
            check = check_slide(text, llm, sandbox, independent_check=True)
        except SandboxError as exc:
            log.warning("Slide check of %s stopped, sandbox unavailable: %s", document_id, exc)
            raise
        claims += len(check.claims)
        issues += len(check.issues)
        with services.sessionmaker() as session:
            session.execute(delete(SlideIssueRow).where(SlideIssueRow.slide_id == slide.id))
            session.add_all(
                SlideIssueRow(
                    slide_id=slide.id,
                    document_id=document_id,
                    course_id=course_id,
                    claim=issue.claim,
                    stated=issue.stated,
                    computed=issue.computed,
                    explanation=issue.explanation,
                    confidence=issue.confidence,
                    inputs=list(issue.inputs),
                    status="open",
                    dismissed=False,
                    program=issue.program,
                    output=issue.output,
                )
                for issue in check.issues
            )
            row = session.get(SlideCheck, slide.id)
            if row is None:
                row = SlideCheck(slide_id=slide.id, document_id=document_id)
                session.add(row)
            row.content_hash = slide.content_hash
            row.claims = len(check.claims)
            row.issues = len(check.issues)
            row.checked_at = utcnow()
            session.commit()
        if progress:
            progress(i / len(todo))
    return CheckResult(len(slides), len(todo), skipped, claims, issues)


def errata_markdown(course_title: str, items: list[dict], *, generated: str) -> str:
    """The errata list as Markdown, ready to paste into an email to the lecturer or TA."""
    lines = [f"# Possible errors in the slides: {course_title}", ""]
    if not items:
        lines += ["No numerical errors were found in the checked slides.", ""]
        return "\n".join(lines)
    lines += [
        f"{len(items)} worked example(s) where re-computing the result gives a different value. "
        "Each was re-computed twice by independent methods; please double-check before "
        "correcting.",
        "",
    ]
    current = None
    for item in items:
        if item["filename"] != current:
            current = item["filename"]
            lines += [f"## {current}", ""]
        title = f" ({item['slide_title']})" if item.get("slide_title") else ""
        lines.append(f"- **Slide {item['slide_number']}{title}, page {item['page']}**")
        lines.append(f"  - Claim: {item['claim']}")
        lines.append(f"  - Stated: `{item['stated']}`; re-computed: `{item['computed']}`")
        if item.get("inputs"):
            lines.append("  - Inputs: " + "; ".join(item["inputs"]))
        lines.append(f"  - Confidence: {round(item['confidence'] * 100)}%")
        lines.append("")
    lines.append(f"_Generated by Lemma on {generated}._")
    return "\n".join(lines)

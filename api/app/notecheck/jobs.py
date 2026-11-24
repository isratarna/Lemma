"""Job handler for the note checker (kind ``check_notes``), plus a helper to enqueue it."""

import uuid

from sqlalchemy.orm import Session

from app.jobs.queue import JobContext, enqueue, job_handler
from app.models import Document, Job
from app.notecheck.check import check_document
from app.services import Services

CHECK_NOTES = "check_notes"


@job_handler(CHECK_NOTES)
def _check(ctx: JobContext) -> None:
    if ctx.user_id is None or ctx.document_id is None:
        raise ValueError("check_notes jobs need a user and a document")
    check_document(
        ctx.services,
        user_id=ctx.user_id,
        document_id=ctx.document_id,
        pages=ctx.payload.get("pages"),
        sides=ctx.payload.get("sides"),
        job_id=ctx.job_id,
        progress=ctx.set_progress,
    )


def enqueue_note_check(
    session: Session,
    services: Services,
    document: Document,
    *,
    user_id: uuid.UUID,
    pages: list[int] | None,
    sides: list[str] | None,
) -> Job:
    """Queue a check of the document's pads. The caller dispatches it."""
    return enqueue(
        session,
        CHECK_NOTES,
        {"pages": pages, "sides": sides},
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=document.course_id,
        document_id=document.id,
    )

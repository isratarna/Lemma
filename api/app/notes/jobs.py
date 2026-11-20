"""Job handler for study-notes generation, plus a helper to enqueue it."""

import uuid

from sqlalchemy.orm import Session

from app.jobs.queue import JobContext, enqueue, job_handler
from app.models import Job
from app.notes.generate import generate_notes
from app.services import Services

GENERATE_NOTES = "generate_notes"


@job_handler(GENERATE_NOTES)
def _generate(ctx: JobContext) -> None:
    course_id = uuid.UUID(ctx.payload["course_id"])
    generate_notes(ctx.services, course_id, job_id=ctx.job_id, progress=ctx.set_progress)


def enqueue_notes(
    session: Session, services: Services, course_id: uuid.UUID, *, user_id: uuid.UUID | None
) -> Job:
    """Queue a notes generation (deduplicated per course). The caller dispatches it."""
    return enqueue(
        session,
        GENERATE_NOTES,
        {"course_id": str(course_id)},
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=course_id,
        dedupe=("queued",),
    )

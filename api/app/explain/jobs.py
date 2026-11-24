"""Job handler for explanation decks, plus a helper to enqueue one."""

import uuid

from sqlalchemy.orm import Session

from app.explain.generate import generate_explanation
from app.jobs.queue import JobContext, enqueue, job_handler
from app.models import Explanation, Job
from app.services import Services

GENERATE_EXPLANATION = "generate_explanation"


@job_handler(GENERATE_EXPLANATION)
def _generate(ctx: JobContext) -> None:
    explanation_id = uuid.UUID(ctx.payload["explanation_id"])
    generate_explanation(ctx.services, explanation_id, job_id=ctx.job_id, progress=ctx.set_progress)


def enqueue_explanation(
    session: Session, services: Services, explanation: Explanation, *, user_id: uuid.UUID | None
) -> Job:
    """Queue the generation of ``explanation`` and record the job on it. The caller
    dispatches it."""
    job = enqueue(
        session,
        GENERATE_EXPLANATION,
        {"explanation_id": str(explanation.id)},
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=explanation.course_id,
        document_id=explanation.document_id,
    )
    explanation.job_id = job.id
    session.commit()
    return job

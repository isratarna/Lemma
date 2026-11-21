"""The ``build_quiz`` job handler and its enqueue helper."""

import uuid

from sqlalchemy.orm import Session

from app.jobs.queue import JobContext, enqueue, job_handler
from app.models import Job, Quiz
from app.quiz.build import build_quiz, mark_failed
from app.services import Services

BUILD_QUIZ = "build_quiz"


@job_handler(BUILD_QUIZ)
def _build(ctx: JobContext) -> None:
    quiz_id = uuid.UUID(ctx.payload["quiz_id"])
    try:
        build_quiz(ctx.services, quiz_id, progress=ctx.set_progress)
    except Exception as exc:
        if ctx.is_last_attempt:
            mark_failed(ctx.services, quiz_id, f"{type(exc).__name__}: {exc}")
        raise


def enqueue_build(session: Session, services: Services, quiz: Quiz) -> Job:
    """Queue the build and link it to the quiz (committed). The caller dispatches it."""
    job = enqueue(
        session,
        BUILD_QUIZ,
        {"quiz_id": str(quiz.id)},
        max_attempts=services.settings.job_max_attempts,
        user_id=quiz.user_id,
        course_id=quiz.course_id,
    )
    quiz.job_id = job.id
    session.commit()
    return job

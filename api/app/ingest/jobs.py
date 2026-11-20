"""Job handlers for ingestion and topic extraction, plus helpers to enqueue them."""

import uuid

from fastapi import BackgroundTasks
from sqlalchemy.orm import Session

from app.convert import ConversionFailed
from app.ingest.pipeline import ingest_document, mark_failed
from app.ingest.topics import rebuild_topics
from app.jobs.queue import JobContext, dispatch, enqueue, job_handler
from app.models import Document, Job
from app.services import Services

INGEST_DOCUMENT = "ingest_document"
REBUILD_TOPICS = "rebuild_topics"


@job_handler(INGEST_DOCUMENT)
def _ingest(ctx: JobContext) -> None:
    document_id = uuid.UUID(ctx.payload["document_id"])
    try:
        ingest_document(ctx.services, document_id, job_id=ctx.job_id, progress=ctx.set_progress)
    except ConversionFailed as exc:
        # Deterministic (no converter installed, or LibreOffice can't read the file):
        # fail now instead of retrying. POST /documents/{id}/ingest runs it again.
        mark_failed(ctx.services, document_id, str(exc), final=True)
        ctx.attempt = ctx.max_attempts  # execute() then records the job as failed, no retry
        raise
    except Exception as exc:
        mark_failed(
            ctx.services,
            document_id,
            f"{type(exc).__name__}: {exc}",
            final=ctx.is_last_attempt,
        )
        raise
    with ctx.session() as session:
        document = session.get(Document, document_id)
        kind = document.kind if document else None
    if kind == "slides" and ctx.course_id is not None:
        with ctx.session() as session:
            job = enqueue_topics(session, ctx.services, ctx.course_id, user_id=ctx.user_id)
        dispatch(ctx.services, job.id)


@job_handler(REBUILD_TOPICS)
def _topics(ctx: JobContext) -> None:
    course_id = uuid.UUID(ctx.payload["course_id"])
    rebuild_topics(ctx.services, course_id, job_id=ctx.job_id)


def enqueue_ingest(
    session: Session,
    services: Services,
    document: Document,
    *,
    user_id: uuid.UUID | None,
    background: BackgroundTasks | None = None,
) -> Job:
    job = enqueue(
        session,
        INGEST_DOCUMENT,
        {"document_id": str(document.id)},
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=document.course_id,
        document_id=document.id,
        dedupe=("queued", "running"),
    )
    dispatch(services, job.id, background)
    return job


def enqueue_topics(
    session: Session,
    services: Services,
    course_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
) -> Job:
    """Queue a topic rebuild (deduplicated per course). The caller dispatches it."""
    return enqueue(
        session,
        REBUILD_TOPICS,
        {"course_id": str(course_id)},
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=course_id,
        # Not "running": a rebuild already in progress may predate the new slides.
        dedupe=("queued",),
    )

"""Job handlers for past papers and slide checks, plus helpers to enqueue them.

Chain: ``ingest_document`` (past paper) -> ``segment_paper`` -> ``map_questions``.
Reference answers (``generate_answers``) and slide checks (``check_slides``) are started
explicitly, since they cost smart-tier calls and sandbox runs.

The first link is added here, not in ``app.ingest.jobs``: the ``ingest_document`` handler is
wrapped so that, once a past paper is ingested, its segmentation is queued. Likewise
``rebuild_topics`` is wrapped to re-map the course's questions once the topics change (manual
labels are never touched). Import this module after ``app.ingest.jobs``
(``app.jobs.handlers`` does).
"""

import uuid
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ingest.jobs import INGEST_DOCUMENT, REBUILD_TOPICS
from app.jobs.queue import HANDLERS, JobContext, dispatch, enqueue, job_handler
from app.models import Document, Job, Question
from app.papers.answers import generate_answers
from app.papers.errata import check_document
from app.papers.mapping import map_questions
from app.papers.segment import segment_paper
from app.services import Services

SEGMENT_PAPER = "segment_paper"
MAP_QUESTIONS = "map_questions"
GENERATE_ANSWERS = "generate_answers"
CHECK_SLIDES = "check_slides"


def _uuids(values: Any) -> list[uuid.UUID] | None:
    return None if values is None else [uuid.UUID(v) for v in values]


_ingest_handler = HANDLERS[INGEST_DOCUMENT]


@job_handler(INGEST_DOCUMENT)
def _ingest_then_segment(ctx: JobContext) -> None:
    """``ingest_document``, then queue ``segment_paper`` when the document is a past paper."""
    _ingest_handler(ctx)
    document_id = uuid.UUID(ctx.payload["document_id"])
    with ctx.session() as session:
        document = session.get(Document, document_id)
        if document is None or document.kind != "past_paper":
            return
        job = enqueue_segment(
            session, ctx.services, document.course_id, document.id, user_id=ctx.user_id
        )
    dispatch(ctx.services, job.id)


_topics_handler = HANDLERS[REBUILD_TOPICS]


@job_handler(REBUILD_TOPICS)
def _topics_then_remap(ctx: JobContext) -> None:
    """``rebuild_topics``, then re-map the course's past-paper questions to the new topics."""
    _topics_handler(ctx)
    course_id = uuid.UUID(ctx.payload["course_id"])
    with ctx.session() as session:
        if session.scalar(select(Question.id).where(Question.course_id == course_id).limit(1)):
            job = enqueue_mapping(session, ctx.services, course_id, None, user_id=ctx.user_id)
        else:
            return
    dispatch(ctx.services, job.id)


@job_handler(SEGMENT_PAPER)
def _segment(ctx: JobContext) -> None:
    document_id = uuid.UUID(ctx.payload["document_id"])
    segment_paper(ctx.services, document_id, job_id=ctx.job_id, progress=ctx.set_progress)
    if ctx.payload.get("map", True) and ctx.course_id is not None:
        with ctx.session() as session:
            job = enqueue_mapping(
                session, ctx.services, ctx.course_id, document_id, user_id=ctx.user_id
            )
        dispatch(ctx.services, job.id)


@job_handler(MAP_QUESTIONS)
def _map(ctx: JobContext) -> None:
    doc = ctx.payload.get("document_id")
    map_questions(
        ctx.services,
        course_id=uuid.UUID(ctx.payload["course_id"]),
        document_id=uuid.UUID(doc) if doc else None,
        question_ids=_uuids(ctx.payload.get("question_ids")),
        job_id=ctx.job_id,
        progress=ctx.set_progress,
    )


@job_handler(GENERATE_ANSWERS)
def _answers(ctx: JobContext) -> None:
    doc = ctx.payload.get("document_id")
    generate_answers(
        ctx.services,
        course_id=uuid.UUID(ctx.payload["course_id"]),
        document_id=uuid.UUID(doc) if doc else None,
        question_ids=_uuids(ctx.payload.get("question_ids")),
        force=bool(ctx.payload.get("force", False)),
        job_id=ctx.job_id,
        progress=ctx.set_progress,
    )


@job_handler(CHECK_SLIDES)
def _check(ctx: JobContext) -> None:
    check_document(
        ctx.services,
        uuid.UUID(ctx.payload["document_id"]),
        force=bool(ctx.payload.get("force", False)),
        job_id=ctx.job_id,
        progress=ctx.set_progress,
    )


def _enqueue(
    session: Session,
    services: Services,
    kind: str,
    payload: dict[str, Any],
    *,
    user_id: uuid.UUID | None,
    course_id: uuid.UUID,
    document_id: uuid.UUID | None,
    dedupe: tuple[str, ...] = ("queued",),
) -> Job:
    return enqueue(
        session,
        kind,
        payload,
        max_attempts=services.settings.job_max_attempts,
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
        dedupe=dedupe,
    )


def enqueue_segment(
    session: Session,
    services: Services,
    course_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
) -> Job:
    """Queue a (re)segmentation; the caller dispatches it."""
    return _enqueue(
        session,
        services,
        SEGMENT_PAPER,
        {"document_id": str(document_id)},
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
    )


def enqueue_mapping(
    session: Session,
    services: Services,
    course_id: uuid.UUID,
    document_id: uuid.UUID | None,
    *,
    user_id: uuid.UUID | None,
    question_ids: list[uuid.UUID] | None = None,
) -> Job:
    payload: dict[str, Any] = {"course_id": str(course_id)}
    if document_id is not None:
        payload["document_id"] = str(document_id)
    if question_ids is not None:
        payload["question_ids"] = [str(q) for q in question_ids]
    return _enqueue(
        session,
        services,
        MAP_QUESTIONS,
        payload,
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
        dedupe=("queued",) if question_ids is None else (),
    )


def enqueue_answers(
    session: Session,
    services: Services,
    course_id: uuid.UUID,
    document_id: uuid.UUID | None,
    *,
    user_id: uuid.UUID | None,
    question_ids: list[uuid.UUID] | None = None,
    force: bool = False,
) -> Job:
    payload: dict[str, Any] = {"course_id": str(course_id), "force": force}
    if document_id is not None:
        payload["document_id"] = str(document_id)
    if question_ids is not None:
        payload["question_ids"] = [str(q) for q in question_ids]
    return _enqueue(
        session,
        services,
        GENERATE_ANSWERS,
        payload,
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
        # Per-question jobs differ by payload, so never merge them.
        dedupe=("queued",) if question_ids is None and not force else (),
    )


def enqueue_slide_check(
    session: Session,
    services: Services,
    course_id: uuid.UUID,
    document_id: uuid.UUID,
    *,
    user_id: uuid.UUID | None,
    force: bool = False,
) -> Job:
    return _enqueue(
        session,
        services,
        CHECK_SLIDES,
        {"document_id": str(document_id), "force": force},
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
        dedupe=("queued",) if not force else (),
    )

"""Ingestion, jobs, slides, topics, search and usage endpoints."""

import uuid
from collections import defaultdict
from typing import Annotated, Literal

import pymupdf
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, Response, status
from sqlalchemy import case, func, select

from app import schemas
from app.ai.search import search_course
from app.ai.tracking import record_usage
from app.db import DbSession
from app.deps import (
    CurrentUser,
    ServicesDep,
    StorageDep,
    get_owned_course,
    get_owned_document,
    not_found,
)
from app.ingest.jobs import enqueue_ingest, enqueue_topics
from app.jobs.queue import dispatch, retry
from app.models import Job, LLMCall, Slide, Topic, TopicSlide
from app.rate_limit import limit_ai_requests

router = APIRouter(tags=["ingestion"])


# -- documents -----------------------------------------------------------------------------


@router.post(
    "/documents/{document_id}/ingest",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def ingest(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    """(Re-)run ingestion. Returns the queued job, or the one already queued/running."""
    document = get_owned_document(db, user, document_id)
    job = enqueue_ingest(db, services, document, user_id=user.id, background=background)
    return schemas.Job.model_validate(job)


@router.get("/documents/{document_id}/slides")
def list_slides(document_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[schemas.Slide]:
    document = get_owned_document(db, user, document_id)
    slides = db.scalars(
        select(Slide).where(Slide.document_id == document.id).order_by(Slide.number)
    )
    return [schemas.Slide.model_validate(s) for s in slides]


@router.get("/slides/{slide_id}")
def get_slide(slide_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Slide:
    slide = db.get(Slide, slide_id)
    if slide is None:
        raise HTTPException(status_code=404, detail="Slide not found.")
    # Access is checked on the parent document (owner, or a demo course for reads).
    get_owned_document(db, user, slide.document_id)
    return schemas.Slide.model_validate(slide)


@router.get("/slides/{slide_id}/image")
def get_slide_image(
    slide_id: uuid.UUID, db: DbSession, user: CurrentUser, storage: StorageDep
) -> Response:
    """Render the slide's bounding-box crop from the document PDF as PNG."""
    slide = db.get(Slide, slide_id)
    if slide is None:
        raise HTTPException(status_code=404, detail="Slide not found.")
    document = get_owned_document(db, user, slide.document_id)
    if not storage.exists(document.storage_key):
        raise HTTPException(status_code=404, detail="PDF file not found.")
    local = storage.local_path(document.storage_key)
    if local is not None:
        doc = pymupdf.open(local)
    else:
        with storage.open(document.storage_key) as fh:
            doc = pymupdf.open(stream=fh.read(), filetype="pdf")
    try:
        page_idx = slide.page - 1
        if page_idx < 0 or page_idx >= len(doc):
            raise HTTPException(status_code=404, detail="Slide page out of range.")
        page = doc[page_idx]
        rect = page.rect
        x0, y0, x1, y1 = slide.bbox
        clip = pymupdf.Rect(
            rect.x0 + x0 * rect.width,
            rect.y0 + y0 * rect.height,
            rect.x0 + x1 * rect.width,
            rect.y0 + y1 * rect.height,
        )
        clip = clip & rect
        if clip.is_empty or clip.width <= 1 or clip.height <= 1:
            clip = rect
        scale = min(2.5, max(1.0, 960.0 / max(1.0, clip.width)))
        pix = page.get_pixmap(matrix=pymupdf.Matrix(scale, scale), clip=clip, alpha=False)
        png = pix.tobytes("png")
    finally:
        doc.close()
    return Response(
        content=png,
        media_type="image/png",
        headers={"Cache-Control": "private, max-age=3600"},
    )


# -- jobs ----------------------------------------------------------------------------------


def _owned_job(db: DbSession, user: CurrentUser, job_id: uuid.UUID) -> Job:
    job = db.scalar(select(Job).where(Job.id == job_id, Job.user_id == user.id))
    if job is None:
        raise not_found("Job")
    return job


@router.get("/jobs/{job_id}")
def get_job(job_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Job:
    return schemas.Job.model_validate(_owned_job(db, user, job_id))


@router.post("/jobs/{job_id}/retry", status_code=status.HTTP_202_ACCEPTED)
def retry_job(
    job_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    """Re-queue a failed job with a fresh set of attempts (409 unless it failed)."""
    job = _owned_job(db, user, job_id)
    if job.status != "failed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail=f"Job is {job.status}, not failed."
        )
    retry(db, job, services.settings.job_max_attempts)
    dispatch(services, job.id, background)
    return schemas.Job.model_validate(job)


# -- topics --------------------------------------------------------------------------------


@router.get("/courses/{course_id}/topics")
def list_topics(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> list[schemas.Topic]:
    course = get_owned_course(db, user, course_id)
    topics = list(
        db.scalars(select(Topic).where(Topic.course_id == course.id).order_by(Topic.order))
    )
    links: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    backfilled: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if topics:
        rows = db.execute(
            select(TopicSlide.topic_id, TopicSlide.slide_id, TopicSlide.source)
            .join(Slide, Slide.id == TopicSlide.slide_id)
            .where(TopicSlide.topic_id.in_([t.id for t in topics]))
            .order_by(Slide.document_id, Slide.number)
        )
        for topic_id, slide_id, source in rows:
            links[topic_id].append(slide_id)
            if source == "backfill":
                backfilled[topic_id].append(slide_id)
    return [
        schemas.Topic(
            id=t.id,
            course_id=t.course_id,
            name=t.name,
            description=t.description,
            order=t.order,
            slide_ids=links[t.id],
            backfilled_slide_ids=backfilled[t.id],
        )
        for t in topics
    ]


@router.post(
    "/courses/{course_id}/topics/rebuild",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def rebuild_topics(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    course = get_owned_course(db, user, course_id)
    job = enqueue_topics(db, services, course.id, user_id=user.id)
    dispatch(services, job.id, background)
    return schemas.Job.model_validate(job)


# -- search --------------------------------------------------------------------------------


@router.get("/courses/{course_id}/search", dependencies=[Depends(limit_ai_requests)])
def search(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    q: Annotated[str, Query(min_length=1, max_length=500)],
    k: Annotated[int, Query(ge=1, le=50)] = 10,
    kind: Literal["slides", "past_paper", "all"] = "slides",
) -> list[schemas.SearchHit]:
    course = get_owned_course(db, user, course_id)
    kinds = ("slides", "past_paper") if kind == "all" else (kind,)
    hits, usage = search_course(
        db,
        course_id=course.id,
        query=q,
        k=k,
        embedder=services.embedder,
        index=services.vectors,
        kinds=kinds,
    )
    if usage is not None and getattr(services.embedder, "provider", "local") != "local":
        record_usage(services.sessionmaker, usage, purpose="embed_query", course_id=course.id)
    return [
        schemas.SearchHit(
            slide=schemas.Slide.model_validate(h.slide), score=h.score, snippet=h.snippet
        )
        for h in hits
    ]


# -- usage ---------------------------------------------------------------------------------


@router.get("/courses/{course_id}/usage")
def usage(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.CourseUsage:
    """Cost, tokens and latency of every AI call for this course, plus job wall time."""
    course = get_owned_course(db, user, course_id)
    cols = (
        func.count(LLMCall.id),
        func.coalesce(func.sum(case((LLMCall.cache_hit.is_(True), 1), else_=0)), 0),
        func.coalesce(func.sum(LLMCall.input_tokens), 0),
        func.coalesce(func.sum(LLMCall.output_tokens), 0),
        func.coalesce(func.sum(LLMCall.cache_creation_input_tokens), 0),
        func.coalesce(func.sum(LLMCall.cache_read_input_tokens), 0),
        func.coalesce(func.sum(LLMCall.cost_usd), 0.0),
        func.coalesce(func.sum(LLMCall.latency_ms), 0),
    )

    def totals(row: tuple) -> dict:
        return {
            "calls": int(row[0]),
            "cache_hits": int(row[1]),
            "input_tokens": int(row[2]),
            "output_tokens": int(row[3]),
            "cache_creation_input_tokens": int(row[4]),
            "cache_read_input_tokens": int(row[5]),
            "cost_usd": round(float(row[6]), 6),
            "latency_ms": int(row[7]),
        }

    where = LLMCall.course_id == course.id
    total = db.execute(select(*cols).where(where)).one()
    by_purpose = db.execute(
        select(LLMCall.purpose, *cols)
        .where(where)
        .group_by(LLMCall.purpose)
        .order_by(LLMCall.purpose)
    ).all()
    by_model = db.execute(
        select(LLMCall.model, *cols).where(where).group_by(LLMCall.model).order_by(LLMCall.model)
    ).all()

    processing: dict[str, schemas.JobTime] = {}
    jobs = db.execute(
        select(Job.kind, Job.started_at, Job.finished_at).where(
            Job.course_id == course.id, Job.status == "done"
        )
    )
    for kind, started, finished in jobs:
        entry = processing.setdefault(kind, schemas.JobTime(jobs=0, seconds=0.0))
        entry.jobs += 1
        if started and finished:
            entry.seconds = round(entry.seconds + (finished - started).total_seconds(), 3)

    return schemas.CourseUsage(
        course_id=course.id,
        total=schemas.UsageTotals(**totals(tuple(total))),
        by_purpose=[schemas.PurposeUsage(purpose=r[0], **totals(tuple(r[1:]))) for r in by_purpose],
        by_model=[schemas.ModelUsage(model=r[0], **totals(tuple(r[1:]))) for r in by_model],
        processing=processing,
    )

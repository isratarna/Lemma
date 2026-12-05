"""Slide explanations: a slide deck re-explained in easier language, as PDF, HTML or PPTX."""

import uuid
from pathlib import PurePath

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Response, status
from fastapi.responses import StreamingResponse
from sqlalchemy import delete, select

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, ServicesDep, StorageDep, _missing, get_owned_course
from app.explain.generate import coverage_of
from app.explain.jobs import enqueue_explanation
from app.jobs.queue import dispatch
from app.models import Document, Explanation, Job, Slide, User
from app.rate_limit import limit_ai_requests
from app.routers.study_notes import _report

router = APIRouter(tags=["explanations"])

MEDIA_TYPES = {
    "pdf": "application/pdf",
    "html": "text/html; charset=utf-8",
    "pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
}


def _status(explanation: Explanation, job: Job | None) -> str:
    if explanation.finished_at is not None:
        return "done"
    if job is None:
        return "queued"
    # A finished job without output means the explanation was never written.
    return "failed" if job.status == "done" else job.status


def _summary(
    explanation: Explanation, source: Document, job: Job | None
) -> schemas.ExplanationSummary:
    return schemas.ExplanationSummary(
        id=explanation.id,
        course_id=explanation.course_id,
        document_id=explanation.document_id,
        document_filename=source.filename,
        output_document_id=explanation.output_document_id,
        style=explanation.style,  # type: ignore[arg-type]
        instructions=explanation.instructions,
        formats=explanation.formats,  # type: ignore[arg-type]
        status=_status(explanation, job),  # type: ignore[arg-type]
        job=schemas.Job.model_validate(job) if job is not None else None,
        slide_count=len(explanation.slides),
        issue_count=sum(len(s.get("issues", [])) for s in explanation.slides),
        created_at=explanation.created_at,
        finished_at=explanation.finished_at,
    )


def _get(db: DbSession, user: User, explanation_id: uuid.UUID) -> Explanation:
    explanation = db.get(Explanation, explanation_id)
    if explanation is None:
        raise _missing(user, "Explanation")
    get_owned_course(db, user, explanation.course_id)
    return explanation


def _job(db: DbSession, explanation: Explanation) -> Job | None:
    return db.get(Job, explanation.job_id) if explanation.job_id else None


@router.post(
    "/courses/{course_id}/explanations",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def create_explanation(
    course_id: uuid.UUID,
    body: schemas.ExplanationCreate,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.ExplanationSummary:
    """Explain one slide deck in the chosen style and formats. Returns the new explanation;
    follow ``job`` (GET /jobs/{id}) until it is done."""
    course = get_owned_course(db, user, course_id)
    source = db.get(Document, body.document_id)
    if source is None or source.course_id != course.id or source.kind != "slides":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Slide file not found in this course."
        )
    if source.status != "ready" or source.slide_count == 0:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This slide file is still being processed. Try again when it is ready.",
        )
    instructions = " ".join(body.instructions.split())
    if body.style == "custom" and not instructions:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Say how you want the slides explained.",
        )
    explanation = Explanation(
        course_id=course.id,
        document_id=source.id,
        style=body.style,
        instructions=instructions,
        formats=list(dict.fromkeys(body.formats)),
    )
    db.add(explanation)
    db.commit()
    job = enqueue_explanation(db, services, explanation, user_id=user.id)
    summary = _summary(explanation, source, job)
    dispatch(services, job.id, background)
    return summary


@router.get("/courses/{course_id}/explanations")
def list_explanations(
    course_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[schemas.ExplanationSummary]:
    """The course's explanations, newest first."""
    course = get_owned_course(db, user, course_id)
    rows = db.execute(
        select(Explanation, Document, Job)
        .join(Document, Document.id == Explanation.document_id)
        .outerjoin(Job, Job.id == Explanation.job_id)
        .where(Explanation.course_id == course.id)
        .order_by(Explanation.created_at.desc(), Explanation.id)
    ).all()
    return [_summary(e, d, j) for e, d, j in rows]


@router.get("/explanations/{explanation_id}")
def get_explanation(
    explanation_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> schemas.Explanation:
    """One explanation with its slides, the issues the checks found, and coverage: which
    original slides it explains, and every one it doesn't (with why)."""
    explanation = _get(db, user, explanation_id)
    source = db.get(Document, explanation.document_id)
    assert source is not None  # noqa: S101 - the FK cascades
    slides = list(
        db.scalars(select(Slide).where(Slide.document_id == source.id).order_by(Slide.number))
    )
    live = {str(s.id) for s in slides}
    out: list[schemas.ExplanationSlide] = []
    for item in explanation.slides:
        ids = [uuid.UUID(s) for s in item["slide_ids"] if s in live]
        out.append(
            schemas.ExplanationSlide.model_validate(
                {**item, "slide_ids": ids, "pages": item.get("pages", [])}
            )
        )
    summary = _summary(explanation, source, _job(db, explanation))
    return schemas.Explanation(
        **summary.model_dump(),
        slides=out,
        coverage=_report(explanation.course_id, coverage_of(slides, explanation)),
    )


@router.get(
    "/explanations/{explanation_id}/files/{fmt}",
    response_class=StreamingResponse,
    responses={200: {"content": {t.split(";")[0]: {} for t in MEDIA_TYPES.values()}}},
)
def download_explanation(
    explanation_id: uuid.UUID,
    fmt: schemas.ExplanationFormat,
    db: DbSession,
    user: CurrentUser,
    storage: StorageDep,
) -> StreamingResponse:
    """The explanation as a file to download (PDF, HTML or PowerPoint)."""
    explanation = _get(db, user, explanation_id)
    key = explanation.files.get(fmt)
    if key is None or not storage.exists(key):
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"This explanation has no {fmt.upper()} file."
            + ("" if explanation.finished_at else " It is still being written."),
        )
    source = db.get(Document, explanation.document_id)
    stem = PurePath(source.filename).stem if source else "slides"
    name = "".join(ch if ch.isascii() and ch not in '"\\' else "_" for ch in stem) or "slides"
    fh = storage.open(key)

    def chunks():
        try:
            while data := fh.read(1024 * 1024):
                yield data
        finally:
            fh.close()

    return StreamingResponse(
        chunks(),
        media_type=MEDIA_TYPES[fmt],
        headers={"Content-Disposition": f'attachment; filename="{name} (explained).{fmt}"'},
    )


@router.delete("/explanations/{explanation_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_explanation(
    explanation_id: uuid.UUID, db: DbSession, user: CurrentUser, storage: StorageDep
) -> Response:
    """Delete an explanation, its files and the notes written on it."""
    explanation = _get(db, user, explanation_id)
    keys = list(explanation.files.values())
    output_id = explanation.output_document_id
    db.delete(explanation)
    if output_id is not None:
        # A core delete, so the database cascades to the notes written on it.
        db.execute(delete(Document).where(Document.id == output_id))
    db.commit()
    for key in keys:
        storage.delete(key)
    return Response(status_code=status.HTTP_204_NO_CONTENT)

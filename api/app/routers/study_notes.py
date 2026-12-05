"""Generated study notes and the coverage report that proves which slides they use."""

import uuid

from fastapi import APIRouter, BackgroundTasks, Depends, status
from sqlalchemy import select

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, ServicesDep, get_owned_course
from app.jobs.queue import dispatch
from app.models import Document, NoteSection, Slide
from app.notes.coverage import CoverageReport, SlideGap, SlideInfo
from app.notes.generate import coverage_from_sections
from app.notes.jobs import enqueue_notes
from app.rate_limit import limit_ai_requests

router = APIRouter(prefix="/courses/{course_id}", tags=["study notes"])


def _course_slides(db: DbSession, course_id: uuid.UUID) -> list[Slide]:
    return list(
        db.scalars(
            select(Slide)
            .join(Document, Slide.document_id == Document.id)
            .where(Slide.course_id == course_id, Document.kind == "slides")
            .order_by(Document.created_at, Document.id, Slide.number)
        )
    )


def _sections(db: DbSession, course_id: uuid.UUID) -> list[NoteSection]:
    return list(
        db.scalars(
            select(NoteSection)
            .where(NoteSection.course_id == course_id)
            .order_by(NoteSection.order)
        )
    )


def _slide(info: SlideInfo) -> schemas.CoverageSlide:
    return schemas.CoverageSlide(
        slide_id=info.id, document_id=info.document_id, number=info.number, title=info.title
    )


def _gap(gap: SlideGap) -> schemas.CoverageSlide:
    return _slide(gap.slide).model_copy(update={"reason": gap.reason})


def _report(course_id: uuid.UUID, report: CoverageReport) -> schemas.Coverage:
    return schemas.Coverage(
        course_id=course_id,
        generated=report.generated,
        complete=report.complete,
        total_slides=report.total_slides,
        slides_with_text=report.slides_with_text,
        cited_slides=len(report.cited),
        percent_cited=report.percent_cited,
        skipped=[_gap(g) for g in report.skipped],
        no_text=[_gap(g) for g in report.no_text],
        missing=[_gap(g) for g in report.missing],
        invalid_citations_dropped=report.invalid_citations_dropped,
    )


@router.post(
    "/study-notes/generate",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def generate(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Job:
    """(Re)generate the course's study notes. Returns the queued job."""
    course = get_owned_course(db, user, course_id)
    job = enqueue_notes(db, services, course.id, user_id=user.id)
    dispatch(services, job.id, background)
    return schemas.Job.model_validate(job)


@router.get("/study-notes")
def get_notes(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.StudyNotes:
    course = get_owned_course(db, user, course_id)
    slides = _course_slides(db, course.id)
    sections = _sections(db, course.id)
    live = {s.id for s in slides}

    out: list[schemas.NoteSectionOut] = []
    for sec in sections:
        points = []
        for p in sec.points:
            ids = [uuid.UUID(s) for s in p["slide_ids"] if uuid.UUID(s) in live]
            # A point whose every cited slide was deleted is no longer grounded: hide it.
            if ids:
                points.append(schemas.NotePoint(text=p["text"], slide_ids=ids))
        skipped = [
            schemas.NoteSkip(slide_id=uuid.UUID(s["slide_id"]), reason=s["reason"])
            for s in sec.skipped
            if uuid.UUID(s["slide_id"]) in live
        ]
        out.append(
            schemas.NoteSectionOut(
                id=sec.id,
                topic_id=sec.topic_id,
                heading=sec.heading,
                order=sec.order,
                points=points,
                skipped=skipped,
            )
        )
    report = coverage_from_sections(slides, sections)
    return schemas.StudyNotes(
        course_id=course.id,
        generated_at=min((s.created_at for s in sections), default=None),
        sections=out,
        coverage=_report(course.id, report),
    )


@router.get("/coverage")
def coverage(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Coverage:
    """Which slides the study notes cite, and every slide they don't (with why)."""
    course = get_owned_course(db, user, course_id)
    report = coverage_from_sections(_course_slides(db, course.id), _sections(db, course.id))
    return _report(course.id, report)

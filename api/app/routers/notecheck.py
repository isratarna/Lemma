"""AI note checker API: start a check, read and dismiss feedback, course summary.

Feedback is read-only advice. Nothing here (or in ``app.notecheck``) writes to margin notes.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Query, status

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, ServicesDep, get_owned_course, get_owned_document, not_found
from app.jobs.queue import dispatch
from app.models import NoteFeedback
from app.notecheck import store
from app.notecheck.jobs import enqueue_note_check

router = APIRouter(tags=["note checker"])


@router.post("/documents/{document_id}/note-check", status_code=status.HTTP_202_ACCEPTED)
def check_notes(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
    body: schemas.NoteCheckRequest | None = None,
) -> schemas.Job:
    """Check the document's non-empty margin pads (all, or the given pages and sides).

    Returns the queued job (kind ``check_notes``). Re-checking a pad replaces its
    non-dismissed feedback. Demo courses are read-only, so this is 403 there.
    """
    document = get_owned_document(db, user, document_id)
    body = body or schemas.NoteCheckRequest()
    job = enqueue_note_check(
        db,
        services,
        document,
        user_id=user.id,
        pages=sorted(set(body.pages)) if body.pages is not None else None,
        sides=sorted(set(body.sides)) if body.sides is not None else None,
    )
    dispatch(services, job.id, background)
    return schemas.Job.model_validate(job)


@router.get("/documents/{document_id}/note-feedback")
def list_feedback(
    document_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    include_dismissed: Annotated[bool, Query()] = False,
) -> list[schemas.NoteFeedback]:
    document = get_owned_document(db, user, document_id)
    return store.list_feedback(db, user.id, document.id, include_dismissed=include_dismissed)


@router.patch("/note-feedback/{feedback_id}")
def update_feedback(
    feedback_id: uuid.UUID,
    body: schemas.NoteFeedbackUpdate,
    db: DbSession,
    user: CurrentUser,
) -> schemas.NoteFeedback:
    """Dismiss a finding (or bring it back). 404 unless it is the caller's own."""
    row = db.get(NoteFeedback, feedback_id)
    if row is None:
        raise not_found("Feedback")
    # Access rules (404 for someone else's course, 403 for a demo) come from the document.
    get_owned_document(db, user, row.document_id)
    if row.user_id != user.id:
        raise not_found("Feedback")
    row.dismissed = body.dismissed
    db.commit()
    return store.to_schema(row, store.current_hashes(db, [row.document_id]))


@router.get("/courses/{course_id}/note-feedback/summary")
def feedback_summary(
    course_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> schemas.NoteFeedbackSummary:
    course = get_owned_course(db, user, course_id)
    return store.summarise(db, user.id, course.id)

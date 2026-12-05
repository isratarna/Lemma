"""AI note checker API: start a check, read and dismiss feedback, course summary.

Feedback is read-only advice. Nothing here (or in ``app.notecheck``) writes to margin notes.
"""

import uuid
from typing import Annotated

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, Query, status
from sqlalchemy import select

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, ServicesDep, get_owned_course, get_owned_document, not_found
from app.jobs.queue import dispatch
from app.models import DocumentPage, NoteFeedback, utcnow
from app.notecheck import check as notecheck_check
from app.notecheck import store
from app.notecheck.hashing import is_empty, note_hash
from app.notecheck.ink import pad_size
from app.notecheck.jobs import enqueue_note_check
from app.rate_limit import limit_ai_requests

router = APIRouter(tags=["note checker"])


@router.post(
    "/documents/{document_id}/note-check",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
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


@router.post(
    "/documents/{document_id}/note-check/preview",
    dependencies=[Depends(limit_ai_requests)],
)
def preview_note_check(
    document_id: uuid.UUID,
    body: schemas.NoteCheckPreviewRequest,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
) -> list[schemas.NoteFeedback]:
    """Stateless single-page note check for read-only/demo visitors.

    Runs the exact same checker pipeline without writing to ``margin_notes``,
    ``note_feedback`` or ``cards``.
    """
    document = get_owned_document(db, user, document_id, write=False)
    if document.page_count > 0 and body.page > document.page_count:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Page {body.page} out of range (1..{document.page_count}).",
        )
    page_row = db.scalar(
        select(DocumentPage).where(
            DocumentPage.document_id == document.id, DocumentPage.page == body.page
        )
    )
    dims = pad_size(page_row.width, page_row.height) if page_row else pad_size(None, None)
    course_title, topic_names = notecheck_check._course_context(services, document.course_id)
    system = notecheck_check.build_system(course_title, topic_names)
    pads = [
        ("left", body.left_text or "", [s.model_dump() for s in body.left_strokes]),
        ("right", body.right_text or "", [s.model_dump() for s in body.right_strokes]),
    ]
    course_id = document.course_id
    doc_id = document.id
    user_id = user.id
    db.close()

    out: list[schemas.NoteFeedback] = []
    now = utcnow()
    for side, text, strokes in pads:
        if is_empty(text, strokes):
            continue
        pad = notecheck_check.Pad(
            document_id=doc_id,
            course_id=course_id,
            page=body.page,
            side=side,
            text=text,
            strokes=strokes,
            hash=note_hash(text, strokes),
            pad=dims,
        )
        kept, _dropped, ink, _refs = notecheck_check.check_pad(
            services, pad, user_id=user_id, system=system
        )
        notice = notecheck_check.ink_note(ink) if ink is not None else None
        if notice is not None:
            kept.append(notice)
        for g in kept:
            out.append(
                schemas.NoteFeedback(
                    id=uuid.uuid4(),
                    document_id=doc_id,
                    page=body.page,
                    side=side,  # type: ignore[arg-type]
                    status=g.status,  # type: ignore[arg-type]
                    severity=g.severity,  # type: ignore[arg-type]
                    quote=g.quote,
                    message=g.message,
                    suggestion=g.suggestion,
                    slide_ids=list(g.slide_ids),
                    confidence=g.confidence,
                    stale=False,
                    dismissed=False,
                    created_at=now,
                )
            )
    return out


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

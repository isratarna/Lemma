import uuid
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, get_owned_document
from app.models import MarginNote, utcnow

router = APIRouter(prefix="/documents/{document_id}", tags=["notes"])


@router.get("/notes")
def list_notes(
    document_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[schemas.MarginNote]:
    document = get_owned_document(db, user, document_id)
    notes = db.scalars(
        select(MarginNote)
        .where(MarginNote.document_id == document.id)
        .order_by(MarginNote.page, MarginNote.side)
    )
    return [schemas.MarginNote.model_validate(n) for n in notes]


def _apply(note: MarginNote, body: schemas.MarginNoteUpsert) -> None:
    note.text = body.text
    note.strokes = [s.model_dump() for s in body.strokes]
    note.updated_at = utcnow()


def _find(db: Session, document_id: uuid.UUID, page: int, side: str) -> MarginNote | None:
    return db.scalar(
        select(MarginNote).where(
            MarginNote.document_id == document_id,
            MarginNote.page == page,
            MarginNote.side == side,
        )
    )


@router.put("/pages/{page}/notes/{side}")
def upsert_note(
    document_id: uuid.UUID,
    page: Annotated[int, Path(ge=1, description="1-based page number")],
    side: schemas.Side,
    body: schemas.MarginNoteUpsert,
    db: DbSession,
    user: CurrentUser,
) -> schemas.MarginNote:
    """Create or overwrite the note for one margin of one page (autosave target)."""
    document = get_owned_document(db, user, document_id)
    if page > document.page_count:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Page {page} is out of range: document has {document.page_count} pages.",
        )

    note = _find(db, document.id, page, side)
    if note is None:
        note = MarginNote(document_id=document.id, page=page, side=side)
        _apply(note, body)
        db.add(note)
        try:
            db.commit()
        except IntegrityError:
            # Two autosaves raced to create the same note; the other one won, so update it.
            db.rollback()
            note = _find(db, document.id, page, side)
            if note is None:
                raise
            _apply(note, body)
            db.commit()
    else:
        _apply(note, body)
        db.commit()
    return schemas.MarginNote.model_validate(note)

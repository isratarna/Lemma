"""Reading feedback back: stale detection and the course summary. Read-only."""

import uuid
from collections.abc import Iterable

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import schemas
from app.models import Document, MarginNote, NoteCheck, NoteFeedback
from app.notecheck.hashing import note_hash

PadKey = tuple[uuid.UUID, int, str]

_SEVERITY_RANK = {"error": 0, "warning": 1, "info": 2}


def current_hashes(session: Session, document_ids: Iterable[uuid.UUID]) -> dict[PadKey, str]:
    """Hash of every existing pad (text + strokes) of the documents, as it is now."""
    ids = list(document_ids)
    if not ids:
        return {}
    rows = session.execute(
        select(
            MarginNote.document_id,
            MarginNote.page,
            MarginNote.side,
            MarginNote.text,
            MarginNote.strokes,
        ).where(MarginNote.document_id.in_(ids))
    ).all()
    return {
        (r.document_id, r.page, r.side): note_hash(r.text or "", [dict(s) for s in r.strokes or []])
        for r in rows
    }


def is_stale(row: NoteFeedback, hashes: dict[PadKey, str]) -> bool:
    """The note changed (or its pad is gone) since this feedback was produced."""
    current = hashes.get((row.document_id, row.page, row.side))
    if current is None:
        current = note_hash("", [])  # a pad that no longer exists reads as an empty note
    return row.note_hash != current


def to_schema(row: NoteFeedback, hashes: dict[PadKey, str]) -> schemas.NoteFeedback:
    return schemas.NoteFeedback(
        id=row.id,
        document_id=row.document_id,
        page=row.page,
        side=row.side,  # type: ignore[arg-type]
        status=row.status,  # type: ignore[arg-type]
        severity=row.severity,  # type: ignore[arg-type]
        quote=row.quote,
        message=row.message,
        suggestion=row.suggestion,
        slide_ids=[str(s) for s in row.slide_ids or []],
        confidence=row.confidence,
        stale=is_stale(row, hashes),
        dismissed=row.dismissed,
        created_at=row.created_at,
    )


def list_feedback(
    session: Session, user_id: uuid.UUID, document_id: uuid.UUID, *, include_dismissed: bool
) -> list[schemas.NoteFeedback]:
    query = select(NoteFeedback).where(
        NoteFeedback.user_id == user_id, NoteFeedback.document_id == document_id
    )
    if not include_dismissed:
        query = query.where(NoteFeedback.dismissed.is_(False))
    rows = list(session.scalars(query))
    rows.sort(
        key=lambda r: (
            r.page,
            r.side,
            _SEVERITY_RANK.get(r.severity, 3),
            r.created_at,
            str(r.id),
        )
    )
    hashes = current_hashes(session, [document_id])
    return [to_schema(r, hashes) for r in rows]


def summarise(
    session: Session, user_id: uuid.UUID, course_id: uuid.UUID
) -> schemas.NoteFeedbackSummary:
    doc_ids = list(session.scalars(select(Document.id).where(Document.course_id == course_id)))
    if not doc_ids:
        return schemas.NoteFeedbackSummary(
            checked_pads=0, issues=0, warnings=0, stale=0, by_document=[]
        )
    checked = (
        session.scalar(
            select(func.count())
            .select_from(NoteCheck)
            .where(NoteCheck.user_id == user_id, NoteCheck.document_id.in_(doc_ids))
        )
        or 0
    )
    rows = session.scalars(
        select(NoteFeedback).where(
            NoteFeedback.user_id == user_id,
            NoteFeedback.document_id.in_(doc_ids),
            NoteFeedback.dismissed.is_(False),
        )
    )
    hashes = current_hashes(session, doc_ids)
    issues = warnings = stale = 0
    per_doc: dict[uuid.UUID, list[int]] = {}
    for r in rows:
        if is_stale(r, hashes):
            stale += 1
            continue
        if r.status == "ok":
            continue
        if r.severity == "error":
            issues += 1
            per_doc.setdefault(r.document_id, [0, 0])[0] += 1
        elif r.severity == "warning":
            warnings += 1
            per_doc.setdefault(r.document_id, [0, 0])[1] += 1
    by_document = [
        schemas.DocumentFeedbackCount(document_id=d, issues=c[0], warnings=c[1])
        for d, c in sorted(per_doc.items(), key=lambda kv: str(kv[0]))
    ]
    return schemas.NoteFeedbackSummary(
        checked_pads=int(checked),
        issues=issues,
        warnings=warnings,
        stale=stale,
        by_document=by_document,
    )

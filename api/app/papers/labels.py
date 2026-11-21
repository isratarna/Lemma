"""Hand labels for the mapping evaluation: JSON export / import, and the course-level eval.

Gold labels are the ``manual`` rows of ``question_topics`` (made in the app with
``PUT /questions/{id}/topics``, or imported here). Predictions are the ``auto`` rows, kept
alongside, so labelling a question never destroys what the mapper said about it.

The export is meant to be edited by hand and imported back, also into a fresh copy of the
course: questions are matched by id, else by paper filename (or document id) + label, and
topics by id, else by name (case and punctuation insensitive).
"""

import re
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy.orm import Session

from app.models import Document, Question
from app.papers import store
from app.papers.eval import MappingEval, evaluate_mapping
from app.papers.mapping import set_manual

LABELS_VERSION = 1


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _documents(session: Session, course_id: uuid.UUID) -> dict[uuid.UUID, Document]:
    return {
        d.id: d
        for d in session.query(Document).filter(
            Document.course_id == course_id, Document.kind == "past_paper"
        )
    }


def export_labels(session: Session, course_id: uuid.UUID) -> dict[str, Any]:
    topics = store.course_topics(session, course_id)
    names = {t.id: t.name for t in topics}
    docs = _documents(session, course_id)
    qs = store.leaves(store.questions_of(session, course_id=course_id))
    rows = store.topics_by_source(session, [q.id for q in qs])
    out = []
    for q in qs:
        manual = rows.get(q.id, {}).get("manual", [])
        auto = rows.get(q.id, {}).get("auto", [])
        doc = docs.get(q.document_id)
        out.append(
            {
                "question_id": str(q.id),
                "document_id": str(q.document_id),
                "paper": doc.filename if doc else None,
                "label": q.label,
                "text": q.text,
                "marks": q.marks,
                "page": q.page,
                # The gold label: edit these (ids or names) and import the file back.
                "topic_ids": [str(r.topic_id) for r in manual],
                "topics": [names.get(r.topic_id, "") for r in manual],
                "auto_topic_ids": [str(r.topic_id) for r in auto],
                "auto_topics": [names.get(r.topic_id, "") for r in auto],
                "auto_confidence": [r.confidence for r in auto],
            }
        )
    return {
        "version": LABELS_VERSION,
        "course_id": str(course_id),
        "exported_at": datetime.now(UTC).isoformat(),
        "topics": [{"id": str(t.id), "name": t.name} for t in topics],
        "questions": out,
    }


def _uuid(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError):
        return None


@dataclass
class _Lookup:
    topic_ids: set[uuid.UUID]
    topic_by_name: dict[str, uuid.UUID]
    docs: dict[uuid.UUID, Document]
    doc_by_name: dict[str, uuid.UUID]
    by_id: dict[uuid.UUID, Question]
    by_doc_label: dict[tuple[uuid.UUID, str], Question]


def _lookup(session: Session, course_id: uuid.UUID) -> _Lookup:
    topics = store.course_topics(session, course_id)
    docs = _documents(session, course_id)
    doc_by_name: dict[str, uuid.UUID] = {}
    for d in sorted(docs.values(), key=lambda d: d.created_at):
        doc_by_name.setdefault(d.filename, d.id)
    qs = store.questions_of(session, course_id=course_id)
    return _Lookup(
        topic_ids={t.id for t in topics},
        topic_by_name={_norm(t.name): t.id for t in topics},
        docs=docs,
        doc_by_name=doc_by_name,
        by_id={q.id: q for q in qs},
        by_doc_label={(q.document_id, q.label): q for q in qs},
    )


def _match_question(item: dict[str, Any], lk: _Lookup) -> Question | None:
    qid = _uuid(item.get("question_id"))
    if qid is not None and qid in lk.by_id:
        return lk.by_id[qid]
    doc_id = _uuid(item.get("document_id"))
    if doc_id not in lk.docs:
        doc_id = lk.doc_by_name.get(str(item.get("paper") or ""))
    if doc_id is None:
        return None
    return lk.by_doc_label.get((doc_id, str(item.get("label") or "")))


def _resolve_topics(item: dict[str, Any], lk: _Lookup) -> tuple[list[uuid.UUID], list[str]]:
    """(topic ids, unresolvable entries). Ids win when ``topic_ids`` is non-empty; each
    entry of either list may be an id or a topic name."""
    raw = item.get("topic_ids") or item.get("topics") or []
    wanted: list[uuid.UUID] = []
    bad: list[str] = []
    for entry in raw if isinstance(raw, list) else [raw]:
        tid = _uuid(entry)
        if tid is None or tid not in lk.topic_ids:
            tid = lk.topic_by_name.get(_norm(str(entry)))
        if tid is None:
            bad.append(str(entry))
        else:
            wanted.append(tid)
    return wanted, bad


def import_labels(session: Session, course_id: uuid.UUID, data: dict[str, Any]) -> dict[str, Any]:
    """Apply gold labels. Items without ``topic_ids`` and ``topics`` are ignored; an empty
    list clears the question's label. An item naming an unknown topic is not applied (a
    partial label would distort the eval) and is reported. Does not commit."""
    lk = _lookup(session, course_id)
    matched = updated = cleared = 0
    unmatched: list[dict[str, Any]] = []
    unknown: list[str] = []
    items = data.get("questions", []) if isinstance(data, dict) else []
    for item in items if isinstance(items, list) else []:
        if not isinstance(item, dict) or ("topic_ids" not in item and "topics" not in item):
            continue
        q = _match_question(item, lk)
        if q is None:
            unmatched.append(
                {
                    "question_id": item.get("question_id"),
                    "paper": item.get("paper"),
                    "label": item.get("label"),
                }
            )
            continue
        matched += 1
        wanted, bad = _resolve_topics(item, lk)
        if bad:
            unknown.extend(bad)
            continue
        set_manual(session, q, wanted)
        if wanted:
            updated += 1
        else:
            cleared += 1
    return {
        "matched": matched,
        "updated": updated,
        "cleared": cleared,
        "unmatched": unmatched,
        "unknown_topics": sorted(set(unknown)),
    }


def course_mapping_eval(
    session: Session, course_id: uuid.UUID, *, min_confidence: float = 0.0
) -> tuple[MappingEval, dict[uuid.UUID, str]]:
    """The mapper's auto rows scored against the manual (gold) rows of the course."""
    qs = store.leaves(store.questions_of(session, course_id=course_id))
    rows = store.topics_by_source(session, [q.id for q in qs])
    gold: dict[str, list[str]] = {}
    pred: dict[str, list[str]] = {}
    for q in qs:
        manual = rows.get(q.id, {}).get("manual", [])
        if not manual:
            continue
        gold[str(q.id)] = [str(r.topic_id) for r in manual]
        pred[str(q.id)] = [
            str(r.topic_id)
            for r in rows.get(q.id, {}).get("auto", [])
            if r.confidence >= min_confidence
        ]
    names = {t.id: t.name for t in store.course_topics(session, course_id)}
    return evaluate_mapping(gold, pred), names

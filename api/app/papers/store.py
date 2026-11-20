"""Read helpers shared by the papers, quiz and study code (no LLM calls here)."""

import uuid
from collections import defaultdict
from collections.abc import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Document, Question, QuestionTopic, Topic, TopicSlide


def course_topics(session: Session, course_id: uuid.UUID) -> list[Topic]:
    return list(
        session.scalars(select(Topic).where(Topic.course_id == course_id).order_by(Topic.order))
    )


def questions_of(
    session: Session,
    *,
    course_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
) -> list[Question]:
    query = select(Question).join(Document, Question.document_id == Document.id)
    if course_id is not None:
        query = query.where(Question.course_id == course_id)
    if document_id is not None:
        query = query.where(Question.document_id == document_id)
    return list(
        session.scalars(query.order_by(Document.created_at, Document.id, Question.order))
    )


def leaves(questions: Iterable[Question]) -> list[Question]:
    """Questions without sub-questions: the ones that carry marks, topics and answers."""
    qs = list(questions)
    parents = {q.parent_id for q in qs if q.parent_id is not None}
    return [q for q in qs if q.id not in parents]


def stem_chain(question: Question, by_id: dict[uuid.UUID, Question]) -> list[Question]:
    """The question's ancestors, outermost first, then the question itself."""
    chain = [question]
    seen = {question.id}
    node = question
    while node.parent_id is not None and node.parent_id in by_id and node.parent_id not in seen:
        node = by_id[node.parent_id]
        seen.add(node.id)
        chain.append(node)
    return chain[::-1]


def full_text(question: Question, by_id: dict[uuid.UUID, Question]) -> str:
    """The question as a student reads it: the parents' stems, then its own text."""
    parts = []
    for q in stem_chain(question, by_id):
        if q.text.strip():
            parts.append(f"({q.label}) {q.text.strip()}" if q.id != question.id else q.text)
    return "\n".join(parts).strip()


def effective_topics(
    session: Session, question_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, list[QuestionTopic]]:
    """Per question: its manual topics if it has any, else its auto ones (best first)."""
    ids = list(question_ids)
    if not ids:
        return {}
    rows = session.scalars(select(QuestionTopic).where(QuestionTopic.question_id.in_(ids)))
    by_q: dict[uuid.UUID, dict[str, list[QuestionTopic]]] = defaultdict(lambda: defaultdict(list))
    for r in rows:
        by_q[r.question_id][r.source].append(r)
    out: dict[uuid.UUID, list[QuestionTopic]] = {}
    for qid, sources in by_q.items():
        chosen = sources.get("manual") or sources.get("auto") or []
        out[qid] = sorted(chosen, key=lambda r: (-r.confidence, str(r.topic_id)))
    return out


def topics_by_source(
    session: Session, question_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[str, list[QuestionTopic]]]:
    ids = list(question_ids)
    out: dict[uuid.UUID, dict[str, list[QuestionTopic]]] = defaultdict(lambda: defaultdict(list))
    if ids:
        for r in session.scalars(select(QuestionTopic).where(QuestionTopic.question_id.in_(ids))):
            out[r.question_id][r.source].append(r)
    for sources in out.values():
        for rows in sources.values():
            rows.sort(key=lambda r: (-r.confidence, str(r.topic_id)))
    return out


def slide_topics(session: Session, topic_ids: Iterable[uuid.UUID]) -> dict[uuid.UUID, list]:
    """topic id -> its slide ids."""
    ids = list(topic_ids)
    out: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if ids:
        for topic_id, slide_id in session.execute(
            select(TopicSlide.topic_id, TopicSlide.slide_id).where(TopicSlide.topic_id.in_(ids))
        ):
            out[topic_id].append(slide_id)
    return out

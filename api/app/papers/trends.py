"""Past-paper topic trends over the stored questions (``app.learning.trends`` does the maths).

Each paper's leaf questions become ``PaperQuestion``s with their effective topics (manual if
labelled, else auto). Marks: as printed; a question without printed marks gets the paper's
mean printed marks, or 1 when the paper prints none (so every question counts equally).
A paper without a year cannot be placed in time and is left out (and listed in
``papers_skipped`` so the UI can ask for it).
"""

import uuid
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning import PaperQuestion, analyse_trends, backtest_topic_prediction
from app.learning.trends import BacktestMode, TrendReport
from app.models import Document, Paper
from app.papers import meta, store


@dataclass
class PaperInfo:
    document_id: uuid.UUID
    filename: str
    year: int | None
    term: str | None
    exam_type: str | None
    sitting: int
    questions: int = 0
    total_marks: float = 0.0
    marks_by_topic: dict[str, float] = field(default_factory=dict)


@dataclass
class CourseQuestions:
    questions: list[PaperQuestion]
    papers: list[PaperInfo]
    skipped: list[dict[str, Any]]
    topic_names: dict[str, str]


def _papers(session: Session, course_id: uuid.UUID) -> list[tuple[Document, Paper | None]]:
    rows = session.execute(
        select(Document, Paper)
        .outerjoin(Paper, Paper.document_id == Document.id)
        .where(Document.course_id == course_id, Document.kind == "past_paper")
        .order_by(Document.created_at, Document.id)
    ).all()
    return [(d, p) for d, p in rows]


def load(session: Session, course_id: uuid.UUID) -> CourseQuestions:
    topics = store.course_topics(session, course_id)
    names = {str(t.id): t.name for t in topics}
    all_qs = store.questions_of(session, course_id=course_id)
    leaves_by_doc: dict[uuid.UUID, list] = defaultdict(list)
    for q in store.leaves(all_qs):
        leaves_by_doc[q.document_id].append(q)
    mapped = store.effective_topics(session, [q.id for qs in leaves_by_doc.values() for q in qs])

    out: list[PaperQuestion] = []
    papers: list[PaperInfo] = []
    skipped: list[dict[str, Any]] = []
    for doc, paper in _papers(session, course_id):
        year = paper.year if paper else None
        qs = leaves_by_doc.get(doc.id, [])
        if not qs:
            skipped.append(
                {"document_id": doc.id, "filename": doc.filename, "reason": "no questions found"}
            )
            continue
        if year is None:
            skipped.append(
                {"document_id": doc.id, "filename": doc.filename, "reason": "year unknown"}
            )
            continue
        term = paper.term if paper else None
        exam_type = paper.exam_type if paper else None
        info = PaperInfo(
            doc.id, doc.filename, year, term, exam_type, meta.sitting_index(term, exam_type)
        )
        known = [q.marks for q in qs if q.marks is not None and q.marks > 0]
        default = sum(known) / len(known) if known else 1.0
        for q in qs:
            marks = q.marks if q.marks is not None and q.marks > 0 else default
            tids = tuple(str(r.topic_id) for r in mapped.get(q.id, []) if str(r.topic_id) in names)
            out.append(
                PaperQuestion(
                    paper_id=str(doc.id),
                    year=year,
                    term=info.sitting,
                    topic_ids=tids,
                    marks=float(marks),
                    question_id=str(q.id),
                )
            )
            info.questions += 1
            info.total_marks += marks
            for t in tids:
                info.marks_by_topic[t] = info.marks_by_topic.get(t, 0.0) + marks / len(tids)
        papers.append(info)
    papers.sort(key=lambda p: (p.year or 0, p.sitting, p.filename))
    return CourseQuestions(out, papers, skipped, names)


def report(data: CourseQuestions, *, half_life: float = 3.0) -> TrendReport:
    return analyse_trends(data.questions, half_life_sittings=half_life, topics=data.topic_names)


def exam_weights(session: Session, course_id: uuid.UUID) -> tuple[dict[str, float], int]:
    """Planner/triage weights per topic id: trend weights shrunk towards uniform.

    ``w = (n·trend + uniform) / (n + 1)`` with ``n`` = papers used, so one paper doesn't
    zero out every topic it happened to skip, and with no papers the weights are uniform.
    Returns (weights summing to 1, papers used).
    """
    data = load(session, course_id)
    topics = list(data.topic_names)
    if not topics:
        return {}, 0
    uniform = 1.0 / len(topics)
    n = len({q.paper_id for q in data.questions if q.topic_ids})
    trend = report(data).exam_weights() if n else {}
    weights = {t: (n * trend.get(t, 0.0) + uniform) / (n + 1) for t in topics}
    total = sum(weights.values()) or 1.0
    return {t: w / total for t, w in weights.items()}, n


def backtest(data: CourseQuestions, *, k: int, mode: BacktestMode) -> Any:
    return backtest_topic_prediction(data.questions, k=k, mode=mode)

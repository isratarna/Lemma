"""Question -> topic mapping: hybrid slide search for candidates, then a fast-tier LLM.

For each leaf question (stem chain included):

1. ``search_course`` over the slide decks returns the best-matching slides. Each slide votes
   its score for the topics it belongs to, which ranks the candidate topics.
2. The fast model gets the question, every course topic numbered with the search
   candidates first (best first), and the retrieved slides; it returns topic numbers with a
   confidence and the slides that support each one. The course topic list sits in
   ``system`` so it is prompt-cached across the course's questions.
3. In code: unknown numbers are dropped, picks under ``MIN_CONFIDENCE`` are dropped, at most
   ``MAX_TOPICS`` are kept, and a pick with no valid supporting slide gets the retrieved
   slides of that topic. If nothing survives, the top search candidate is stored with a
   confidence capped at ``FALLBACK_CONFIDENCE``.

Questions with a manual mapping are never re-mapped; their auto rows are left as they were
(they are what ``app.papers.eval`` scores).
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from app.ai.search import search_course
from app.ai.tracking import TrackedLLM, record_usage
from app.models import Course, Question, QuestionTopic, Slide, Topic, TopicSlide
from app.papers import store
from app.services import Services

log = logging.getLogger(__name__)

SEARCH_K = 8
MAX_TOPICS = 3
MIN_CONFIDENCE = 0.2
FALLBACK_CONFIDENCE = 0.4
QUERY_CHARS = 1500
SNIPPET_CHARS = 300

MAP_SYSTEM = (
    "You label university exam questions with the course topics they examine, for a "
    "revision app that counts how often each topic comes up.\n"
    "Rules:\n"
    "- Pick the topic(s) whose material a student must know to answer the question. Most "
    "questions have one topic; give a second or third only if the question really needs "
    "them, never for loose association.\n"
    "- Refer to topics only by their bracketed numbers [n] in the candidate list, and to "
    "slides only by their bracketed numbers in the slide list.\n"
    "- confidence is your probability (0 to 1) that the topic is right.\n"
    "- slide_refs are the listed slides that teach what the question needs.\n\n"
)


class TopicPick(BaseModel):
    topic_ref: int = Field(description="Bracketed number of the topic in the candidate list.")
    confidence: float = Field(ge=0, le=1, description="Probability the topic is right.")
    slide_refs: list[int] = Field(
        default_factory=list, description="Bracketed numbers of the supporting slides."
    )


class TopicMapping(BaseModel):
    topics: list[TopicPick]


@dataclass
class MapResult:
    mapped: int
    skipped_manual: int
    fallback: int
    no_topics: bool = False


def course_context(course: Course, topics: list[Topic]) -> str:
    lines = [f"Course: {course.title}", "", f"The course's {len(topics)} topics:"]
    lines += [f"- {t.name}: {t.description.strip()}" for t in topics]
    return MAP_SYSTEM + "\n".join(lines)


def _clean(text: str, limit: int) -> str:
    return " ".join(text.replace("[", "(").replace("]", ")").split())[:limit]


@dataclass
class _Candidates:
    ranked: list[Topic]
    slides: list[Slide]
    slide_topics: dict[uuid.UUID, list[uuid.UUID]]
    votes: dict[uuid.UUID, float]


def _candidates(
    services: Services, course_id: uuid.UUID, query: str, topics: list[Topic]
) -> _Candidates:
    with services.sessionmaker() as session:
        hits, usage = search_course(
            session,
            course_id=course_id,
            query=query,
            k=SEARCH_K,
            embedder=services.embedder,
            index=services.vectors,
            kinds=("slides",),
        )
        slide_ids = [h.slide.id for h in hits]
        links: dict[uuid.UUID, list[uuid.UUID]] = {sid: [] for sid in slide_ids}
        if slide_ids:
            for topic_id, slide_id in session.execute(
                select(TopicSlide.topic_id, TopicSlide.slide_id).where(
                    TopicSlide.slide_id.in_(slide_ids)
                )
            ):
                links[slide_id].append(topic_id)
        for h in hits:
            session.expunge(h.slide)
    if usage is not None and getattr(services.embedder, "provider", "local") != "local":
        record_usage(services.sessionmaker, usage, purpose="embed_query", course_id=course_id)
    votes: dict[uuid.UUID, float] = {}
    for h in hits:
        for tid in links[h.slide.id]:
            votes[tid] = votes.get(tid, 0.0) + h.score
    order = {t.id: i for i, t in enumerate(topics)}
    ranked = sorted(topics, key=lambda t: (-votes.get(t.id, 0.0), order[t.id]))
    return _Candidates(ranked, [h.slide for h in hits], links, votes)


def build_prompt(question_text: str, marks: float | None, cands: _Candidates) -> str:
    lines = ["Question" + (f" ({marks:g} marks)" if marks else "") + ":", question_text, ""]
    lines.append("Candidate topics (best slide-search match first):")
    for i, t in enumerate(cands.ranked, start=1):
        lines.append(f"[{i}] {_clean(t.name, 120)}: {_clean(t.description, 200)}")
    lines.append("")
    if cands.slides:
        lines.append("Slides found by search:")
        names = {t.id: t.name for t in cands.ranked}
        for i, s in enumerate(cands.slides, start=1):
            tnames = ", ".join(names[t] for t in cands.slide_topics.get(s.id, []) if t in names)
            title = _clean(s.title or "", 100) or "(untitled)"
            lines.append(
                f"[{i}] {title}: {_clean(s.text, SNIPPET_CHARS)}"
                + (f" (topic: {tnames})" if tnames else "")
            )
        lines.append("")
    lines.append("Which topics does this question examine?")
    return "\n".join(lines)


def resolve(mapping: TopicMapping, cands: _Candidates) -> list[tuple[uuid.UUID, float, list[str]]]:
    """Valid, deduplicated (topic id, confidence, supporting slide ids), best first."""
    out: list[tuple[uuid.UUID, float, list[str]]] = []
    seen: set[uuid.UUID] = set()
    for pick in sorted(mapping.topics, key=lambda p: -p.confidence):
        if not 1 <= pick.topic_ref <= len(cands.ranked):
            continue
        topic = cands.ranked[pick.topic_ref - 1]
        conf = round(min(1.0, max(0.0, float(pick.confidence))), 3)
        if topic.id in seen or conf < MIN_CONFIDENCE:
            continue
        seen.add(topic.id)
        slides = [
            str(cands.slides[r - 1].id)
            for r in dict.fromkeys(pick.slide_refs)
            if 1 <= r <= len(cands.slides)
        ]
        if not slides:
            slides = [str(s.id) for s in cands.slides if topic.id in cands.slide_topics[s.id]][:3]
        out.append((topic.id, conf, slides))
        if len(out) >= MAX_TOPICS:
            break
    return out


def fallback(cands: _Candidates) -> list[tuple[uuid.UUID, float, list[str]]]:
    if not cands.votes:
        return []
    best = cands.ranked[0]
    total = sum(cands.votes.values()) or 1.0
    conf = round(min(FALLBACK_CONFIDENCE, cands.votes[best.id] / total), 3)
    slides = [str(s.id) for s in cands.slides if best.id in cands.slide_topics[s.id]][:3]
    return [(best.id, conf, slides)]


def map_questions(
    services: Services,
    *,
    course_id: uuid.UUID,
    document_id: uuid.UUID | None = None,
    question_ids: list[uuid.UUID] | None = None,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> MapResult:
    """Auto-map the leaf questions of a paper (or of the course, or the given questions)."""
    with services.sessionmaker() as session:
        course = session.get(Course, course_id)
        if course is None:
            raise LookupError(f"course {course_id} not found")
        topics = store.course_topics(session, course_id)
        all_qs = store.questions_of(session, course_id=course_id)
        by_id = {q.id: q for q in all_qs}
        targets = store.leaves(all_qs)
        if document_id is not None:
            targets = [q for q in targets if q.document_id == document_id]
        if question_ids is not None:
            wanted = set(question_ids)
            targets = [q for q in all_qs if q.id in wanted]
        manual = {
            qid
            for (qid,) in session.execute(
                select(QuestionTopic.question_id)
                .where(
                    QuestionTopic.source == "manual",
                    QuestionTopic.question_id.in_([q.id for q in targets]),
                )
                .distinct()
            )
        }
        jobs = [
            (q.id, store.full_text(q, by_id)[:QUERY_CHARS], q.marks)
            for q in targets
            if q.id not in manual
        ]
        session.expunge_all()
    if not topics:
        return MapResult(0, len(targets) - len(jobs), 0, no_topics=True)

    llm = TrackedLLM(
        services.llm,
        services.sessionmaker,
        purpose="map_topics",
        course_id=course_id,
        document_id=document_id,
        job_id=job_id,
    )
    system = course_context(course, topics)
    mapped = fell_back = 0
    for i, (qid, text, marks) in enumerate(jobs, start=1):
        cands = _candidates(services, course_id, text or "question", topics)
        result, _ = llm.generate_json(
            system=system,
            prompt=build_prompt(text, marks, cands),
            schema=TopicMapping,
            tier="fast",
            max_tokens=1000,
        )
        assert isinstance(result, TopicMapping)  # noqa: S101 - narrowing for the type checker
        picks = resolve(result, cands)
        if not picks:
            picks = fallback(cands)
            fell_back += bool(picks)
        _store_auto(services, qid, picks)
        mapped += bool(picks)
        if progress:
            progress(i / len(jobs))
    return MapResult(mapped, len(targets) - len(jobs), fell_back)


def _store_auto(
    services: Services, question_id: uuid.UUID, picks: list[tuple[uuid.UUID, float, list[str]]]
) -> None:
    with services.sessionmaker() as session:
        if session.get(Question, question_id) is None:  # re-segmented meanwhile
            return
        session.execute(
            delete(QuestionTopic).where(
                QuestionTopic.question_id == question_id, QuestionTopic.source == "auto"
            )
        )
        session.add_all(
            QuestionTopic(
                question_id=question_id,
                topic_id=tid,
                source="auto",
                confidence=conf,
                slide_ids=slides,
            )
            for tid, conf, slides in picks
        )
        session.commit()


def set_manual(session: Session, question: Question, topic_ids: list[uuid.UUID]) -> None:
    """Replace the question's manual topics (``[]`` clears them, so the auto ones apply)."""
    session.execute(
        delete(QuestionTopic).where(
            QuestionTopic.question_id == question.id, QuestionTopic.source == "manual"
        )
    )
    auto = {
        r.topic_id: r
        for r in session.scalars(
            select(QuestionTopic).where(
                QuestionTopic.question_id == question.id, QuestionTopic.source == "auto"
            )
        )
    }
    for tid in dict.fromkeys(topic_ids):
        slides = list(auto[tid].slide_ids) if tid in auto else []
        session.add(
            QuestionTopic(
                question_id=question.id,
                topic_id=tid,
                source="manual",
                confidence=1.0,
                slide_ids=slides,
            )
        )

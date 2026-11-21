"""Build a quiz from real past-paper questions, generated questions, or both.

``POST /courses/{id}/quizzes`` stores a ``building`` quiz and queues ``build_quiz``, which:

1. **Past-paper items** (modes ``past_paper`` and ``mixed``): leaf questions whose effective
   topics overlap the requested topics (all topics if none were requested). Questions the
   student has attempted least come first, then those on their weakest topics; ties are
   shuffled with the quiz id as the seed. Each item copies the question's reference answer
   (the verifier's corrected value when it disagreed). A question without one gets an answer
   drafted and verified now, kept on the quiz item only: building a quiz never writes to the
   course's own tables, so it also works on read-only demo courses.
2. **Generated items** (modes ``generated`` and ``mixed``): the smart model writes new
   exam-style questions for the weakest, highest-weight topics from that topic's slides, each
   with a worked answer and a short final answer. If ``VERIFIER_ENABLED``, a checkable final
   answer is re-computed; when the verifier disagrees the computed value replaces it.
3. Items are written in one short transaction and the quiz becomes ``ready`` (or ``failed``
   with a reason when no question could be found or written).

``mixed`` asks for half past-paper items (rounded up) and fills the rest with generated ones.
"""

import logging
import math
import random
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from sqlalchemy import delete, func, select

from app.ai.tracking import TrackedLLM
from app.learning import DEFAULT_PARAMS
from app.models import (
    Attempt,
    Course,
    Quiz,
    QuizItem,
    ReferenceAnswer,
    Slide,
    Topic,
    TopicKnowledgeRow,
)
from app.papers import store
from app.papers.answers import answer_one, course_system, slides_block
from app.papers.trends import exam_weights
from app.papers.verifying import is_checkable, verify_final
from app.services import Services

log = logging.getLogger(__name__)

MAX_SIZE = 30
SLIDES_PER_TOPIC = 12
SLIDE_CHARS = 1200

GENERATE_SYSTEM = (
    "You write practice questions for a university exam revision app, in the style of the "
    "course's past papers, strictly from the slides you are given.\n"
    "Rules:\n"
    "- Each question tests one idea a student must know for the exam: a calculation, a "
    "definition, a derivation step or a short explanation. Prefer questions with a short "
    "checkable final answer (a number or expression) when the slides allow it.\n"
    "- The question must be self-contained: give every value needed.\n"
    "- answer is a worked model answer citing the slides inline as [n]; final_answer is only "
    "the final value or expression (e.g. `0.375`, `3/8`, `12 m/s`), or null for an "
    "explanation.\n"
    "- slide_refs are the bracketed numbers of the slides the question comes from.\n"
    "- marks is what an exam would award (usually 2 to 10).\n\n"
)


class GeneratedQuestion(BaseModel):
    question: str = Field(description="The self-contained question text.")
    answer: str = Field(description="Worked model answer citing slides as [n].")
    final_answer: str | None = Field(
        default=None, description="Only the final value or expression; null for prose."
    )
    marks: float | None = Field(default=None, description="Marks an exam would award.")
    slide_refs: list[int] = Field(default_factory=list, description="Slides it comes from.")


class GeneratedQuestions(BaseModel):
    questions: list[GeneratedQuestion]


@dataclass
class ItemDraft:
    source: str
    prompt: str
    reference_answer: str
    final_answer: str | None
    topic_ids: list[str]
    slide_ids: list[str]
    marks: float | None = None
    question_id: uuid.UUID | None = None
    verdict: str | None = None

    @property
    def answer_kind(self) -> str:
        return "numeric" if is_checkable(self.final_answer) else "text"


@dataclass
class BuildResult:
    items: int
    past_paper: int
    generated: int
    notes: list[str] = field(default_factory=list)


def split_sizes(mode: str, size: int) -> tuple[int, int]:
    """(past-paper items wanted, generated items wanted)."""
    if mode == "past_paper":
        return size, 0
    if mode == "generated":
        return 0, size
    past = math.ceil(size / 2)
    return past, size - past


@dataclass
class _Context:
    course: Course
    topics: list[Topic]
    wanted: set[uuid.UUID]
    mastery: dict[uuid.UUID, float]
    weights: dict[str, float]


def _load_context(services: Services, quiz: Quiz) -> _Context:
    with services.sessionmaker() as session:
        course = session.get(Course, quiz.course_id)
        if course is None:
            raise LookupError(f"course {quiz.course_id} not found")
        topics = store.course_topics(session, quiz.course_id)
        mastery = {
            r.topic_id: r.p_known
            for r in session.scalars(
                select(TopicKnowledgeRow).where(
                    TopicKnowledgeRow.user_id == quiz.user_id,
                    TopicKnowledgeRow.course_id == quiz.course_id,
                )
            )
        }
        weights, _ = exam_weights(session, quiz.course_id)
        session.expunge_all()
    ids = {t.id for t in topics}
    wanted = {uuid.UUID(t) for t in quiz.topic_ids} & ids or ids
    return _Context(course, topics, wanted, mastery, weights)


# -- past-paper items ----------------------------------------------------------------------


def _pick_questions(services: Services, quiz: Quiz, ctx: _Context, n: int) -> list[ItemDraft]:
    if n <= 0:
        return []
    with services.sessionmaker() as session:
        all_qs = store.questions_of(session, course_id=quiz.course_id)
        by_id = {q.id: q for q in all_qs}
        leaves = [q for q in store.leaves(all_qs) if q.text.strip()]
        topics = store.effective_topics(session, [q.id for q in leaves])
        answers = {
            a.question_id: a
            for a in session.scalars(
                select(ReferenceAnswer).where(
                    ReferenceAnswer.question_id.in_([q.id for q in leaves])
                )
            )
        }
        tried = dict(
            session.execute(
                select(Attempt.question_id, func.count(Attempt.id))
                .where(Attempt.user_id == quiz.user_id, Attempt.course_id == quiz.course_id)
                .group_by(Attempt.question_id)
            ).all()
        )
        session.expunge_all()

    rng = random.Random(quiz.id.int)  # noqa: S311 - tie-break shuffle, not security
    scored = []
    for q in leaves:
        tids = [r.topic_id for r in topics.get(q.id, [])]
        if not set(tids) & ctx.wanted:
            continue
        weakest = min((ctx.mastery.get(t, DEFAULT_PARAMS.p_init) for t in tids), default=1.0)
        scored.append((tried.get(q.id, 0), weakest, rng.random(), q, tids))
    scored.sort(key=lambda r: r[:3])

    drafts: list[ItemDraft] = []
    system = None
    for _tried, _weakest, _r, q, tids in scored[:n]:
        text = store.full_text(q, by_id)
        slide_ids = [s for r in topics.get(q.id, []) for s in r.slide_ids]
        ref = answers.get(q.id)
        if ref is not None:
            final = ref.corrected_answer or ref.final_answer
            drafts.append(
                ItemDraft(
                    source="past_paper",
                    prompt=text,
                    reference_answer=ref.answer,
                    final_answer=final,
                    topic_ids=[str(t) for t in tids],
                    slide_ids=list(dict.fromkeys(ref.slide_ids or slide_ids)),
                    marks=q.marks,
                    question_id=q.id,
                    verdict=ref.verdict,
                )
            )
            continue
        system = system or course_system(ctx.course, ctx.topics)
        drafted, outcome = answer_one(
            services,
            course_id=quiz.course_id,
            system=system,
            question_text=text,
            marks=q.marks,
            job_id=quiz.job_id,
        )
        drafts.append(
            ItemDraft(
                source="past_paper",
                prompt=text,
                reference_answer=drafted.answer,
                final_answer=outcome.corrected or drafted.final_answer,
                topic_ids=[str(t) for t in tids],
                slide_ids=list(dict.fromkeys(drafted.slide_ids or slide_ids)),
                marks=q.marks,
                question_id=q.id,
                verdict=outcome.verdict,
            )
        )
    return drafts


# -- generated items -----------------------------------------------------------------------


def _generation_order(ctx: _Context, has_slides: set[uuid.UUID]) -> list[Topic]:
    """Wanted topics with slides, most valuable to practise first: weight x (1 - mastery)."""
    uniform = 1.0 / max(1, len(ctx.topics))
    candidates = [t for t in ctx.topics if t.id in ctx.wanted and t.id in has_slides]

    def value(t: Topic) -> float:
        weight = ctx.weights.get(str(t.id), uniform)
        return weight * (1.0 - ctx.mastery.get(t.id, DEFAULT_PARAMS.p_init))

    return sorted(candidates, key=lambda t: (-value(t), t.order))


def _topic_slides(services: Services, topic_ids: list[uuid.UUID]) -> dict[uuid.UUID, list[Slide]]:
    with services.sessionmaker() as session:
        links = store.slide_topics(session, topic_ids)
        all_ids = {s for ids in links.values() for s in ids}
        slides = {
            s.id: s
            for s in session.scalars(select(Slide).where(Slide.id.in_(all_ids)))
            if s.text.strip()
        }
        session.expunge_all()
    out: dict[uuid.UUID, list[Slide]] = {}
    for tid, ids in links.items():
        chosen = sorted((slides[i] for i in ids if i in slides), key=lambda s: s.number)
        if chosen:
            out[tid] = chosen[:SLIDES_PER_TOPIC]
    return out


def _generate(
    services: Services,
    quiz: Quiz,
    ctx: _Context,
    n: int,
    progress: Callable[[float], None] | None,
) -> list[ItemDraft]:
    if n <= 0:
        return []
    slides = _topic_slides(services, [t.id for t in ctx.topics if t.id in ctx.wanted])
    order = _generation_order(ctx, set(slides))
    if not order:
        return []
    # Round-robin over the most valuable topics: how many questions each one gets.
    per_topic: dict[uuid.UUID, int] = {}
    for i in range(n):
        tid = order[i % len(order)].id
        per_topic[tid] = per_topic.get(tid, 0) + 1

    llm = TrackedLLM(
        services.llm,
        services.sessionmaker,
        purpose="quiz_generate",
        course_id=quiz.course_id,
        job_id=quiz.job_id,
    )
    system = course_system(ctx.course, ctx.topics, intro=GENERATE_SYSTEM)
    names = {t.id: t for t in ctx.topics}
    drafts: list[ItemDraft] = []
    for done, (tid, count) in enumerate(per_topic.items(), start=1):
        topic = names[tid]
        topic_slides = slides[tid]
        prompt = (
            f"Topic: {topic.name}\n{topic.description}\n\nSlides:\n"
            + slides_block(topic_slides)
            + f"\n\nWrite {count} practice question(s) on this topic."
        )
        result, _ = llm.generate_json(
            system=system,
            prompt=prompt,
            schema=GeneratedQuestions,
            tier="smart",
            max_tokens=6000,
        )
        assert isinstance(result, GeneratedQuestions)  # noqa: S101 - narrowing for the type checker
        for g in result.questions[:count]:
            text = " ".join(g.question.split())
            if not text:
                continue
            final = (g.final_answer or "").strip()[:500] or None
            ids = [
                str(topic_slides[r - 1].id)
                for r in dict.fromkeys(g.slide_refs)
                if 1 <= r <= len(topic_slides)
            ]
            context = "\n\n".join(f"{s.title or ''}\n{s.text}".strip() for s in topic_slides)
            outcome = verify_final(
                services,
                course_id=quiz.course_id,
                question=text,
                final_answer=final,
                context=context[:6000],
                job_id=quiz.job_id,
            )
            marks = g.marks if g.marks is not None and 0 < g.marks <= 100 else None
            drafts.append(
                ItemDraft(
                    source="generated",
                    prompt=text,
                    reference_answer=g.answer.strip(),
                    final_answer=outcome.corrected or final,
                    topic_ids=[str(tid)],
                    slide_ids=ids or [str(s.id) for s in topic_slides[:3]],
                    marks=marks,
                    verdict=outcome.verdict,
                )
            )
        if progress:
            progress(0.5 + 0.5 * done / len(per_topic))
    return drafts


# -- the job -------------------------------------------------------------------------------


def build_quiz(
    services: Services,
    quiz_id: uuid.UUID,
    *,
    progress: Callable[[float], None] | None = None,
) -> BuildResult:
    with services.sessionmaker() as session:
        quiz = session.get(Quiz, quiz_id)
        if quiz is None:
            raise LookupError(f"quiz {quiz_id} not found")
        session.expunge(quiz)
    ctx = _load_context(services, quiz)
    notes: list[str] = []
    want_past, want_gen = split_sizes(quiz.mode, min(quiz.size, MAX_SIZE))

    past = _pick_questions(services, quiz, ctx, want_past)
    if len(past) < want_past:
        notes.append(f"Only {len(past)} past-paper question(s) match the chosen topics.")
        if quiz.mode == "mixed":
            want_gen += want_past - len(past)  # fill the quiz with generated ones instead
    if progress:
        progress(0.5)
    generated = _generate(services, quiz, ctx, want_gen, progress)
    if len(generated) < want_gen:
        notes.append(f"Only {len(generated)} question(s) could be generated from the slides.")

    drafts = past + generated
    with services.sessionmaker() as session:
        row = session.get(Quiz, quiz_id)
        if row is None:  # deleted meanwhile
            return BuildResult(0, 0, 0, notes)
        session.execute(delete(QuizItem).where(QuizItem.quiz_id == quiz_id))
        for position, d in enumerate(drafts, start=1):
            session.add(
                QuizItem(
                    quiz_id=quiz_id,
                    position=position,
                    source=d.source,
                    question_id=d.question_id,
                    prompt=d.prompt,
                    marks=d.marks,
                    topic_ids=d.topic_ids,
                    answer_kind=d.answer_kind,
                    reference_answer=d.reference_answer,
                    final_answer=d.final_answer,
                    slide_ids=d.slide_ids,
                    verdict=d.verdict,
                )
            )
        row.notes = notes
        if drafts:
            row.status = "ready"
            row.error = None
        else:
            row.status = "failed"
            row.error = "No questions could be found or written for the chosen topics."
        session.commit()
    return BuildResult(len(drafts), len(past), len(generated), notes)


def mark_failed(services: Services, quiz_id: uuid.UUID, error: str) -> None:
    with services.sessionmaker() as session:
        row = session.get(Quiz, quiz_id)
        if row is not None and row.status == "building":
            row.status = "failed"
            row.error = error[:2000]
            session.commit()

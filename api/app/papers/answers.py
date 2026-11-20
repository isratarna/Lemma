"""Reference answers for past-paper questions, grounded in the slides and re-checked.

Per leaf question:

1. Hybrid search finds the slides that teach it (``ANSWER_SLIDES``).
2. The smart model writes a worked answer from those slides, citing them as ``[n]``, plus a
   short ``final_answer`` (just the value or expression; null for prose answers). The course
   topic list is in ``system`` (prompt-cached); the question and slides are in ``prompt``.
3. Citations to numbers that were not listed are dropped.
4. If ``VERIFIER_ENABLED`` and the final answer is numeric/symbolic, ``app.verifier``
   re-computes it in the sandbox. ``disagrees`` stores the computed value as
   ``corrected_answer``; quizzes grade against it.

The LLM and verifier run outside any write transaction; each answer is saved in its own short
one, so a crash midway keeps the answers already written.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.search import search_course
from app.ai.tracking import TrackedLLM
from app.models import Course, Question, ReferenceAnswer, Slide, Topic
from app.papers import store
from app.papers.verifying import VerifierOutcome, verify_final
from app.services import Services

log = logging.getLogger(__name__)

ANSWER_SLIDES = 6
SLIDE_CHARS = 1500
CONTEXT_CHARS = 6000

ANSWER_SYSTEM = (
    "You write model answers to university exam questions for a revision app, using the "
    "course's slides as your source.\n"
    "Rules:\n"
    "- Work the answer step by step the way a marker expects: method, working, then the "
    "result with units.\n"
    "- Base the method on the slides you are given and cite them inline as [n], using only "
    "their bracketed numbers. List every slide you used in slide_refs.\n"
    "- final_answer is only the final value, expression or list of values (e.g. `0.375`, "
    "`3/8`, `x = 2 or x = 3`, `(a) 0.3 (b) 0.7`, `12 m/s`), with no words. Use null when the "
    "answer is an explanation, proof or sketch.\n"
    "- If the slides do not cover the question, answer from standard course knowledge and "
    "say so; cite nothing then.\n\n"
)


class AnswerDraft(BaseModel):
    answer: str = Field(description="The worked answer, citing slides inline as [n].")
    final_answer: str | None = Field(
        default=None, description="Only the final value or expression; null for prose."
    )
    slide_refs: list[int] = Field(
        default_factory=list, description="Bracketed numbers of the slides used."
    )


@dataclass
class DraftedAnswer:
    answer: str
    final_answer: str | None
    slide_ids: list[str]
    context: str
    model: str


@dataclass
class AnswersResult:
    written: int
    skipped_existing: int
    verdicts: dict[str, int]


def course_system(course: Course, topics: list[Topic], intro: str = ANSWER_SYSTEM) -> str:
    lines = [f"Course: {course.title}"]
    if topics:
        lines += ["Topics:"] + [f"- {t.name}: {t.description.strip()}" for t in topics]
    return intro + "\n".join(lines)


def _clean(text: str, limit: int) -> str:
    return " ".join(text.replace("[", "(").replace("]", ")").split())[:limit]


def retrieve(services: Services, course_id: uuid.UUID, query: str, k: int) -> list[Slide]:
    with services.sessionmaker() as session:
        hits, _usage = search_course(
            session,
            course_id=course_id,
            query=query,
            k=k,
            embedder=services.embedder,
            index=services.vectors,
            kinds=("slides",),
        )
        slides = [h.slide for h in hits]
        for s in slides:
            session.expunge(s)
    return slides


def slides_block(slides: list[Slide]) -> str:
    return "\n".join(
        f"[{i}] {_clean(s.title or '', 120) or '(untitled)'}: {_clean(s.text, SLIDE_CHARS)}"
        for i, s in enumerate(slides, start=1)
    )


def context_text(slides: list[Slide]) -> str:
    return "\n\n".join(f"{s.title or ''}\n{s.text}".strip() for s in slides)[:CONTEXT_CHARS]


def draft_answer(
    llm: TrackedLLM,
    system: str,
    question_text: str,
    marks: float | None,
    slides: list[Slide],
) -> DraftedAnswer:
    head = "Question" + (f" ({marks:g} marks)" if marks else "") + ":\n" + question_text
    prompt = head + "\n\n"
    prompt += ("Slides:\n" + slides_block(slides)) if slides else "No slides matched this question."
    prompt += "\n\nWrite the model answer."
    draft, usage = llm.generate_json(
        system=system, prompt=prompt, schema=AnswerDraft, tier="smart", max_tokens=4000
    )
    assert isinstance(draft, AnswerDraft)  # noqa: S101 - narrowing for the type checker
    ids = [
        str(slides[r - 1].id) for r in dict.fromkeys(draft.slide_refs) if 1 <= r <= len(slides)
    ]
    final = (draft.final_answer or "").strip() or None
    return DraftedAnswer(
        answer=draft.answer.strip(),
        final_answer=final[:500] if final else None,
        slide_ids=ids,
        context=context_text(slides),
        model=usage.model,
    )


def answer_one(
    services: Services,
    *,
    course_id: uuid.UUID,
    system: str,
    question_text: str,
    marks: float | None,
    job_id: uuid.UUID | None = None,
) -> tuple[DraftedAnswer, VerifierOutcome]:
    """Draft and verify one answer (no DB writes besides the usage ledger)."""
    llm = TrackedLLM(
        services.llm, services.sessionmaker, purpose="answer", course_id=course_id, job_id=job_id
    )
    slides = retrieve(services, course_id, question_text[:1500] or "question", ANSWER_SLIDES)
    drafted = draft_answer(llm, system, question_text, marks, slides)
    outcome = verify_final(
        services,
        course_id=course_id,
        question=question_text,
        final_answer=drafted.final_answer,
        context=drafted.context,
        job_id=job_id,
    )
    return drafted, outcome


def _save(
    services: Services, question_id: uuid.UUID, drafted: DraftedAnswer, outcome: VerifierOutcome
) -> bool:
    with services.sessionmaker() as session:
        if session.get(Question, question_id) is None:  # re-segmented meanwhile
            return False
        row = session.scalar(
            select(ReferenceAnswer).where(ReferenceAnswer.question_id == question_id)
        )
        if row is None:
            row = ReferenceAnswer(question_id=question_id)
            session.add(row)
        row.answer = drafted.answer
        row.final_answer = drafted.final_answer
        row.slide_ids = drafted.slide_ids
        row.verifier_enabled = outcome.enabled
        row.verdict = outcome.verdict
        row.verifier_reason = outcome.reason
        row.computed = outcome.computed
        row.corrected_answer = outcome.corrected
        row.verification = outcome.detail
        row.model = drafted.model
        session.commit()
    return True


def generate_answers(
    services: Services,
    *,
    course_id: uuid.UUID,
    document_id: uuid.UUID | None = None,
    question_ids: list[uuid.UUID] | None = None,
    force: bool = False,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> AnswersResult:
    """(Re)generate reference answers for a paper's leaf questions or the given questions."""
    with services.sessionmaker() as session:
        course = session.get(Course, course_id)
        if course is None:
            raise LookupError(f"course {course_id} not found")
        topics = store.course_topics(session, course_id)
        all_qs = store.questions_of(session, course_id=course_id)
        by_id = {q.id: q for q in all_qs}
        if question_ids is not None:
            wanted = set(question_ids)
            targets = [q for q in all_qs if q.id in wanted]
        else:
            targets = [
                q
                for q in store.leaves(all_qs)
                if document_id is None or q.document_id == document_id
            ]
        existing = set(
            session.scalars(
                select(ReferenceAnswer.question_id).where(
                    ReferenceAnswer.question_id.in_([q.id for q in targets])
                )
            )
        )
        todo = [
            (q.id, store.full_text(q, by_id), q.marks)
            for q in targets
            if force or q.id not in existing
        ]
        session.expunge_all()

    system = course_system(course, topics)
    verdicts: dict[str, int] = {}
    written = 0
    for i, (qid, text, marks) in enumerate(todo, start=1):
        drafted, outcome = answer_one(
            services,
            course_id=course_id,
            system=system,
            question_text=text,
            marks=marks,
            job_id=job_id,
        )
        if _save(services, qid, drafted, outcome):
            written += 1
            key = outcome.verdict or ("off" if not outcome.enabled else "not_checked")
            verdicts[key] = verdicts.get(key, 0) + 1
        if progress:
            progress(i / len(todo))
    return AnswersResult(written, len(targets) - len(todo), verdicts)

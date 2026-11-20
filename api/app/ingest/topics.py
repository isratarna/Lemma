"""Course topic extraction: one structured-output LLM call over the course's slides.

Slides are listed as ``[n] title: text...`` with a course-wide reference number ``n``; the
model returns topics in teaching order with the reference numbers they cover. Re-runnable:
topic ids are kept for topics whose (normalised) name survives a rebuild, so links from
quizzes or learner state stay valid. Slides the model left out are attached to the topic of
the nearest preceding slide (``TopicSlide.source == "backfill"``), so every slide with text
belongs to a topic.
"""

import logging
import re
import uuid
from dataclasses import dataclass

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.tracking import TrackedLLM
from app.models import Document, Slide, Topic, TopicSlide
from app.services import Services

log = logging.getLogger(__name__)

SNIPPET_CHARS = 300
SNIPPET_CHARS_LARGE = 120  # for very large courses, to keep the prompt bounded
LARGE_COURSE_SLIDES = 1500

TOPICS_SYSTEM = (
    "You organise a university course into study topics for exam revision.\n"
    "You get the course's slides, each as `[n] title: text`, where n is a reference "
    "number. Group them into topics a student would revise separately (typically 5 to 25 "
    "for a full course; fewer for a short one).\n"
    "Rules:\n"
    "- List topics in teaching order.\n"
    "- Every slide with real content belongs to at least one topic; reference slides only "
    "by their bracketed numbers n.\n"
    "- A topic name is short (2 to 6 words) and specific, e.g. 'Bayes' rule', not "
    "'Probability'.\n"
    "- The description is one or two sentences on what the topic covers.\n"
    "- Skip title, agenda and administrative slides unless they teach something."
)


class TopicDraft(BaseModel):
    name: str = Field(description="Short, specific topic name (2 to 6 words).")
    description: str = Field(description="One or two sentences on what the topic covers.")
    slide_refs: list[int] = Field(description="Bracketed reference numbers of its slides.")


class TopicPlan(BaseModel):
    topics: list[TopicDraft]


@dataclass
class _Ref:
    slide_id: uuid.UUID
    label: str


def _norm(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", " ", name.lower()).strip()


def _clean(text: str, limit: int) -> str:
    flat = " ".join(text.replace("[", "(").replace("]", ")").split())
    return flat[:limit]


def _course_slides(services: Services, course_id: uuid.UUID) -> list[Slide]:
    with services.sessionmaker() as session:
        return list(
            session.scalars(
                select(Slide)
                .join(Document, Slide.document_id == Document.id)
                .where(Slide.course_id == course_id, Document.kind == "slides")
                .order_by(Document.created_at, Document.id, Slide.number)
            )
        )


def build_prompt(slides: list[Slide]) -> tuple[str, list[uuid.UUID]]:
    limit = SNIPPET_CHARS if len(slides) <= LARGE_COURSE_SLIDES else SNIPPET_CHARS_LARGE
    lines: list[str] = []
    order: list[uuid.UUID] = []
    for slide in slides:
        if not slide.text.strip():
            continue
        order.append(slide.id)
        title = _clean(slide.title or "", 120) or "(untitled)"
        body = _clean(slide.text, limit)
        lines.append(f"[{len(order)}] {title}: {body}")
    prompt = (
        f"The course has {len(order)} slides with content.\n\n"
        + "\n".join(lines)
        + "\n\nPropose the course's topics."
    )
    return prompt, order


def rebuild_topics(
    services: Services, course_id: uuid.UUID, *, job_id: uuid.UUID | None = None
) -> list[Topic]:
    slides = _course_slides(services, course_id)
    prompt, order = build_prompt(slides)

    drafts: list[TopicDraft] = []
    if order:
        llm = TrackedLLM(
            services.llm,
            services.sessionmaker,
            purpose="topics",
            course_id=course_id,
            job_id=job_id,
        )
        plan, _usage = llm.generate_json(
            system=TOPICS_SYSTEM, prompt=prompt, schema=TopicPlan, tier="smart", max_tokens=16000
        )
        assert isinstance(plan, TopicPlan)  # noqa: S101 - narrowing for the type checker
        drafts = [d for d in plan.topics if d.name.strip()]

    # Resolve references; drop unknown ones.
    assigned: list[list[uuid.UUID]] = []
    owner: dict[uuid.UUID, int] = {}
    for t_idx, draft in enumerate(drafts):
        ids = []
        for ref in dict.fromkeys(draft.slide_refs):
            if 1 <= ref <= len(order):
                ids.append(order[ref - 1])
                owner.setdefault(order[ref - 1], t_idx)
        assigned.append(ids)
    # Attach left-out slides to the previous slide's topic (or the first topic).
    backfilled: set[uuid.UUID] = set()
    if drafts:
        current = 0
        for sid in order:
            if sid in owner:
                current = owner[sid]
            else:
                assigned[current].append(sid)
                owner[sid] = current
                backfilled.add(sid)
    if backfilled:
        log.warning(
            "Topic model left %d of %d slides out of every topic (backfilled) for course %s.",
            len(backfilled),
            len(order),
            course_id,
        )
    elif order and not drafts:
        log.warning(
            "Topic model returned no topics for course %s; %d slides are in no topic.",
            course_id,
            len(order),
        )

    return _save(services, course_id, drafts, assigned, backfilled)


def _save(
    services: Services,
    course_id: uuid.UUID,
    drafts: list[TopicDraft],
    assigned: list[list[uuid.UUID]],
    backfilled: set[uuid.UUID],
) -> list[Topic]:
    with services.sessionmaker() as session:
        existing = {
            _norm(t.name): t
            for t in session.scalars(select(Topic).where(Topic.course_id == course_id))
        }
        keep: list[Topic] = []
        for i, (draft, slide_ids) in enumerate(zip(drafts, assigned, strict=True)):
            key = _norm(draft.name)
            topic = existing.pop(key, None)
            if topic is None:
                topic = Topic(course_id=course_id)
                session.add(topic)
            topic.name = draft.name.strip()[:200]
            topic.description = draft.description.strip()
            topic.order = i
            topic.slide_links = [
                TopicSlide(slide_id=sid, source="backfill" if sid in backfilled else "model")
                for sid in dict.fromkeys(slide_ids)
            ]
            keep.append(topic)
        for stale in existing.values():
            session.delete(stale)
        session.commit()
        for t in keep:
            session.refresh(t)
        return keep

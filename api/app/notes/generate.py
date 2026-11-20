"""Study-notes generation where every point cites the slides it came from.

Per topic (plus one section for slides in no topic), slides are sent in batches as
``[n] title: text``. The model returns points, each citing bracket numbers, and may list
slides with nothing to revise under ``skipped`` with a reason. Then, in code:

1. Citations to numbers that were not in the prompt are dropped (and counted); a point left
   with no valid citation is dropped.
2. Slides of the batch that are neither cited nor skipped get one gap pass: a second call
   with only those slides.
3. Whatever is still uncited is not hidden or backfilled. ``app.notes.coverage`` reports it
   as missing.
"""

import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.ai.tracking import TrackedLLM
from app.models import Document, NoteSection, Slide, Topic, TopicSlide
from app.notes.coverage import CoverageReport, SlideInfo, check_coverage
from app.services import Services

log = logging.getLogger(__name__)

BATCH_SLIDES = 25
SLIDE_CHARS = 1500
UNTOPICED_HEADING = "Slides not in any topic"

NOTES_SYSTEM = (
    "You write exam revision notes for a university course, strictly from its slides.\n"
    "You get slides as `[n] title: text`, where n is a reference number.\n"
    "Rules:\n"
    "- Each point is one definition, formula, method, result or key fact a student should "
    "revise, written concisely in your own words.\n"
    "- Every point cites the slides it comes from in slide_refs, using only the bracketed "
    "numbers n you were given. Never write a point the slides do not support.\n"
    "- Cover every slide: each slide is cited by at least one point, or listed in skipped "
    "with a short reason when it has nothing to revise (a title, agenda or admin slide, or "
    "a duplicate of another slide).\n"
    "- Keep formulas exact as written on the slide."
)

GAP_INTRO = (
    "These slides were not cited by the notes written so far. Write points for each of "
    "them, or list a slide under skipped with a reason if it truly has nothing to revise."
)


class PointDraft(BaseModel):
    text: str = Field(description="One revision point.")
    slide_refs: list[int] = Field(
        description="Bracketed numbers of the slides this point comes from (at least one)."
    )


class SkipDraft(BaseModel):
    slide_ref: int = Field(description="Bracketed number of a slide with nothing to revise.")
    reason: str = Field(description="Short reason, e.g. 'title slide' or 'duplicate of [3]'.")


class NotesDraft(BaseModel):
    points: list[PointDraft]
    skipped: list[SkipDraft]


@dataclass
class _Group:
    heading: str
    topic_id: uuid.UUID | None
    description: str
    slides: list[Slide]


@dataclass
class _SectionOut:
    points: list[dict] = field(default_factory=list)
    skipped: dict[uuid.UUID, str] = field(default_factory=dict)
    invalid_refs: int = 0

    def cited(self) -> set[uuid.UUID]:
        return {uuid.UUID(s) for p in self.points for s in p["slide_ids"]}


def _clean(text: str, limit: int) -> str:
    flat = " ".join(text.replace("[", "(").replace("]", ")").split())
    return flat[:limit]


def build_prompt(heading: str, description: str, slides: list[Slide], intro: str = "") -> str:
    lines = [
        f"[{i}] {_clean(s.title or '', 120) or '(untitled)'}: {_clean(s.text, SLIDE_CHARS)}"
        for i, s in enumerate(slides, start=1)
    ]
    head = f"Topic: {heading}" + (f"\n{description}" if description else "")
    parts = [head]
    if intro:
        parts.append(intro)
    parts.append(f"{len(slides)} slides:\n" + "\n".join(lines))
    parts.append("Write the revision notes.")
    return "\n\n".join(parts)


def _apply(draft: NotesDraft, slides: list[Slide], out: _SectionOut) -> None:
    """Resolve bracket numbers to slide ids; drop and count numbers outside the batch."""
    for point in draft.points:
        text = point.text.strip()
        ids: list[str] = []
        for ref in dict.fromkeys(point.slide_refs):
            if 1 <= ref <= len(slides):
                ids.append(str(slides[ref - 1].id))
            else:
                out.invalid_refs += 1
        if text and ids:
            out.points.append({"text": text, "slide_ids": ids})
    for skip in draft.skipped:
        if 1 <= skip.slide_ref <= len(slides):
            reason = skip.reason.strip()[:200] or "no reason given"
            out.skipped.setdefault(slides[skip.slide_ref - 1].id, reason)
        else:
            out.invalid_refs += 1


def _run_batch(llm: TrackedLLM, group: _Group, slides: list[Slide], out: _SectionOut) -> None:
    prompt = build_prompt(group.heading, group.description, slides)
    draft, _ = llm.generate_json(
        system=NOTES_SYSTEM, prompt=prompt, schema=NotesDraft, tier="smart", max_tokens=8000
    )
    assert isinstance(draft, NotesDraft)  # noqa: S101 - narrowing for the type checker
    _apply(draft, slides, out)

    cited = out.cited()
    gaps = [s for s in slides if s.id not in cited and s.id not in out.skipped]
    if not gaps:
        return
    log.info(
        "Notes for %r missed %d of %d slides; gap pass.",
        group.heading,
        len(gaps),
        len(slides),
    )
    prompt = build_prompt(group.heading, group.description, gaps, intro=GAP_INTRO)
    draft, _ = llm.with_purpose("notes_gap").generate_json(
        system=NOTES_SYSTEM, prompt=prompt, schema=NotesDraft, tier="smart", max_tokens=8000
    )
    assert isinstance(draft, NotesDraft)  # noqa: S101
    _apply(draft, gaps, out)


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


def _groups(services: Services, course_id: uuid.UUID, slides: list[Slide]) -> list[_Group]:
    with_text = [s for s in slides if s.text.strip()]
    by_id = {s.id: s for s in with_text}
    position = {s.id: i for i, s in enumerate(with_text)}
    with services.sessionmaker() as session:
        topics = list(
            session.scalars(select(Topic).where(Topic.course_id == course_id).order_by(Topic.order))
        )
        links = session.execute(
            select(TopicSlide.topic_id, TopicSlide.slide_id).where(
                TopicSlide.topic_id.in_([t.id for t in topics])
            )
        ).all()
    members: dict[uuid.UUID, list[uuid.UUID]] = {t.id: [] for t in topics}
    for topic_id, slide_id in links:
        if slide_id in by_id:
            members[topic_id].append(slide_id)

    groups: list[_Group] = []
    in_topic: set[uuid.UUID] = set()
    for t in topics:
        ids = sorted(members[t.id], key=position.__getitem__)
        if ids:
            in_topic.update(ids)
            groups.append(_Group(t.name, t.id, t.description, [by_id[i] for i in ids]))
    leftover = [s for s in with_text if s.id not in in_topic]
    if leftover:
        groups.append(_Group(UNTOPICED_HEADING, None, "", leftover))
    return groups


def generate_notes(
    services: Services,
    course_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> list[NoteSection]:
    """(Re)generate the course's study notes, replacing any previous ones."""
    slides = _course_slides(services, course_id)
    groups = _groups(services, course_id, slides)
    llm = TrackedLLM(
        services.llm, services.sessionmaker, purpose="notes", course_id=course_id, job_id=job_id
    )
    batches = sum(-(-len(g.slides) // BATCH_SLIDES) for g in groups)
    done = 0
    sections: list[NoteSection] = []
    for order, group in enumerate(groups):
        out = _SectionOut()
        for start in range(0, len(group.slides), BATCH_SLIDES):
            _run_batch(llm, group, group.slides[start : start + BATCH_SLIDES], out)
            done += 1
            if progress:
                progress(done / batches)
        cited = out.cited()
        sections.append(
            NoteSection(
                course_id=course_id,
                topic_id=group.topic_id,
                heading=group.heading[:200],
                order=order,
                points=out.points,
                skipped=[
                    {"slide_id": str(sid), "reason": reason}
                    for sid, reason in out.skipped.items()
                    if sid not in cited
                ],
                invalid_refs=out.invalid_refs,
            )
        )

    with services.sessionmaker() as session:
        session.execute(delete(NoteSection).where(NoteSection.course_id == course_id))
        session.add_all(sections)
        session.commit()

    report = course_coverage(services, course_id)
    log.info(
        "Notes for course %s: %d/%d slides with text cited, %d skipped with a reason, "
        "%d missing, %d invalid citations dropped.",
        course_id,
        len(report.cited),
        report.slides_with_text,
        len(report.skipped),
        len(report.missing),
        report.invalid_citations_dropped,
    )
    return sections


def course_coverage(services: Services, course_id: uuid.UUID) -> CoverageReport:
    slides = _course_slides(services, course_id)
    with services.sessionmaker() as session:
        sections = list(
            session.scalars(select(NoteSection).where(NoteSection.course_id == course_id))
        )
    return coverage_from_sections(slides, sections)


def coverage_from_sections(slides: list[Slide], sections: list[NoteSection]) -> CoverageReport:
    cited = {uuid.UUID(s) for sec in sections for p in sec.points for s in p["slide_ids"]}
    skips: dict[uuid.UUID, str] = {}
    for sec in sections:
        for item in sec.skipped:
            skips.setdefault(uuid.UUID(item["slide_id"]), item["reason"])
    infos = [
        SlideInfo(s.id, s.document_id, s.number, s.title, bool(s.text.strip())) for s in slides
    ]
    return check_coverage(
        infos,
        cited,
        skips,
        generated=bool(sections),
        invalid_citations_dropped=sum(sec.invalid_refs for sec in sections),
    )

"""Explanation decks: the AI re-explains a slide deck in easier language, grouped by topic.

The deck's slides are grouped by the course's topics (slides in no topic form one last
group) and sent in batches as ``[n] title: text``. The model returns explanation slides,
each citing the bracket numbers of the original slides it explains, and may list slides with
nothing to explain under ``skipped`` with a reason. Then, in code:

1. Citations to numbers that were not in the prompt are dropped (and counted); an
   explanation slide left with no valid citation is dropped.
2. Slides of the batch that are neither explained nor skipped get one gap pass.
3. Accuracy: every formula an explanation slide quotes must appear on the slides it cites
   (checked in code), and a second AI pass reviews each explanation against its slides and
   flags anything the slides don't support. Both are stored as ``issues`` on the slide.
4. Coverage is computed by ``app.notes.coverage.check_coverage``, the same set arithmetic
   as for study notes: whatever is still unexplained shows up as missing.

Finally the deck is rendered (``app.explain.render``) and its PDF registered as a document of
kind ``explanation`` so the reader's margin pads work on it.
"""

import io
import logging
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import PurePath

from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from app.ai.tracking import TrackedLLM
from app.explain import render
from app.explain.styles import STYLES, style_prompt
from app.models import Document, Explanation, Slide, Topic, TopicSlide, utcnow
from app.notes.coverage import CoverageReport, SlideInfo, check_coverage
from app.services import Services

log = logging.getLogger(__name__)

BATCH_SLIDES = 20
SLIDE_CHARS = 1500
UNTOPICED_HEADING = "Other slides"
MAX_TITLE = 200
MAX_EXPLANATION = 6000
MAX_TERMS = 12
MAX_FORMULAS = 12

SYSTEM_RULES = (
    "You turn university lecture slides into explanation slides that help a student "
    "understand them.\n"
    "You get the slides of one topic as `[n] title: text`, where n is a reference number.\n"
    "Rules:\n"
    "- Group the ideas into explanation slides by idea, not one per original slide. Each "
    "explanation slide covers one idea and lists every original slide it explains in "
    "slide_refs, using only the bracketed numbers n you were given.\n"
    "- Explain every slide: each slide is cited by at least one explanation slide, or "
    "listed in skipped with a short reason when there is nothing to explain (a title, "
    "agenda or admin slide, or a duplicate of another slide).\n"
    "- Stay faithful to the slides. Never state as course content anything the slides do "
    "not support. Background you add to make an idea clear must be standard and correct.\n"
    "- explanation: the explanation itself, in paragraphs separated by blank lines; lines "
    "starting with '- ' are bullet points.\n"
    "- key_terms: technical terms from the slides with a plain-language meaning.\n"
    "- formulas: formulas or equations from the cited slides, copied exactly as written "
    "on the slide. Leave it empty when the slides have none.\n"
    "- example: a short concrete example or analogy that makes the idea click (it may "
    "use made-up numbers, which must be correct). Leave it empty if none helps."
)

GAP_INTRO = (
    "These slides were not explained by the explanation slides written so far. Write "
    "explanation slides for them, or list a slide under skipped with a reason if it truly "
    "has nothing to explain."
)

REVIEW_SYSTEM = (
    "You check explanation slides written for students against the original lecture "
    "slides they cite. Original slides are given as `[n] title: text`, explanation slides "
    "as `E<k>` blocks with the original slides they cite.\n"
    "Report only real problems: a statement that contradicts the original slides, a fact "
    "presented as course content that the slides do not support, a wrong formula, or an "
    "example whose arithmetic or logic is wrong. Simplified wording is not a problem. "
    "explanation_ref is k from E<k>. Return an empty list when everything is faithful."
)


class TermDraft(BaseModel):
    term: str
    meaning: str


class ExplSlideDraft(BaseModel):
    title: str = Field(description="Short title of the idea this slide explains.")
    explanation: str = Field(description="The explanation, in easier language.")
    key_terms: list[TermDraft] = Field(description="Terms from the slides, explained.")
    formulas: list[str] = Field(description="Formulas copied exactly from the cited slides.")
    example: str = Field(description="A short example or analogy, or an empty string.")
    slide_refs: list[int] = Field(
        description="Bracketed numbers of the original slides this explains (at least one)."
    )


class SkipDraft(BaseModel):
    slide_ref: int = Field(description="Bracketed number of a slide with nothing to explain.")
    reason: str = Field(description="Short reason, e.g. 'title slide' or 'duplicate of [3]'.")


class ExplainDraft(BaseModel):
    slides: list[ExplSlideDraft]
    skipped: list[SkipDraft]


class IssueDraft(BaseModel):
    explanation_ref: int = Field(description="k of the E<k> explanation slide.")
    problem: str = Field(description="What is wrong, quoting the explanation.")


class ReviewDraft(BaseModel):
    issues: list[IssueDraft]


@dataclass
class _Group:
    heading: str
    slides: list[Slide]


@dataclass
class _Out:
    slides: list[dict] = field(default_factory=list)
    skipped: dict[uuid.UUID, str] = field(default_factory=dict)
    invalid_refs: int = 0

    def cited(self) -> set[uuid.UUID]:
        return {uuid.UUID(s) for sl in self.slides for s in sl["slide_ids"]}


# -- prompts ------------------------------------------------------------------------------


def _clean(text: str, limit: int) -> str:
    flat = " ".join(text.replace("[", "(").replace("]", ")").split())
    return flat[:limit]


def system_prompt(style: str, instructions: str) -> str:
    return f"{SYSTEM_RULES}\n\nStyle:\n{style_prompt(style, instructions)}"


def build_prompt(heading: str, slides: list[Slide], intro: str = "") -> str:
    lines = [
        f"[{i}] {_clean(s.title or '', 120) or '(untitled)'}: {_clean(s.text, SLIDE_CHARS)}"
        for i, s in enumerate(slides, start=1)
    ]
    parts = [f"Topic: {heading}"]
    if intro:
        parts.append(intro)
    parts.append(f"{len(slides)} slides:\n" + "\n".join(lines))
    parts.append("Write the explanation slides.")
    return "\n\n".join(parts)


def build_review_prompt(slides: list[Slide], drafts: list[dict], by_id: dict[str, int]) -> str:
    lines = [
        f"[{i}] {_clean(s.title or '', 120) or '(untitled)'}: {_clean(s.text, SLIDE_CHARS)}"
        for i, s in enumerate(slides, start=1)
    ]
    blocks = []
    for k, d in enumerate(drafts, start=1):
        refs = ", ".join(f"[{by_id[s]}]" for s in d["slide_ids"] if s in by_id)
        terms = "; ".join(f"{t['term']}: {t['meaning']}" for t in d["key_terms"])
        parts = [f"E{k} (cites {refs}) {d['title']}", d["explanation"]]
        if terms:
            parts.append(f"Key terms: {terms}")
        if d["formulas"]:
            parts.append("Formulas: " + " | ".join(d["formulas"]))
        if d["example"]:
            parts.append(f"Example: {d['example']}")
        blocks.append("\n".join(parts))
    return (
        "Original slides:\n"
        + "\n".join(lines)
        + "\n\nExplanation slides:\n\n"
        + "\n\n".join(blocks)
        + "\n\nList the problems."
    )


# -- applying model output -------------------------------------------------------------


def _apply(draft: ExplainDraft, slides: list[Slide], heading: str, out: _Out) -> list[dict]:
    """Resolve bracket numbers to slide ids; drop and count numbers outside the batch.
    Returns the explanation slides added."""
    added: list[dict] = []
    for item in draft.slides:
        ids: list[str] = []
        for ref in dict.fromkeys(item.slide_refs):
            if 1 <= ref <= len(slides):
                ids.append(str(slides[ref - 1].id))
            else:
                out.invalid_refs += 1
        explanation = item.explanation.strip()[:MAX_EXPLANATION]
        if not ids or not explanation:
            continue
        added.append(
            {
                "topic": heading[:MAX_TITLE],
                "title": " ".join(item.title.split())[:MAX_TITLE] or heading[:MAX_TITLE],
                "explanation": explanation,
                "key_terms": [
                    {"term": t.term.strip()[:120], "meaning": t.meaning.strip()[:600]}
                    for t in item.key_terms[:MAX_TERMS]
                    if t.term.strip() and t.meaning.strip()
                ],
                "formulas": [f.strip()[:400] for f in item.formulas[:MAX_FORMULAS] if f.strip()],
                "example": item.example.strip()[:2000],
                "slide_ids": ids,
                "issues": [],
            }
        )
    for skip in draft.skipped:
        if 1 <= skip.slide_ref <= len(slides):
            reason = skip.reason.strip()[:200] or "no reason given"
            out.skipped.setdefault(slides[skip.slide_ref - 1].id, reason)
        else:
            out.invalid_refs += 1
    out.slides.extend(added)
    return added


_SPACE = re.compile(r"\s+")
# Minus sign, en and em dashes, multiplication sign, middle and dot operators.
_DASHES = str.maketrans(
    dict.fromkeys(map(chr, (0x2212, 0x2013, 0x2014)), "-")
    | {chr(0xD7): "x", chr(0xB7): "*", chr(0x22C5): "*"}
)


def _norm_formula(text: str) -> str:
    return _SPACE.sub("", text.translate(_DASHES)).lower()


def formula_issues(item: dict, slide_text: Callable[[str], str]) -> list[dict]:
    """Formulas the explanation quotes that are not written on any slide it cites."""
    source = _norm_formula(" ".join(slide_text(s) for s in item["slide_ids"]))
    return [
        {
            "kind": "formula",
            "detail": f"The formula “{f}” isn't written like this on the slides it cites.",
        }
        for f in item["formulas"]
        if _norm_formula(f) and _norm_formula(f) not in source
    ]


def _review(llm: TrackedLLM, slides: list[Slide], added: list[dict]) -> None:
    """Attach formula and AI-review issues to the newly added explanation slides."""
    if not added:
        return
    text_of = {str(s.id): f"{s.title or ''} {s.text}" for s in slides}
    for item in added:
        item["issues"].extend(formula_issues(item, lambda sid: text_of.get(sid, "")))
    by_id = {str(s.id): i for i, s in enumerate(slides, start=1)}
    review, _ = llm.with_purpose("explain_review").generate_json(
        system=REVIEW_SYSTEM,
        prompt=build_review_prompt(slides, added, by_id),
        schema=ReviewDraft,
        tier="smart",
        max_tokens=4000,
    )
    assert isinstance(review, ReviewDraft)  # noqa: S101 - narrowing for the type checker
    for issue in review.issues:
        problem = issue.problem.strip()[:600]
        if problem and 1 <= issue.explanation_ref <= len(added):
            added[issue.explanation_ref - 1]["issues"].append({"kind": "review", "detail": problem})


def _run_batch(llm: TrackedLLM, system: str, group: _Group, slides: list[Slide], out: _Out) -> None:
    draft, _ = llm.generate_json(
        system=system,
        prompt=build_prompt(group.heading, slides),
        schema=ExplainDraft,
        tier="smart",
        max_tokens=12000,
    )
    assert isinstance(draft, ExplainDraft)  # noqa: S101
    _review(llm, slides, _apply(draft, slides, group.heading, out))

    cited = out.cited()
    gaps = [s for s in slides if s.id not in cited and s.id not in out.skipped]
    if not gaps:
        return
    log.info(
        "Explanation of %r missed %d of %d slides; gap pass.", group.heading, len(gaps), len(slides)
    )
    draft, _ = llm.with_purpose("explain_gap").generate_json(
        system=system,
        prompt=build_prompt(group.heading, gaps, intro=GAP_INTRO),
        schema=ExplainDraft,
        tier="smart",
        max_tokens=12000,
    )
    assert isinstance(draft, ExplainDraft)  # noqa: S101
    _review(llm, gaps, _apply(draft, gaps, group.heading, out))


# -- loading -------------------------------------------------------------------------------


def deck_slides(services: Services, document_id: uuid.UUID) -> list[Slide]:
    with services.sessionmaker() as session:
        return list(
            session.scalars(
                select(Slide).where(Slide.document_id == document_id).order_by(Slide.number)
            )
        )


def _groups(services: Services, course_id: uuid.UUID, slides: list[Slide]) -> list[_Group]:
    """The deck's slides with text, grouped by the course's topics, in lecture order."""
    with_text = [s for s in slides if s.text.strip()]
    by_id = {s.id: s for s in with_text}
    position = {s.id: i for i, s in enumerate(with_text)}
    with services.sessionmaker() as session:
        topics = list(
            session.scalars(select(Topic).where(Topic.course_id == course_id).order_by(Topic.order))
        )
        links = session.execute(
            select(TopicSlide.topic_id, TopicSlide.slide_id).where(
                TopicSlide.slide_id.in_(list(by_id))
            )
        ).all()
    members: dict[uuid.UUID, list[uuid.UUID]] = {t.id: [] for t in topics}
    for topic_id, slide_id in links:
        if topic_id in members:
            members[topic_id].append(slide_id)

    groups: list[tuple[int, _Group]] = []
    in_topic: set[uuid.UUID] = set()
    for t in topics:
        ids = sorted(set(members[t.id]) - in_topic, key=position.__getitem__)
        if ids:
            in_topic.update(ids)
            groups.append((position[ids[0]], _Group(t.name, [by_id[i] for i in ids])))
    leftover = [s for s in with_text if s.id not in in_topic]
    if leftover:
        groups.append((position[leftover[0].id], _Group(UNTOPICED_HEADING, leftover)))
    return [g for _, g in sorted(groups, key=lambda pair: pair[0])]


# -- coverage --------------------------------------------------------------------------


def coverage_of(slides: list[Slide], explanation: Explanation) -> CoverageReport:
    cited = {uuid.UUID(s) for item in explanation.slides for s in item["slide_ids"]}
    skips = {uuid.UUID(s["slide_id"]): s["reason"] for s in explanation.skipped}
    infos = [
        SlideInfo(s.id, s.document_id, s.number, s.title, bool(s.text.strip())) for s in slides
    ]
    return check_coverage(
        infos,
        cited,
        skips,
        generated=explanation.finished_at is not None,
        invalid_citations_dropped=explanation.invalid_refs,
    )


# -- the whole run -----------------------------------------------------------------------


def output_filename(source: str) -> str:
    return f"{PurePath(source).stem or 'slides'} (explained).pdf"[:255]


def _storage_key(explanation_id: uuid.UUID, fmt: str) -> str:
    return f"explanations/{explanation_id}.{fmt}"


def _write_all(
    llm: TrackedLLM, system: str, groups: list[_Group], progress: Callable[[float], None] | None
) -> _Out:
    batches = sum(-(-len(g.slides) // BATCH_SLIDES) for g in groups)
    total = batches + 1  # + rendering
    done = 0
    out = _Out()
    for group in groups:
        for start in range(0, len(group.slides), BATCH_SLIDES):
            _run_batch(llm, system, group, group.slides[start : start + BATCH_SLIDES], out)
            done += 1
            if progress:
                progress(done / total)
    return out


def _deck(out: _Out, slides: list[Slide], source_name: str, style: str) -> render.Deck:
    number_of = {str(s.id): s.number for s in slides}
    return render.Deck(
        title=f"{PurePath(source_name).stem or 'Slides'}, explained",
        subtitle=STYLES.get(style, STYLES["simple"]).label,
        slides=[
            render.DeckSlide(
                topic=item["topic"],
                title=item["title"],
                explanation=item["explanation"],
                key_terms=[(t["term"], t["meaning"]) for t in item["key_terms"]],
                formulas=item["formulas"],
                example=item["example"],
                source_numbers=sorted(number_of[s] for s in item["slide_ids"] if s in number_of),
            )
            for item in out.slides
        ],
    )


def _write_files(
    services: Services, explanation_id: uuid.UUID, deck: render.Deck, out: _Out, formats: list[str]
) -> tuple[bytes, dict[str, str]]:
    """Render and store the PDF (always) and the other chosen formats. Records each
    explanation slide's pages in the PDF on ``out.slides``."""
    pdf, pages = render.to_pdf(deck)
    for item, span in zip(out.slides, pages, strict=True):
        item["pages"] = list(span)
    files = {"pdf": _storage_key(explanation_id, "pdf")}
    services.storage.save(files["pdf"], io.BytesIO(pdf))
    if "html" in formats:
        files["html"] = _storage_key(explanation_id, "html")
        services.storage.save(files["html"], io.BytesIO(render.to_html(deck).encode("utf-8")))
    if "pptx" in formats:
        files["pptx"] = _storage_key(explanation_id, "pptx")
        services.storage.save(files["pptx"], io.BytesIO(render.to_pptx(deck)))
    return pdf, files


def generate_explanation(
    services: Services,
    explanation_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> Explanation:
    """Write, check and render one explanation deck (replacing any earlier attempt's output)."""
    with services.sessionmaker() as session:
        explanation = session.get(Explanation, explanation_id)
        if explanation is None:
            raise LookupError(f"explanation {explanation_id} not found")
        source = session.get(Document, explanation.document_id)
        if source is None:
            raise LookupError(f"document {explanation.document_id} not found")
        course_id, document_id = explanation.course_id, source.id
        style, instructions = explanation.style, explanation.instructions
        formats = list(explanation.formats)
        source_name = source.filename

    slides = deck_slides(services, document_id)
    groups = _groups(services, course_id, slides)
    llm = TrackedLLM(
        services.llm,
        services.sessionmaker,
        purpose="explain",
        course_id=course_id,
        document_id=document_id,
        job_id=job_id,
    )
    out = _write_all(llm, system_prompt(style, instructions), groups, progress)
    cited = out.cited()
    skipped = [
        {"slide_id": str(sid), "reason": reason}
        for sid, reason in out.skipped.items()
        if sid not in cited
    ]
    deck = _deck(out, slides, source_name, style)
    pdf, files = _write_files(services, explanation_id, deck, out, formats)

    with services.sessionmaker() as session:
        explanation = session.get(Explanation, explanation_id)
        if explanation is None:  # deleted while running
            for key in files.values():
                services.storage.delete(key)
            raise LookupError(f"explanation {explanation_id} was deleted")
        if explanation.output_document_id is not None:
            # A retry after a crash: replace the earlier output (core delete, so the
            # database cascades).
            session.execute(delete(Document).where(Document.id == explanation.output_document_id))
        doc = Document(
            course_id=course_id,
            kind="explanation",
            filename=output_filename(source_name),
            content_type="application/pdf",
            size_bytes=len(pdf),
            storage_key=files["pdf"],
            page_count=render.page_count(pdf),
            status="ready",
            progress=1.0,
        )
        session.add(doc)
        session.flush()
        explanation.output_document_id = doc.id
        explanation.slides = out.slides
        explanation.skipped = skipped
        explanation.invalid_refs = out.invalid_refs
        explanation.files = files
        explanation.finished_at = utcnow()
        session.commit()
        session.refresh(explanation)
        session.expunge(explanation)
    if progress:
        progress(1.0)

    report = coverage_of(slides, explanation)
    log.info(
        "Explanation %s: %d explanation slides; %d/%d slides with text explained, "
        "%d skipped, %d missing, %d invalid citations dropped.",
        explanation_id,
        len(out.slides),
        len(report.cited),
        report.slides_with_text,
        len(report.skipped),
        len(report.missing),
        report.invalid_citations_dropped,
    )
    return explanation

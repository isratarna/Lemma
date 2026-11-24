"""The plain-chat baseline: "why not just give ChatGPT or Claude the slides?"

The same provider and models as Lemma get the same material, with no retrieval, no verifier,
no coverage check and no citation filtering: all the slides (numbered) and the past papers go
in one prompt, then the model is asked for complete study notes and, in the answers stage,
for each gold question's answer. It is scored with the same code as Lemma: the share of
slides its notes cite, answer correctness with ``compare_answers``, and citation precision
judged by hand on a blind sample.

Fairness notes (also in the report):

- The prompt is the course as plain text. A real student would paste or attach files; the
  text is what a model sees either way.
- Past papers are included as raw page text (before question splitting).
- If the course does not fit in ``--baseline-max-chars``, slides come first and the rest
  is cut; slides that never reached the model count as not covered, as they would in a chat.
"""

import uuid
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, Field
from sqlalchemy import select

from app.ai.tracking import TrackedLLM
from app.models import Document, DocumentPage
from eval.context import EvalContext, NotePointRow, SlideRow, delta
from eval.metrics import pct, ratio
from eval.stages import skipped

SLIDE_CHARS = 4000

NOTES_SYSTEM = (
    "You are a study assistant. Below is a course's lecture material: slides numbered [n], "
    "then past exam papers. Write complete study notes for the whole course, organised by "
    "topic. For every point, give the numbers of the slides it comes from.\n\n"
)
ANSWER_SYSTEM = (
    "You are a study assistant. Below is a course's lecture material: slides numbered [n], "
    "then past exam papers. Answer the exam question the student asks, using the material. "
    "Show the working. Give the final answer on its own, as just the value or expression "
    "(null for a prose answer), and the numbers of the slides you used.\n\n"
)


class BaselinePoint(BaseModel):
    text: str = Field(description="One study-note point.")
    slides: list[int] = Field(description="Numbers [n] of the slides it comes from.")


class BaselineSection(BaseModel):
    heading: str
    points: list[BaselinePoint]


class BaselineNotes(BaseModel):
    sections: list[BaselineSection]


class BaselineAnswer(BaseModel):
    answer: str = Field(description="The worked answer.")
    final_answer: str | None = Field(
        default=None, description="Only the final value or expression; null for prose."
    )
    slides: list[int] = Field(default_factory=list, description="Numbers [n] of slides used.")


@dataclass
class Material:
    text: str
    #: Slide number in the prompt ([n]) -> slide.
    by_label: dict[int, SlideRow]
    slides_in_prompt: int
    slides_total: int
    papers_chars: int
    truncated: bool
    notes: list[str] = field(default_factory=list)


def _flat(text: str, limit: int) -> str:
    return " ".join(text.replace("[", "(").replace("]", ")").split())[:limit]


def build_material(ctx: EvalContext) -> Material:
    budget = ctx.options.baseline_max_chars
    slides = ctx.slides()
    lines: list[str] = []
    by_label: dict[int, SlideRow] = {}
    used = 0
    truncated = False
    for slide in slides:
        if not slide.text.strip():
            continue
        line = f"[{len(by_label) + 1}] {slide.deck}, slide {slide.number}" + (
            f" ({_flat(slide.title, 120)})" if slide.title else ""
        )
        line += f": {_flat(slide.text, SLIDE_CHARS)}"
        if used + len(line) > budget:
            truncated = True
            break
        by_label[len(by_label) + 1] = slide
        lines.append(line)
        used += len(line) + 1
    paper_lines: list[str] = []
    with ctx.services.sessionmaker() as session:
        pages = session.execute(
            select(Document.filename, DocumentPage.page, DocumentPage.text)
            .join(DocumentPage, DocumentPage.document_id == Document.id)
            .where(Document.course_id == ctx.course_id, Document.kind == "past_paper")
            .order_by(Document.created_at, Document.id, DocumentPage.page)
        ).all()
    papers_chars = 0
    for filename, page, text in pages:
        chunk = f"--- {filename}, page {page} ---\n{text.strip()}"
        if used + papers_chars + len(chunk) > budget:
            truncated = True
            break
        paper_lines.append(chunk)
        papers_chars += len(chunk) + 1
    body = "LECTURE SLIDES\n" + "\n".join(lines)
    if paper_lines:
        body += "\n\nPAST EXAM PAPERS\n" + "\n".join(paper_lines)
    notes = []
    if truncated:
        notes.append(
            f"The course did not fit in {budget:,} characters: {len(by_label)} of "
            f"{sum(1 for s in slides if s.text.strip())} slides with text were sent."
        )
    return Material(
        text=body,
        by_label=by_label,
        slides_in_prompt=len(by_label),
        slides_total=len(slides),
        papers_chars=papers_chars,
        truncated=truncated,
        notes=notes,
    )


def material(ctx: EvalContext) -> Material:
    if "baseline_material" not in ctx.shared:
        ctx.shared["baseline_material"] = build_material(ctx)
    return ctx.shared["baseline_material"]


def _llm(ctx: EvalContext, purpose: str) -> TrackedLLM:
    return TrackedLLM(
        ctx.services.llm,
        ctx.services.sessionmaker,
        purpose=purpose,
        course_id=ctx.course_id,
        cache=ctx.options.cache,
    )


def answer_question(ctx: EvalContext, question: str, marks: float | None) -> BaselineAnswer:
    """One plain-chat answer: the whole course in ``system`` (so a caching provider pays for
    it once), the question in ``prompt``."""
    mat = material(ctx)
    head = "Question" + (f" ({marks:g} marks)" if marks else "") + ":\n" + question
    obj, _usage = _llm(ctx, "eval_baseline_answer").generate_json(
        system=ANSWER_SYSTEM + mat.text,
        prompt=head + "\n\nAnswer it.",
        schema=BaselineAnswer,
        tier="smart",
        max_tokens=4000,
    )
    assert isinstance(obj, BaselineAnswer)  # noqa: S101 - narrowing for the type checker
    return obj


def run(ctx: EvalContext) -> dict[str, Any]:
    if not ctx.options.baseline:
        return skipped("Disabled with --no-baseline.")
    slides = [s for s in ctx.slides() if s.text.strip()]
    if not slides:
        return skipped("The course has no slides with text to give the plain chat.")
    mat = material(ctx)
    before = ctx.ledger()
    obj, _usage = _llm(ctx, "eval_baseline_notes").generate_json(
        system=NOTES_SYSTEM + mat.text,
        prompt="Write the complete study notes now.",
        schema=BaselineNotes,
        tier="smart",
        max_tokens=ctx.options.baseline_max_tokens,
    )
    assert isinstance(obj, BaselineNotes)  # noqa: S101
    spent = delta(ctx.ledger(), before)

    points: list[NotePointRow] = []
    invalid = 0
    for section in obj.sections:
        for p in section.points:
            ids: list[uuid.UUID] = []
            for ref in dict.fromkeys(p.slides):
                slide = mat.by_label.get(ref)
                if slide is None:
                    invalid += 1
                else:
                    ids.append(slide.id)
            # An uncited point stays: plain chat has no rule against it, and the evaluation
            # reports how many there were. It just cannot be sampled for citation precision.
            points.append(NotePointRow(section.heading, p.text, tuple(ids)))
    ctx.shared["baseline_notes"] = points

    cited = {sid for p in points for sid in p.slide_ids}
    with_text_ids = {s.id for s in slides}
    cited_with_text = cited & with_text_ids
    return {
        "status": "ok",
        "slides_total": len(ctx.slides()),
        "slides_with_text": len(slides),
        "slides_in_prompt": mat.slides_in_prompt,
        "prompt_chars": len(mat.text),
        "truncated": mat.truncated,
        "notes": mat.notes,
        "points": len(points),
        "points_without_citation": sum(1 for p in points if not p.slide_ids),
        "invalid_citations": invalid,
        "coverage": {
            "cited": len(cited_with_text),
            "percent_cited": pct(ratio(len(cited_with_text), len(slides))),
            "never_cited": len(slides) - len(cited_with_text),
        },
        "cost": {"usd": spent["cost_usd"], "seconds": spent["latency_s"]},
    }

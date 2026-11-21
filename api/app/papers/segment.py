"""Past-paper question segmentation: page texts -> questions and sub-questions.

The smart model reads the paper's page texts (already extracted and OCR'd at ingestion) and
returns every question as ``{label, parent_label, page, text, marks, has_figure}`` plus the
paper's year / term / exam type. Then, in code:

1. Labels are normalised (``Q3 b ii`` -> ``3(b)(ii)``) and deduplicated; a parent label that
   does not exist is inferred from the label itself (``3(b)(ii)`` -> ``3(b)``).
2. **Grounding check.** Question texts must come from the paper: the share of their word
   bigrams that appear in the page texts has to reach ``GROUNDING_MIN``. A model that
   paraphrases or invents questions (or the offline FakeLLM) fails it, and the regex
   segmenter (``heuristic_segment``) is used instead. ``Paper.segmenter`` records which.
3. Questions are upserted by ``(document_id, label)``, so a re-run keeps the ids that topic
   labels, answers and quiz attempts point at.
"""

import itertools
import logging
import re
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.text import tokenize
from app.ai.tracking import TrackedLLM
from app.models import Document, DocumentPage, Paper, Question, utcnow
from app.papers import meta
from app.services import Services

log = logging.getLogger(__name__)

PAGE_CHARS = 8000
PAPER_CHARS = 80_000
GROUNDING_MIN = 0.5
MAX_LABEL = 64

SEGMENT_SYSTEM = (
    "You split university exam papers into their questions for a revision app.\n"
    "You get the paper's text page by page, as `--- Page n ---` followed by that page's "
    "text (extracted from the PDF, sometimes by OCR, so expect small errors).\n"
    "Return every question and every sub-question, in paper order:\n"
    "- label: the full number as printed, combined with its parents, e.g. `3`, `3(b)`, "
    "`3(b)(ii)`.\n"
    "- parent_label: the label of the question it belongs to (`3(b)` for `3(b)(ii)`), or "
    "null for a top-level question.\n"
    "- page: the page number n where it starts.\n"
    "- text: its own wording copied from the page text (fix only obvious OCR errors). For a "
    "question with sub-questions, only the shared stem; never repeat a child's text in its "
    "parent.\n"
    "- marks: the marks printed for it, or null if none are printed.\n"
    "- has_figure: true if it refers to a figure, diagram, graph, table or circuit.\n"
    "Skip the cover page instructions, headers, footers and page numbers. Also give the "
    "paper's year, term (e.g. Spring, Fall) and exam type (quiz, midterm, final or other) "
    "if the paper states them, else null."
)


class QuestionDraft(BaseModel):
    label: str = Field(description="Full question number as printed, e.g. '3(b)(ii)'.")
    parent_label: str | None = Field(
        default=None, description="Label of the parent question, or null for a top-level one."
    )
    page: int = Field(description="Page number n where the question starts.")
    text: str = Field(description="The question's own wording, copied from the page text.")
    marks: float | None = Field(default=None, description="Marks printed for it, or null.")
    has_figure: bool = Field(default=False, description="Refers to a figure, graph or table.")


class PaperDraft(BaseModel):
    year: int | None = Field(default=None, description="Year of the exam, if stated.")
    term: str | None = Field(default=None, description="Term or semester, if stated.")
    exam_type: str | None = Field(
        default=None, description="One of quiz, midterm, final, other; null if unknown."
    )
    questions: list[QuestionDraft]


@dataclass
class QuestionSpec:
    label: str
    parent_label: str | None
    text: str
    page: int
    marks: float | None = None
    has_figure: bool = False


@dataclass
class SegmentResult:
    questions: int
    segmenter: str
    grounding: float | None
    meta: meta.PaperMeta
    notes: list[str] = field(default_factory=list)


# -- labels --------------------------------------------------------------------------------

_ROMANS = ("i", "ii", "iii", "iv", "v", "vi", "vii", "viii", "ix", "x", "xi", "xii")
_LABEL_OK = re.compile(r"^\d{1,3}(\([a-z0-9]{1,6}\))*$")
_LABEL_PARTS = re.compile(
    r"^(\d{1,3})[\s.)-]*\(?([a-z])?\)?[\s.)-]*\(?("
    + "|".join(sorted(_ROMANS, key=len)[::-1])
    + r")?\)?$"
)
_PREFIX = re.compile(r"^\s*(?:question|problem|q)\s*\.?\s*", re.I)


def normalise_label(raw: str) -> str:
    """``Q3 b ii`` / ``3.b.ii`` / ``Question 3(b)(ii)`` -> ``3(b)(ii)``; else cleaned as is."""
    s = _PREFIX.sub("", raw.strip()).strip().rstrip(".:").lower()
    compact = re.sub(r"\s+", "", s)
    if _LABEL_OK.match(compact):
        return compact
    m = _LABEL_PARTS.match(s)
    if m and (m.group(2) or m.group(3) or s.isdigit()):
        out = m.group(1)
        if m.group(2):
            out += f"({m.group(2)})"
        if m.group(3):
            out += f"({m.group(3)})"
        return out
    return " ".join(raw.split())[:MAX_LABEL] or "?"


def inferred_parent(label: str) -> str | None:
    m = re.match(r"^(.*)\([a-z0-9]+\)$", label)
    return m.group(1) if m and m.group(1) else None


def _dedupe(specs: list[QuestionSpec]) -> list[QuestionSpec]:
    seen: dict[str, int] = {}
    for s in specs:
        n = seen.get(s.label, 0) + 1
        seen[s.label] = n
        if n > 1:
            s.label = f"{s.label}#{n}"[:MAX_LABEL]
    labels = {s.label for s in specs}
    for s in specs:
        if s.parent_label not in labels or s.parent_label == s.label:
            guess = inferred_parent(s.label)
            s.parent_label = guess if guess in labels else None
    return specs


# -- regex segmenter ---------------------------------------------------------------------

_TOP = re.compile(
    r"^\s*(?:(?:question|problem|q)\s*\.?\s*(\d{1,2})\b\s*[.:)\-]?|(\d{1,2})\s*[.)](?!\d))\s*(.*)$",
    re.I,
)
_PART = re.compile(r"^\s*(?:\(([a-z])\)|([a-z])\))\s*(.*)$")
_ROMAN = re.compile(
    r"^\s*(?:\((" + "|".join(_ROMANS) + r")\)|(" + "|".join(_ROMANS) + r")\))\s*(.*)$"
)
_MARKS = re.compile(
    r"\[\s*(\d+(?:\.\d+)?)\s*(?:marks?|pts?|points?)?\s*\]"
    r"|\(\s*(\d+(?:\.\d+)?)\s*(?:marks?|pts?|points?)\s*\)"
    r"|(?<![\w.])(\d+(?:\.\d+)?)\s*(?:marks|pts|points)\b",
    re.I,
)
_TOTAL = re.compile(r"total", re.I)
_FIGURE = re.compile(
    r"\b(?:figure|fig\.|diagram|graph|plot|sketch|table below|shown below|circuit)\b", re.I
)


@dataclass
class _Node:
    label: str
    parent: "_Node | None"
    page: int
    lines: list[str] = field(default_factory=list)
    marks: float | None = None
    children: int = 0


def _next_letter(n: int) -> str:
    return chr(ord("a") + n)


def _marks_in(text: str) -> list[tuple[float, bool]]:
    out = []
    for m in _MARKS.finditer(text):
        value = float(next(g for g in m.groups() if g))
        total = bool(_TOTAL.search(text[max(0, m.start() - 12) : m.start()]))
        out.append((value, total))
    return out


def heuristic_segment(pages: Sequence[tuple[int, str, int]]) -> list[QuestionSpec]:
    """Regex segmenter over ``(page, text, image_count)``: ``1.`` / ``Question 1`` /
    ``(a)`` / ``(ii)`` numbering, ``[5 marks]`` marks and figure words. The offline
    fallback, and a baseline for the segmentation eval."""
    nodes: list[_Node] = []
    top: _Node | None = None
    part: _Node | None = None
    sub: _Node | None = None
    image_pages = {p for p, _t, images in pages if images > 0}

    def deepest() -> _Node | None:
        return sub or part or top

    for page, text, _images in pages:
        for raw in text.splitlines():
            line = raw.strip()
            if not line:
                continue
            rest = line
            consumed = False
            m = _TOP.match(rest)
            if m:
                n = int(m.group(1) or m.group(2))
                expected = 1 + (int(top.label) if top else 0)
                if n == expected or (top is None and n <= 3):
                    top = _Node(str(n), None, page)
                    nodes.append(top)
                    part = sub = None
                    rest, consumed = m.group(3), True
            if top is not None:
                m = _PART.match(rest)
                letter = (m.group(1) or m.group(2)) if m else None
                roman_next = (
                    _ROMANS[part.children] if part and part.children < len(_ROMANS) else None
                )
                is_roman = letter is not None and part is not None and letter == roman_next
                if letter and not is_roman and letter == _next_letter(top.children):
                    top.children += 1
                    part = _Node(f"{top.label}({letter})", top, page)
                    nodes.append(part)
                    sub = None
                    rest, consumed = m.group(3), True
                if part is not None:
                    m = _ROMAN.match(rest)
                    roman = (m.group(1) or m.group(2)) if m else None
                    if roman and part.children < len(_ROMANS) and roman == _ROMANS[part.children]:
                        part.children += 1
                        sub = _Node(f"{part.label}({roman})", part, page)
                        nodes.append(sub)
                        rest, consumed = m.group(3), True
            node = deepest()
            if node is None:
                continue  # cover page / instructions before question 1
            for value, total in _marks_in(rest):
                target = top if total and top is not None else node
                target.marks = value
            if rest.strip() or not consumed:
                node.lines.append(rest.strip())

    return [
        QuestionSpec(
            label=n.label,
            parent_label=n.parent.label if n.parent else None,
            text=" ".join(n.lines).strip(),
            page=n.page,
            marks=n.marks,
            has_figure=bool(_FIGURE.search(" ".join(n.lines))) or n.page in image_pages,
        )
        for n in nodes
    ]


# -- grounding -----------------------------------------------------------------------------


def _bigrams(text: str) -> set[tuple[str, str]]:
    toks = tokenize(text)
    return set(itertools.pairwise(toks))


def grounding_score(specs: Sequence[QuestionSpec], paper_text: str) -> float:
    """Share of the questions' word bigrams found in the paper (0 when there are none)."""
    source = _bigrams(paper_text)
    total = hits = 0
    for s in specs:
        grams = _bigrams(s.text)
        total += len(grams)
        hits += len(grams & source)
    return hits / total if total else 0.0


# -- LLM path ------------------------------------------------------------------------------


def build_prompt(pages: Sequence[tuple[int, str, int]]) -> str:
    parts: list[str] = []
    budget = PAPER_CHARS
    for page, text, _images in pages:
        body = text.strip()[:PAGE_CHARS]
        if budget <= 0:
            break
        body = body[:budget]
        budget -= len(body)
        parts.append(f"--- Page {page} ---\n{body}")
    return "\n\n".join(parts) + "\n\nList every question and sub-question of this paper."


def from_draft(draft: PaperDraft, page_count: int) -> list[QuestionSpec]:
    specs: list[QuestionSpec] = []
    for q in draft.questions:
        text = " ".join(q.text.split())
        if not text and not q.label.strip():
            continue
        marks = q.marks if q.marks is not None and 0 <= q.marks <= 1000 else None
        specs.append(
            QuestionSpec(
                label=normalise_label(q.label),
                parent_label=normalise_label(q.parent_label) if q.parent_label else None,
                text=text,
                page=min(max(1, q.page), max(1, page_count)),
                marks=marks,
                has_figure=bool(q.has_figure),
            )
        )
    return specs


def _load(services: Services, document_id: uuid.UUID) -> tuple[Document, list[tuple]]:
    with services.sessionmaker() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise LookupError(f"document {document_id} not found")
        rows = session.execute(
            select(DocumentPage.page, DocumentPage.text, DocumentPage.image_count)
            .where(DocumentPage.document_id == document_id)
            .order_by(DocumentPage.page)
        ).all()
        session.expunge(document)
    return document, [tuple(r) for r in rows]


def segment_paper(
    services: Services,
    document_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    progress: Callable[[float], None] | None = None,
) -> SegmentResult:
    """(Re)segment one past paper into questions and save them (and its metadata)."""
    document, pages = _load(services, document_id)
    paper_text = "\n".join(t for _p, t, _i in pages)
    notes: list[str] = []
    llm_meta = meta.PaperMeta()
    specs: list[QuestionSpec] = []
    segmenter = "heuristic"
    score: float | None = None

    if paper_text.strip():
        llm = TrackedLLM(
            services.llm,
            services.sessionmaker,
            purpose="segment",
            course_id=document.course_id,
            document_id=document_id,
            job_id=job_id,
        )
        draft, _ = llm.generate_json(
            system=SEGMENT_SYSTEM,
            prompt=build_prompt(pages),
            schema=PaperDraft,
            tier="smart",
            max_tokens=16000,
        )
        assert isinstance(draft, PaperDraft)  # noqa: S101 - narrowing for the type checker
        if progress:
            progress(0.7)
        llm_specs = _dedupe(from_draft(draft, document.page_count))
        score = round(grounding_score(llm_specs, paper_text), 3)
        if llm_specs and score >= GROUNDING_MIN:
            specs, segmenter = llm_specs, "llm"
            llm_meta = meta.PaperMeta(
                year=meta.clean_year(draft.year),
                term=meta.clean_term(draft.term),
                exam_type=meta.clean_exam_type(draft.exam_type),
            )
        else:
            notes.append(
                f"The model's questions were not found in the paper text (grounding {score}); "
                "used the regex segmenter instead."
            )
            log.warning("Segmentation of %s: %s", document_id, notes[-1])
            specs = _dedupe(heuristic_segment(pages))

    first_page = pages[0][1] if pages else ""
    guessed = meta.merge(
        meta.from_filename(document.filename), llm_meta, meta.from_text(first_page)
    )
    _save(services, document, specs, guessed, segmenter)
    if progress:
        progress(1.0)
    return SegmentResult(
        questions=len(specs), segmenter=segmenter, grounding=score, meta=guessed, notes=notes
    )


def ensure_paper(session: Session, document: Document) -> Paper:
    paper = session.scalar(select(Paper).where(Paper.document_id == document.id))
    if paper is None:
        guessed = meta.from_filename(document.filename)
        paper = Paper(
            document_id=document.id,
            course_id=document.course_id,
            year=guessed.year,
            term=guessed.term,
            exam_type=guessed.exam_type,
        )
        session.add(paper)
        session.flush()
    return paper


def _save(
    services: Services,
    document: Document,
    specs: list[QuestionSpec],
    guessed: meta.PaperMeta,
    segmenter: str,
) -> None:
    with services.sessionmaker() as session:
        paper = ensure_paper(session, document)
        if not paper.edited:
            paper.year, paper.term, paper.exam_type = guessed.year, guessed.term, guessed.exam_type
        paper.segmenter = segmenter if specs else None
        paper.segmented_at = utcnow()

        existing = {
            q.label: q
            for q in session.scalars(select(Question).where(Question.document_id == document.id))
        }
        by_label: dict[str, Question] = {}
        for order, spec in enumerate(specs):
            q = existing.pop(spec.label, None)
            if q is None:
                q = Question(id=uuid.uuid4(), document_id=document.id, label=spec.label)
                session.add(q)
            q.course_id = document.course_id
            q.order = order
            q.text = spec.text
            q.marks = spec.marks
            q.page = spec.page
            q.has_figure = spec.has_figure
            by_label[spec.label] = q
        for stale in existing.values():
            session.delete(stale)
        session.flush()
        for spec in specs:
            parent = by_label.get(spec.parent_label) if spec.parent_label else None
            by_label[spec.label].parent_id = parent.id if parent else None
        session.commit()

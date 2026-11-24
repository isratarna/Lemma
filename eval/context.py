"""Shared state for one evaluation run: services, options and course snapshots."""

import sys
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from sqlalchemy import func, select

from app.models import Course, Document, LLMCall, NoteSection, Slide
from app.services import Services

SECTIONS = (
    "overview",
    "coverage",
    "mapping",
    "answers",
    "baseline",
    "citations",
    "ocr",
    "cost",
    "backtest",
)


@dataclass
class Options:
    labels: Path | None = None
    gold: Path | None = None
    ocr_gt: Path | None = None
    backtest_k: int = 3
    min_confidence: float = 0.0
    citation_sample: int = 30
    seed: int = 0
    # Run the plain-chat baseline (an extra LLM bill: the whole course goes in every prompt).
    baseline: bool = True
    # Regenerate the study notes before measuring coverage (an LLM bill; off by default so
    # a run measures the notes the course already has).
    generate_notes: bool = False
    independent_check: bool = False
    # False: the eval's own LLM calls skip the result cache, so cost and latency are real.
    cache: bool = True
    baseline_max_chars: int = 600_000
    baseline_max_tokens: int = 16_000
    only: frozenset[str] | None = None
    skip: frozenset[str] = frozenset()

    def wants(self, section: str) -> bool:
        if self.only is not None and section not in self.only:
            return False
        return section not in self.skip


@dataclass(frozen=True)
class SlideRow:
    id: uuid.UUID
    document_id: uuid.UUID
    deck: str
    number: int
    title: str | None
    text: str
    ocr_used: bool

    @property
    def ref(self) -> str:
        return f"{self.deck}#{self.number}"


@dataclass(frozen=True)
class NotePointRow:
    heading: str
    text: str
    slide_ids: tuple[uuid.UUID, ...]


@dataclass
class EvalContext:
    services: Services
    course_id: uuid.UUID
    options: Options = field(default_factory=Options)
    #: Filled while running, so later sections can reuse earlier results (e.g. baseline notes).
    shared: dict[str, Any] = field(default_factory=dict)
    run_dir: Path | None = None
    #: Progress messages go here (stderr by default; ``lambda _: None`` to silence).
    log: Callable[[str], None] = lambda message: print(message, file=sys.stderr, flush=True)

    def say(self, message: str) -> None:
        self.log(message)

    # -- snapshots of the course ----------------------------------------------------------

    def course_title(self) -> str:
        with self.services.sessionmaker() as session:
            course = session.get(Course, self.course_id)
            if course is None:
                raise LookupError(f"Course {self.course_id} not found in this database.")
            return course.title

    def slides(self) -> list[SlideRow]:
        """Every slide of the course's slide decks, in deck order."""
        if "slides" not in self.shared:
            with self.services.sessionmaker() as session:
                rows = session.execute(
                    select(Slide, Document.filename)
                    .join(Document, Slide.document_id == Document.id)
                    .where(Slide.course_id == self.course_id, Document.kind == "slides")
                    .order_by(Document.created_at, Document.id, Slide.number)
                ).all()
            self.shared["slides"] = [
                SlideRow(s.id, s.document_id, name, s.number, s.title, s.text, s.ocr_used)
                for s, name in rows
            ]
        return self.shared["slides"]

    def note_points(self) -> list[NotePointRow]:
        """Every point of the generated study notes (each cites at least one slide)."""
        with self.services.sessionmaker() as session:
            sections = list(
                session.scalars(
                    select(NoteSection)
                    .where(NoteSection.course_id == self.course_id)
                    .order_by(NoteSection.order)
                )
            )
        return [
            NotePointRow(sec.heading, p["text"], tuple(uuid.UUID(s) for s in p["slide_ids"]))
            for sec in sections
            for p in sec.points
        ]

    def ledger(self) -> dict[str, float]:
        """Running totals of the usage ledger for this course."""
        with self.services.sessionmaker() as session:
            row = session.execute(
                select(
                    func.count(LLMCall.id),
                    func.coalesce(func.sum(LLMCall.cost_usd), 0.0),
                    func.coalesce(func.sum(LLMCall.latency_ms), 0),
                    func.coalesce(func.sum(LLMCall.input_tokens), 0),
                    func.coalesce(func.sum(LLMCall.output_tokens), 0),
                ).where(LLMCall.course_id == self.course_id)
            ).one()
        return {
            "calls": int(row[0]),
            "cost_usd": float(row[1]),
            "latency_s": int(row[2]) / 1000.0,
            "input_tokens": int(row[3]),
            "output_tokens": int(row[4]),
        }


def delta(after: dict[str, float], before: dict[str, float]) -> dict[str, float]:
    return {k: round(after[k] - before[k], 6) for k in after}

"""Pydantic request/response models (the public API contract)."""

import math
import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

DocumentKind = Literal["slides", "past_paper"]
DocumentStatus = Literal["uploaded", "processing", "ready", "failed"]
JobStatus = Literal["queued", "running", "done", "failed"]
Side = Literal["left", "right"]

# Sanity caps for the autosave payload (the whole request body is also capped at ~2 MB).
MAX_NOTE_TEXT_CHARS = 100_000
MAX_STROKES = 5_000
MAX_POINTS_PER_STROKE = 10_000
MAX_STROKE_SIZE = 200.0


class ORMModel(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class CourseCreate(BaseModel):
    title: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class Course(ORMModel):
    id: uuid.UUID
    title: str
    created_at: datetime


class Document(ORMModel):
    id: uuid.UUID
    course_id: uuid.UUID
    kind: DocumentKind
    filename: str
    page_count: int
    status: DocumentStatus
    # 0..1 while processing; 1 when ready.
    progress: float
    # Last ingestion error (set while a retry is pending, and when failed).
    error: str | None
    slide_count: int
    created_at: datetime


class Stroke(BaseModel):
    """One ink stroke. Points are ``[x, y, pressure]`` with x/y normalised 0..1 to the pad.

    ``[x, y]`` (no pressure) is also accepted and stored with pressure 0.5. Coordinates and
    pressure are clamped into 0..1 so a pointer that slips just past the pad edge doesn't
    make the autosave fail.
    """

    model_config = ConfigDict(extra="forbid")

    points: Annotated[list[list[float]], Field(max_length=MAX_POINTS_PER_STROKE)]
    color: Annotated[
        str,
        StringConstraints(
            strip_whitespace=True, min_length=1, max_length=64, pattern=r"^[#\w(),.%\s/+-]+$"
        ),
    ]
    size: Annotated[float, Field(gt=0, le=MAX_STROKE_SIZE, allow_inf_nan=False)]

    @field_validator("points")
    @classmethod
    def _normalise_points(cls, points: list[list[float]]) -> list[list[float]]:
        out: list[list[float]] = []
        for i, p in enumerate(points):
            if len(p) not in (2, 3):
                raise ValueError(f"point {i} must be [x, y, pressure]")
            if not all(math.isfinite(v) for v in p):
                raise ValueError(f"point {i} contains a non-finite number")
            x, y = p[0], p[1]
            pressure = p[2] if len(p) == 3 else 0.5
            out.append([_clamp01(x), _clamp01(y), _clamp01(pressure)])
        return out


def _clamp01(v: float) -> float:
    return min(1.0, max(0.0, v))


class MarginNoteUpsert(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: Annotated[str, Field(max_length=MAX_NOTE_TEXT_CHARS)] = ""
    strokes: Annotated[list[Stroke], Field(max_length=MAX_STROKES)] = []


class MarginNote(ORMModel):
    document_id: uuid.UUID
    page: int
    side: Side
    text: str
    strokes: list[Stroke]
    updated_at: datetime


class Health(BaseModel):
    status: Literal["ok"]


# -- ingestion, jobs, topics, search, usage ----------------------------------------------


class Job(ORMModel):
    id: uuid.UUID
    kind: str
    status: JobStatus
    progress: float
    error: str | None
    attempts: int
    max_attempts: int
    course_id: uuid.UUID | None
    document_id: uuid.UUID | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None


class Slide(ORMModel):
    id: uuid.UUID
    document_id: uuid.UUID
    page: int
    index_on_page: int
    # [x0, y0, x1, y1] normalised 0..1 to the page, origin top-left.
    bbox: list[float]
    # Sequential across the deck, 1-based.
    number: int
    title: str | None
    text: str
    ocr_used: bool


class Topic(BaseModel):
    id: uuid.UUID
    course_id: uuid.UUID
    name: str
    description: str
    order: int
    slide_ids: list[uuid.UUID]
    # Subset of slide_ids the topic model left out of every topic; attached here by position.
    backfilled_slide_ids: list[uuid.UUID] = []


class SearchHit(BaseModel):
    slide: Slide
    score: float
    snippet: str


class UsageTotals(BaseModel):
    calls: int = 0
    cache_hits: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_creation_input_tokens: int = 0
    cache_read_input_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0


class PurposeUsage(UsageTotals):
    purpose: str


class ModelUsage(UsageTotals):
    model: str


class JobTime(BaseModel):
    jobs: int
    seconds: float


class CourseUsage(BaseModel):
    course_id: uuid.UUID
    total: UsageTotals
    by_purpose: list[PurposeUsage]
    by_model: list[ModelUsage]
    # Wall-clock time of finished jobs for this course (ingestion + topics), by kind.
    processing: dict[str, JobTime]


# -- study notes and coverage (see app.notes) ------------------------------------------


class NotePoint(BaseModel):
    text: str
    # Never empty: a point without a citation is not stored.
    slide_ids: list[uuid.UUID]


class NoteSkip(BaseModel):
    slide_id: uuid.UUID
    reason: str


class NoteSectionOut(BaseModel):
    id: uuid.UUID
    # None for the section of slides that are in no topic.
    topic_id: uuid.UUID | None
    heading: str
    order: int
    points: list[NotePoint]
    skipped: list[NoteSkip]


class CoverageSlide(BaseModel):
    slide_id: uuid.UUID
    document_id: uuid.UUID
    number: int
    title: str | None
    reason: str | None = None


class Coverage(BaseModel):
    """Which slides the study notes cite, computed in code from the current slides.

    Every slide is in exactly one of: cited (counted in ``cited_slides``), ``skipped`` (the
    model gave a reason it has nothing to revise), ``no_text`` (nothing could be extracted)
    or ``missing`` (a silent gap). ``complete`` means notes exist and ``missing`` is empty.
    """

    course_id: uuid.UUID
    generated: bool
    complete: bool
    total_slides: int
    slides_with_text: int
    cited_slides: int
    # cited_slides / slides_with_text, 0..100.
    percent_cited: float
    skipped: list[CoverageSlide]
    no_text: list[CoverageSlide]
    missing: list[CoverageSlide]
    # Citations the model made to slides that were not in its prompt (dropped, not trusted).
    invalid_citations_dropped: int


class StudyNotes(BaseModel):
    course_id: uuid.UUID
    generated_at: datetime | None
    sections: list[NoteSectionOut]
    coverage: Coverage

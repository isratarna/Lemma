"""ORM models.

Portable between SQLite (local dev) and Postgres (production):
- UUID primary keys via ``sqlalchemy.Uuid`` (native UUID on Postgres, CHAR(32) on SQLite).
- Timestamps are timezone-aware and always UTC (see ``UTCDateTime``).
- Ink strokes use generic JSON, upgraded to JSONB on Postgres.
"""

import uuid
from datetime import UTC, date, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    false,
    true,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import Dialect
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship
from sqlalchemy.types import TypeDecorator

NAMING_CONVENTION = {
    "ix": "ix_%(column_0_label)s",
    "uq": "uq_%(table_name)s_%(column_0_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


def utcnow() -> datetime:
    return datetime.now(UTC)


class UTCDateTime(TypeDecorator[datetime]):
    """``DateTime(timezone=True)`` that always round-trips as an aware UTC datetime.

    SQLite has no timezone support and returns naive values; we stamp them as UTC.
    """

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime; use timezone-aware UTC datetimes")
        return value.astimezone(UTC)

    def process_result_value(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            return value.replace(tzinfo=UTC)
        return value.astimezone(UTC)


JSONType = JSON().with_variant(JSONB(), "postgresql")


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(320), unique=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    courses: Mapped[list["Course"]] = relationship(back_populates="user")


class Course(Base):
    __tablename__ = "courses"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str] = mapped_column(String(200))
    # Free text shown with the course, e.g. the licence and attribution of a demo course.
    description: Mapped[str | None] = mapped_column(Text, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    user: Mapped[User] = relationship(back_populates="courses")
    documents: Mapped[list["Document"]] = relationship(back_populates="course")


class Document(Base):
    __tablename__ = "documents"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    # "slides" | "past_paper" (validated at the API layer so new kinds need no migration).
    kind: Mapped[str] = mapped_column(String(32))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    size_bytes: Mapped[int] = mapped_column(Integer)
    storage_key: Mapped[str] = mapped_column(String(512))
    page_count: Mapped[int] = mapped_column(Integer)
    # Ingestion lifecycle: "uploaded" -> "processing" -> "ready" | "failed".
    status: Mapped[str] = mapped_column(String(32), default="uploaded")
    # 0..1 while processing; 1 when ready.
    progress: Mapped[float] = mapped_column(Float, default=0.0, server_default="0")
    # Last ingestion error (kept while a retry is pending; cleared on success).
    error: Mapped[str | None] = mapped_column(Text, default=None)
    slide_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

    course: Mapped[Course] = relationship(back_populates="documents")
    notes: Mapped[list["MarginNote"]] = relationship(back_populates="document")


class MarginNote(Base):
    __tablename__ = "margin_notes"
    __table_args__ = (
        UniqueConstraint("document_id", "page", "side", name="uq_margin_notes_document_page_side"),
        CheckConstraint("page >= 1", name="page_positive"),
        CheckConstraint("side IN ('left', 'right')", name="side_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # No separate index: the (document_id, page, side) unique constraint covers lookups.
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(8))
    text: Mapped[str] = mapped_column(Text, default="")
    strokes: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    document: Mapped[Document] = relationship(back_populates="notes")


# --------------------------------------------------------------------------------------
# Ingestion: pages, slides, search chunks
# --------------------------------------------------------------------------------------


class DocumentPage(Base):
    """One PDF page with its extracted text and layout blocks.

    Kept for every document kind; past-paper question segmentation (a later phase) works
    from ``blocks``.
    """

    __tablename__ = "document_pages"
    __table_args__ = (
        UniqueConstraint("document_id", "page", name="uq_document_pages_document_page"),
        CheckConstraint("page >= 1", name="page_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(Integer)
    # Page size in PDF points.
    width: Mapped[float] = mapped_column(Float)
    height: Mapped[float] = mapped_column(Float)
    text: Mapped[str] = mapped_column(Text, default="")
    # [{"bbox": [x0, y0, x1, y1] normalised 0..1, "text": str, "size": max font size}]
    blocks: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    image_count: Mapped[int] = mapped_column(Integer, default=0)
    # Number of slide regions detected on this page.
    region_count: Mapped[int] = mapped_column(Integer, default=1)
    # How the regions were found: "page" | "frames" | "whitespace".
    layout: Mapped[str] = mapped_column(String(16), default="page")
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Slide(Base):
    """One slide: a whole page, or one region of a page for decks with several per page."""

    __tablename__ = "slides"
    __table_args__ = (
        UniqueConstraint("document_id", "number", name="uq_slides_document_number"),
        CheckConstraint("page >= 1", name="page_positive"),
        CheckConstraint("number >= 1", name="number_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    # Denormalised for course-wide queries (search, topics).
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    page: Mapped[int] = mapped_column(Integer)
    index_on_page: Mapped[int] = mapped_column(Integer, default=0)
    # Sequential across the deck, 1-based.
    number: Mapped[int] = mapped_column(Integer)
    # [x0, y0, x1, y1] normalised 0..1 to the page, origin top-left.
    bbox: Mapped[list[float]] = mapped_column(JSONType)
    title: Mapped[str | None] = mapped_column(String(500), default=None)
    text: Mapped[str] = mapped_column(Text, default="")
    ocr_used: Mapped[bool] = mapped_column(Boolean, default=False)
    # sha256 of the region's extracted content (text, or rendered pixels when OCR'd).
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Chunk(Base):
    """A searchable piece of a slide's text, with its embedding.

    ``embedding`` (JSON list of floats) is the portable copy, used for brute-force cosine on
    SQLite. On Postgres with pgvector, migration 0002 also adds an ``embedding_vec vector``
    column (deliberately not mapped here; see ``app.ai.vectors``).
    """

    __tablename__ = "chunks"
    __table_args__ = (UniqueConstraint("slide_id", "ordinal", name="uq_chunks_slide_ordinal"),)

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slide_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("slides.id", ondelete="CASCADE"))
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text)
    embedding: Mapped[list[float] | None] = mapped_column(JSONType, default=None)
    # Which embedder produced ``embedding`` (vectors from different models never mix).
    embedding_model: Mapped[str | None] = mapped_column(String(100), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------------------
# Topics
# --------------------------------------------------------------------------------------


class Topic(Base):
    __tablename__ = "topics"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    name: Mapped[str] = mapped_column(String(200))
    description: Mapped[str] = mapped_column(Text, default="")
    order: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)

    slide_links: Mapped[list["TopicSlide"]] = relationship(
        cascade="all, delete-orphan", passive_deletes=True
    )


class TopicSlide(Base):
    __tablename__ = "topic_slides"

    topic_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"), primary_key=True
    )
    slide_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slides.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    # "model": the LLM put the slide in this topic. "backfill": the model left the slide out
    # of every topic and it was attached to the previous slide's topic (see app.ingest.topics).
    source: Mapped[str] = mapped_column(String(16), default="model", server_default="model")


# --------------------------------------------------------------------------------------
# Study notes (see app.notes)
# --------------------------------------------------------------------------------------


class NoteSection(Base):
    """One section of a course's generated study notes, usually one per topic.

    ``points`` is ``[{"text": str, "slide_ids": [uuid str, ...]}]``: every point cites at
    least one slide. ``skipped`` is ``[{"slide_id": uuid str, "reason": str}]``: slides the
    model said have nothing to revise (shown to the student, never counted as covered).
    Citations are JSON, not foreign keys, so coverage is always recomputed against the
    course's current slides (see ``app.notes.coverage``); ids of deleted slides just stop
    counting.
    """

    __tablename__ = "note_sections"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("topics.id", ondelete="SET NULL"), default=None
    )
    heading: Mapped[str] = mapped_column(String(200))
    order: Mapped[int] = mapped_column(Integer, default=0)
    points: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    skipped: Mapped[list[dict[str, Any]]] = mapped_column(JSONType, default=list)
    # Citations the model made to slide numbers that were not in its prompt (dropped).
    invalid_refs: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------------------
# Jobs (DB-backed queue; see app.jobs)
# --------------------------------------------------------------------------------------


class Job(Base):
    __tablename__ = "jobs"
    __table_args__ = (
        CheckConstraint("status IN ('queued', 'running', 'done', 'failed')", name="status_valid"),
        Index("ix_jobs_status_run_after", "status", "run_after"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    # e.g. "ingest_document", "rebuild_topics".
    kind: Mapped[str] = mapped_column(String(64))
    payload: Mapped[dict[str, Any]] = mapped_column(JSONType, default=dict)
    status: Mapped[str] = mapped_column(String(16), default="queued")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    max_attempts: Mapped[int] = mapped_column(Integer, default=3)
    progress: Mapped[float] = mapped_column(Float, default=0.0)
    error: Mapped[str | None] = mapped_column(Text, default=None)
    # Owner scoping (GET /jobs/{id} is 404 for other users), plus what the job is about.
    user_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True, default=None
    )
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True, default=None
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True, default=None
    )
    # Not claimable before this time (retry backoff).
    run_after: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    # Lease: a running job whose lease expired (worker crashed) can be claimed again.
    locked_by: Mapped[str | None] = mapped_column(String(100), default=None)
    locked_until: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    started_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    finished_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------------------
# AI usage ledger and result cache (see app.ai.tracking)
# --------------------------------------------------------------------------------------


class LLMCall(Base):
    """One model call (LLM or embeddings), for the "$ and seconds per course" evaluation."""

    __tablename__ = "llm_calls"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    course_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True, default=None
    )
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    # What the call was for, e.g. "ocr", "topics", "embed", "embed_query".
    purpose: Mapped[str] = mapped_column(String(64))
    provider: Mapped[str] = mapped_column(String(32))
    model: Mapped[str] = mapped_column(String(100))
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_creation_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cost_usd: Mapped[float] = mapped_column(Float, default=0.0)
    latency_ms: Mapped[int] = mapped_column(Integer, default=0)
    # True when the result came from LLMCacheEntry (no API call, cost 0).
    cache_hit: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class LLMCacheEntry(Base):
    """Result cache keyed by a content hash of (purpose, model, system, prompt, schema)."""

    __tablename__ = "llm_cache"

    key: Mapped[str] = mapped_column(String(64), primary_key=True)
    purpose: Mapped[str] = mapped_column(String(64))
    model: Mapped[str] = mapped_column(String(100))
    # {"text": ...} for generate(), {"json": {...}} for generate_json().
    result: Mapped[dict[str, Any]] = mapped_column(JSONType)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------------------
# Past papers: metadata, questions, topic mapping, reference answers (see app.papers)
# --------------------------------------------------------------------------------------


class Paper(Base):
    """Metadata of one past-paper document (one row per ``Document`` of kind past_paper).

    ``year``/``term``/``exam_type`` are guessed from the filename and the paper's text when
    it is segmented; ``edited`` is set once the student changes them, after which a
    re-segmentation never overwrites them.
    """

    __tablename__ = "papers"
    __table_args__ = (
        CheckConstraint(
            "exam_type IS NULL OR exam_type IN ('quiz', 'midterm', 'final', 'other')",
            name="exam_type_valid",
        ),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), unique=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(200), default=None)
    year: Mapped[int | None] = mapped_column(Integer, default=None)
    # As printed ("Spring", "Fall", "Term 2"...); ordered within a year by app.papers.meta.
    term: Mapped[str | None] = mapped_column(String(32), default=None)
    exam_type: Mapped[str | None] = mapped_column(String(16), default=None)
    edited: Mapped[bool] = mapped_column(Boolean, default=False)
    # How the questions were found: "llm" | "heuristic" (None before segmentation).
    segmenter: Mapped[str | None] = mapped_column(String(16), default=None)
    segmented_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class Question(Base):
    """One question or sub-question of a past paper, e.g. ``3(b)(ii)``.

    Upserted by ``(document_id, label)`` on re-segmentation, so ids (and the topic labels,
    answers and attempts that point at them) survive when the numbering is unchanged.
    """

    __tablename__ = "questions"
    __table_args__ = (
        UniqueConstraint("document_id", "label", name="uq_questions_document_label"),
        CheckConstraint("page >= 1", name="page_positive"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), default=None
    )
    label: Mapped[str] = mapped_column(String(64))
    order: Mapped[int] = mapped_column(Integer, default=0)
    text: Mapped[str] = mapped_column(Text, default="")
    marks: Mapped[float | None] = mapped_column(Float, default=None)
    page: Mapped[int] = mapped_column(Integer, default=1)
    has_figure: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class QuestionTopic(Base):
    """A question's topic, from the mapper (``auto``) or the student (``manual``).

    Both kinds are kept side by side: the effective mapping is the manual rows when a
    question has any, else the auto rows. Keeping the auto rows lets ``app.papers.eval``
    score the mapper against the hand labels.
    """

    __tablename__ = "question_topics"
    __table_args__ = (CheckConstraint("source IN ('auto', 'manual')", name="source_valid"),)

    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), primary_key=True
    )
    topic_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    source: Mapped[str] = mapped_column(String(8), primary_key=True)
    confidence: Mapped[float] = mapped_column(Float, default=1.0)
    # Slides supporting the mapping: [uuid str, ...].
    slide_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class ReferenceAnswer(Base):
    """The worked reference answer of a question, plus what the verifier made of it.

    ``verdict`` is the verifier's (``agrees`` | ``disagrees`` | ``unverifiable``), or None
    when it did not run (``VERIFIER_ENABLED=false``, or no short final answer to check).
    ``corrected_answer`` is set when the verifier disagreed: the re-computed value, which is
    what quizzes grade against.
    """

    __tablename__ = "reference_answers"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    question_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("questions.id", ondelete="CASCADE"), unique=True
    )
    answer: Mapped[str] = mapped_column(Text, default="")
    final_answer: Mapped[str | None] = mapped_column(Text, default=None)
    slide_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    verifier_enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    verdict: Mapped[str | None] = mapped_column(String(16), default=None)
    verifier_reason: Mapped[str | None] = mapped_column(Text, default=None)
    computed: Mapped[str | None] = mapped_column(Text, default=None)
    corrected_answer: Mapped[str | None] = mapped_column(Text, default=None)
    # Trimmed ``Verification.model_dump()``: program, attempts, usage, prompt version.
    verification: Mapped[dict[str, Any] | None] = mapped_column(JSONType, default=None)
    model: Mapped[str] = mapped_column(String(100), default="")
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------------------
# Slide errata (see app.papers.errata)
# --------------------------------------------------------------------------------------


class SlideCheck(Base):
    """That a slide was run through the slide checker, and with what content."""

    __tablename__ = "slide_checks"

    slide_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slides.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    content_hash: Mapped[str] = mapped_column(String(64), default="")
    claims: Mapped[int] = mapped_column(Integer, default=0)
    issues: Mapped[int] = mapped_column(Integer, default=0)
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class SlideIssueRow(Base):
    """A worked numerical claim on a slide whose stated value the verifier disputes."""

    __tablename__ = "slide_issues"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    slide_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("slides.id", ondelete="CASCADE"), index=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), index=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    claim: Mapped[str] = mapped_column(Text)
    stated: Mapped[str] = mapped_column(Text)
    computed: Mapped[str] = mapped_column(Text)
    explanation: Mapped[str] = mapped_column(Text)
    confidence: Mapped[float] = mapped_column(Float)
    inputs: Mapped[list[str]] = mapped_column(JSONType, default=list)
    # The student marked it as a false alarm; left out of the errata list.
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


# --------------------------------------------------------------------------------------
# Quizzes and the attempt log (see app.quiz)
# --------------------------------------------------------------------------------------


class Quiz(Base):
    __tablename__ = "quizzes"
    __table_args__ = (
        CheckConstraint("mode IN ('past_paper', 'generated', 'mixed')", name="mode_valid"),
        CheckConstraint("status IN ('building', 'ready', 'failed')", name="status_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    mode: Mapped[str] = mapped_column(String(16))
    size: Mapped[int] = mapped_column(Integer)
    # Requested topics ([] = the whole course): [uuid str, ...].
    topic_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    status: Mapped[str] = mapped_column(String(16), default="building")
    error: Mapped[str | None] = mapped_column(Text, default=None)
    # Remarks from the build, e.g. "Only 3 past-paper question(s) match the chosen topics."
    notes: Mapped[list[str]] = mapped_column(JSONType, default=list)
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("jobs.id", ondelete="SET NULL"), default=None
    )
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class QuizItem(Base):
    """One question of a quiz: a real past-paper question or a generated one.

    The reference answer is copied in when the quiz is built, so grading never depends on
    a later re-generation of the paper's answers.
    """

    __tablename__ = "quiz_items"
    __table_args__ = (
        UniqueConstraint("quiz_id", "position", name="uq_quiz_items_quiz_position"),
        CheckConstraint("source IN ('past_paper', 'generated')", name="source_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    quiz_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("quizzes.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(Integer)
    source: Mapped[str] = mapped_column(String(16))
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), default=None
    )
    prompt: Mapped[str] = mapped_column(Text)
    marks: Mapped[float | None] = mapped_column(Float, default=None)
    topic_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    # "numeric": graded by compare_answers against final_answer; "text": rubric grading.
    answer_kind: Mapped[str] = mapped_column(String(16), default="text")
    reference_answer: Mapped[str] = mapped_column(Text, default="")
    final_answer: Mapped[str | None] = mapped_column(Text, default=None)
    slide_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    verdict: Mapped[str | None] = mapped_column(String(16), default=None)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class Attempt(Base):
    """One graded answer: the source of truth for mastery (``topic_knowledge`` is derived)."""

    __tablename__ = "attempts"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), index=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    quiz_item_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("quiz_items.id", ondelete="SET NULL"), index=True, default=None
    )
    question_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("questions.id", ondelete="SET NULL"), default=None
    )
    topic_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    answer: Mapped[str] = mapped_column(Text, default="")
    # 0..1 (partial credit).
    credit: Mapped[float] = mapped_column(Float)
    # "numeric" | "rubric" | "empty".
    method: Mapped[str] = mapped_column(String(16))
    feedback: Mapped[str] = mapped_column(Text, default="")
    answered_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class TopicKnowledgeRow(Base):
    """BKT state per user and topic (``app.learning.TopicKnowledge``), updated per attempt."""

    __tablename__ = "topic_knowledge"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    topic_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("topics.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    p_known: Mapped[float] = mapped_column(Float)
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    credit_total: Mapped[float] = mapped_column(Float, default=0.0)
    last_practised_at: Mapped[datetime | None] = mapped_column(UTCDateTime, default=None)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------------------
# Spaced repetition (see app.study.cards)
# --------------------------------------------------------------------------------------


class Card(Base):
    """A spaced-repetition card. ``state`` is ``CardState.to_dict()``; ``due`` mirrors it."""

    __tablename__ = "cards"
    __table_args__ = (
        UniqueConstraint("user_id", "card_key", name="uq_cards_user_card_key"),
        Index("ix_cards_user_id_due", "user_id", "due"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), index=True
    )
    # Content key, unique per user: MistakeCard.card_id for mistake-bank cards.
    card_key: Mapped[str] = mapped_column(String(64))
    topic_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("topics.id", ondelete="SET NULL"), default=None
    )
    front: Mapped[str] = mapped_column(Text)
    back: Mapped[str] = mapped_column(Text)
    # MistakeSource value: "quiz" | "note_checker" | "practice".
    source: Mapped[str] = mapped_column(String(32))
    document_id: Mapped[uuid.UUID | None] = mapped_column(
        ForeignKey("documents.id", ondelete="SET NULL"), default=None
    )
    page: Mapped[int | None] = mapped_column(Integer, default=None)
    origin_id: Mapped[str | None] = mapped_column(String(64), default=None)
    tags: Mapped[list[str]] = mapped_column(JSONType, default=list)
    state: Mapped[dict[str, Any]] = mapped_column(JSONType)
    due: Mapped[datetime] = mapped_column(UTCDateTime)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


class CardReview(Base):
    """Review log (``ReviewOutcome.log_dict()``), kept for fitting personal FSRS weights."""

    __tablename__ = "card_reviews"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    card_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("cards.id", ondelete="CASCADE"), index=True
    )
    grade: Mapped[int] = mapped_column(Integer)
    reviewed_at: Mapped[datetime] = mapped_column(UTCDateTime)
    retrievability_before: Mapped[float] = mapped_column(Float)
    interval_seconds: Mapped[int] = mapped_column(Integer)
    due: Mapped[datetime] = mapped_column(UTCDateTime)


# --------------------------------------------------------------------------------------
# Exam settings (see app.study.plan)
# --------------------------------------------------------------------------------------


class ExamSetting(Base):
    """Per-user, per-course exam date and study budget."""

    __tablename__ = "exam_settings"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    course_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("courses.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    exam_date: Mapped[date | None] = mapped_column(Date, default=None)
    hours_per_day: Mapped[float] = mapped_column(Float, default=2.0)
    # IANA name, e.g. "Asia/Dhaka".
    timezone: Mapped[str] = mapped_column(String(64), default="UTC")
    # {"YYYY-MM-DD": hours}
    day_overrides: Mapped[dict[str, float]] = mapped_column(JSONType, default=dict)
    updated_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow, onupdate=utcnow)


# --------------------------------------------------------------------------------------
# AI note checker (see app.notecheck). Never writes to ``margin_notes``.
# --------------------------------------------------------------------------------------


class NoteFeedback(Base):
    """One finding of the note checker about one margin pad.

    ``note_hash`` is the hash of the pad's text and strokes when the check ran; feedback whose
    hash no longer matches the current note is reported as stale. Re-checking a pad replaces
    its non-dismissed rows. ``slide_ids`` are uuid strings (citations, not foreign keys).
    """

    __tablename__ = "note_feedback"
    __table_args__ = (
        Index("ix_note_feedback_user_id_document_id", "user_id", "document_id"),
        CheckConstraint("page >= 1", name="page_positive"),
        CheckConstraint("side IN ('left', 'right')", name="side_valid"),
        CheckConstraint("status IN ('ok', 'issue', 'uncertain')", name="status_valid"),
        CheckConstraint("severity IN ('error', 'warning', 'info')", name="severity_valid"),
    )

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"))
    document_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("documents.id", ondelete="CASCADE"))
    page: Mapped[int] = mapped_column(Integer)
    side: Mapped[str] = mapped_column(String(8))
    # "ok" | "issue" | "uncertain"
    status: Mapped[str] = mapped_column(String(16))
    # "error" | "warning" | "info"
    severity: Mapped[str] = mapped_column(String(16))
    # Exact excerpt of the student's typed note, or "[ink]".
    quote: Mapped[str] = mapped_column(Text, default="")
    message: Mapped[str] = mapped_column(Text, default="")
    suggestion: Mapped[str] = mapped_column(Text, default="")
    slide_ids: Mapped[list[str]] = mapped_column(JSONType, default=list)
    confidence: Mapped[float] = mapped_column(Float, default=0.0)
    note_hash: Mapped[str] = mapped_column(String(64))
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)


class NoteCheck(Base):
    """That a pad was checked, and against which version of the note.

    Needed because a pad with nothing to flag has no ``note_feedback`` rows.
    """

    __tablename__ = "note_checks"

    user_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("users.id", ondelete="CASCADE"), primary_key=True
    )
    document_id: Mapped[uuid.UUID] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    page: Mapped[int] = mapped_column(Integer, primary_key=True)
    side: Mapped[str] = mapped_column(String(8), primary_key=True)
    note_hash: Mapped[str] = mapped_column(String(64))
    # False when the pad had ink that could not be read (no vision model).
    ink_checked: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    checked_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)

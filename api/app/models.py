"""ORM models.

Portable between SQLite (local dev) and Postgres (production):
- UUID primary keys via ``sqlalchemy.Uuid`` (native UUID on Postgres, CHAR(32) on SQLite).
- Timestamps are timezone-aware and always UTC (see ``UTCDateTime``).
- Ink strokes use generic JSON, upgraded to JSONB on Postgres.
"""

import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    CheckConstraint,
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

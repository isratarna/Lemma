"""Vector storage behind one small interface.

- ``JsonVectorIndex``: vectors live in ``chunks.embedding`` (JSON); search is brute-force
  cosine in Python over the course's chunks. Works everywhere; fine for course-sized data
  (thousands of chunks).
- ``PgVectorIndex``: on Postgres when migration 0002 created ``chunks.embedding_vec``
  (pgvector). Writes mirror the JSON copy into it; search runs ``<=>`` in SQL.
"""

import math
import uuid
from collections.abc import Iterable, Sequence
from typing import Protocol

from sqlalchemy import Engine, inspect, select, text
from sqlalchemy.orm import Session

from app.models import Chunk


def cosine(a: Sequence[float], b: Sequence[float]) -> float:
    if len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b, strict=True))
    na = math.sqrt(sum(x * x for x in a))
    nb = math.sqrt(sum(y * y for y in b))
    return dot / (na * nb) if na and nb else 0.0


class VectorIndex(Protocol):
    def write(self, session: Session, chunks: Iterable[Chunk]) -> None:
        """Called after ``chunk.embedding`` is set and flushed."""
        ...

    def search(
        self,
        session: Session,
        *,
        course_id: uuid.UUID,
        model: str,
        query: Sequence[float],
        k: int,
        chunk_ids: set[uuid.UUID] | None = None,
    ) -> list[tuple[uuid.UUID, float]]:
        """Top-``k`` (chunk_id, cosine similarity) among the course's chunks embedded with
        ``model`` (optionally restricted to ``chunk_ids``)."""
        ...


class JsonVectorIndex:
    def write(self, session: Session, chunks: Iterable[Chunk]) -> None:
        return None  # the JSON column is the index

    def search(
        self,
        session: Session,
        *,
        course_id: uuid.UUID,
        model: str,
        query: Sequence[float],
        k: int,
        chunk_ids: set[uuid.UUID] | None = None,
    ) -> list[tuple[uuid.UUID, float]]:
        rows = session.execute(
            select(Chunk.id, Chunk.embedding).where(
                Chunk.course_id == course_id,
                Chunk.embedding_model == model,
                Chunk.embedding.is_not(None),
            )
        )
        scored = [
            (cid, cosine(query, vec))
            for cid, vec in rows
            if vec and (chunk_ids is None or cid in chunk_ids)
        ]
        scored.sort(key=lambda t: t[1], reverse=True)
        return scored[:k]


def _literal(vec: Sequence[float]) -> str:
    return "[" + ",".join(f"{v:.7g}" for v in vec) + "]"


class PgVectorIndex:  # pragma: no cover - needs Postgres + pgvector
    def write(self, session: Session, chunks: Iterable[Chunk]) -> None:
        for chunk in chunks:
            if chunk.embedding:
                session.execute(
                    text("UPDATE chunks SET embedding_vec = CAST(:v AS vector) WHERE id = :id"),
                    {"v": _literal(chunk.embedding), "id": chunk.id},
                )

    def search(
        self,
        session: Session,
        *,
        course_id: uuid.UUID,
        model: str,
        query: Sequence[float],
        k: int,
        chunk_ids: set[uuid.UUID] | None = None,
    ) -> list[tuple[uuid.UUID, float]]:
        rows = session.execute(
            text(
                "SELECT id, 1 - (embedding_vec <=> CAST(:q AS vector)) AS score FROM chunks "
                "WHERE course_id = :c AND embedding_model = :m AND embedding_vec IS NOT NULL "
                "ORDER BY embedding_vec <=> CAST(:q AS vector) LIMIT :k"
            ),
            {"q": _literal(query), "c": course_id, "m": model, "k": k * 4 if chunk_ids else k},
        )
        out = [(r[0], float(r[1])) for r in rows if chunk_ids is None or r[0] in chunk_ids]
        return out[:k]


def make_vector_index(engine: Engine) -> VectorIndex:
    if engine.dialect.name == "postgresql":  # pragma: no cover - needs Postgres
        columns = {c["name"] for c in inspect(engine).get_columns("chunks")}
        if "embedding_vec" in columns:
            return PgVectorIndex()
    return JsonVectorIndex()

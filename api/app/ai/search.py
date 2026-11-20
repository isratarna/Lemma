"""Hybrid course search: BM25 over chunk text + vector cosine, fused per slide.

score = ALPHA * bm25 / max_bm25 + (1 - ALPHA) * rescaled cosine, per chunk; a slide's score
is its best chunk's. Cosine is rescaled from [floor, 1] to [0, 1]: unrelated texts still
have some similarity (hash collisions for the local embedder, a baseline for dense models),
and that shouldn't surface results. Embedders may set ``similarity_floor``.

BM25 statistics are computed over the course's chunks at query time, which is cheap at
course scale and needs no index maintenance.
"""

import math
import uuid
from collections import Counter
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.ai.base import Embedder
from app.ai.text import content_tokens, snippet
from app.ai.vectors import VectorIndex
from app.models import Chunk, Document, Slide

ALPHA = 0.5
BM25_K1 = 1.5
BM25_B = 0.75
MIN_SCORE = 0.02
DEFAULT_SIMILARITY_FLOOR = 0.2


@dataclass
class SearchHit:
    slide: Slide
    score: float
    snippet: str


def bm25_scores(query: list[str], docs: list[list[str]]) -> list[float]:
    n = len(docs)
    if n == 0 or not query:
        return [0.0] * n
    avgdl = sum(len(d) for d in docs) / n or 1.0
    df: Counter[str] = Counter()
    for d in docs:
        df.update(set(d))
    q_terms = Counter(query)
    scores: list[float] = []
    for d in docs:
        tf = Counter(d)
        dl = len(d)
        s = 0.0
        for term, qf in q_terms.items():
            f = tf.get(term, 0)
            if not f:
                continue
            idf = math.log(1 + (n - df[term] + 0.5) / (df[term] + 0.5))
            s += qf * idf * f * (BM25_K1 + 1) / (f + BM25_K1 * (1 - BM25_B + BM25_B * dl / avgdl))
        scores.append(s)
    return scores


def search_course(
    session: Session,
    *,
    course_id: uuid.UUID,
    query: str,
    k: int,
    embedder: Embedder,
    index: VectorIndex,
    kinds: tuple[str, ...] = ("slides",),
) -> tuple[list[SearchHit], object | None]:
    """Returns (hits, query-embedding usage or None)."""
    rows = session.execute(
        select(Chunk.id, Chunk.slide_id, Chunk.text)
        .join(Document, Chunk.document_id == Document.id)
        .where(Chunk.course_id == course_id, Document.kind.in_(kinds))
    ).all()
    if not rows or not query.strip():
        return [], None

    q_tokens = content_tokens(query)
    bm25 = bm25_scores(q_tokens, [content_tokens(r.text) for r in rows])
    max_bm25 = max(bm25) or 1.0

    embedded = embedder.embed([query], input_type="query")
    allowed = {r.id for r in rows}
    cos = dict(
        index.search(
            session,
            course_id=course_id,
            model=embedder.name,
            query=embedded.vectors[0],
            k=max(50, k * 5),
            chunk_ids=allowed,
        )
    )

    floor = float(getattr(embedder, "similarity_floor", DEFAULT_SIMILARITY_FLOOR))
    best: dict[uuid.UUID, tuple[float, str]] = {}
    for r, b in zip(rows, bm25, strict=True):
        sim = max(0.0, (cos.get(r.id, 0.0) - floor) / (1 - floor))
        score = ALPHA * (b / max_bm25) + (1 - ALPHA) * sim
        if score < MIN_SCORE:
            continue
        if r.slide_id not in best or score > best[r.slide_id][0]:
            best[r.slide_id] = (score, r.text)

    top = sorted(best.items(), key=lambda kv: kv[1][0], reverse=True)[:k]
    slides = {
        s.id: s for s in session.scalars(select(Slide).where(Slide.id.in_([sid for sid, _ in top])))
    }
    terms = set(q_tokens)
    hits = [
        SearchHit(slide=slides[sid], score=round(score, 4), snippet=snippet(text, terms))
        for sid, (score, text) in top
        if sid in slides
    ]
    return hits, embedded.usage

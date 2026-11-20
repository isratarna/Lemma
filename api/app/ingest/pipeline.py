"""Document ingestion: pages -> slide regions -> text (+OCR) -> chunks + embeddings.

Re-running is cheap and idempotent:
- Slides are upserted by (document, number), so slide ids stay stable when the layout
  doesn't change (topics, notes and citations keep pointing at the same rows).
- OCR goes through ``TrackedLLM``'s content-hash cache (key includes the rendered PNG), so a
  re-ingest never pays twice for the same region.
- Embeddings are reused for chunks whose text and embedder are unchanged.
"""

import io
import logging
import uuid
from collections.abc import Callable
from dataclasses import dataclass

import pymupdf
from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from app.ai.text import sha256_hex
from app.ai.tracking import TrackedLLM, record_usage
from app.ingest.chunking import chunk_slide
from app.ingest.layout import analyse_page, render_region
from app.ingest.ocr import ocr_image
from app.ingest.pptx import ensure_pdf
from app.models import Chunk, Document, DocumentPage, Slide
from app.services import Services

log = logging.getLogger(__name__)

Progress = Callable[[float], None]


@dataclass
class SlideSpec:
    page: int
    index_on_page: int
    bbox: list[float]
    title: str | None
    text: str
    ocr_used: bool
    content_hash: str


@dataclass
class IngestResult:
    pages: int
    slides: int
    ocr_regions: int
    chunks: int


def _open_pdf(services: Services, document: Document) -> pymupdf.Document:
    path = services.storage.local_path(document.storage_key)
    if path is not None and path.is_file():
        return pymupdf.open(str(path))
    with services.storage.open(document.storage_key) as fh:
        data = fh.read()
    return pymupdf.open(stream=io.BytesIO(data), filetype="pdf")


def ingest_document(  # noqa: PLR0915 - one linear pipeline reads best in one place
    services: Services,
    document_id: uuid.UUID,
    *,
    job_id: uuid.UUID | None = None,
    progress: Progress | None = None,
) -> IngestResult:
    settings = services.settings

    def report(value: float) -> None:
        with services.sessionmaker() as s:
            s.execute(update(Document).where(Document.id == document_id).values(progress=value))
            s.commit()
        if progress is not None:
            progress(value)

    with services.sessionmaker() as session:
        document = session.get(Document, document_id)
        if document is None:
            raise LookupError(f"document {document_id} not found")
        course_id, kind = document.course_id, document.kind
        document.status = "processing"
        document.progress = 0.02
        session.commit()
    # PPTX uploads become a PDF here, outside any DB session (it can take a while).
    ensure_pdf(
        services,
        document_id,
        storage_key=document.storage_key,
        content_type=document.content_type,
    )
    pdf = _open_pdf(services, document)

    llm = TrackedLLM(
        services.llm,
        services.sessionmaker,
        purpose="ocr",
        course_id=course_id,
        document_id=document_id,
        job_id=job_id,
    )

    pages: list[DocumentPage] = []
    specs: list[SlideSpec] = []
    ocr_regions = 0
    try:
        n_pages = pdf.page_count
        for i in range(n_pages):
            page = pdf[i]
            layout = analyse_page(page, split=(kind == "slides"))
            page_ocr = False
            for idx, region in enumerate(layout.regions):
                text, title = region.text, region.title
                ocr_used = False
                content = text
                if len(text) < settings.ocr_min_chars and region.graphics > 0:
                    png = render_region(page, region.rect, dpi=settings.ocr_dpi)
                    content = sha256_hex(png)
                    transcript = ocr_image(llm, png)
                    if transcript:
                        text = f"{text}\n{transcript}".strip() if text else transcript
                        title = title or transcript.splitlines()[0][:200]
                        ocr_used = page_ocr = True
                        ocr_regions += 1
                specs.append(
                    SlideSpec(
                        page=i + 1,
                        index_on_page=idx,
                        bbox=layout.norm(region.rect),
                        title=title,
                        text=text,
                        ocr_used=ocr_used,
                        content_hash=sha256_hex(content),
                    )
                )
            page_text = "\n\n".join(s.text for s in specs if s.page == i + 1 and s.text)
            pages.append(
                DocumentPage(
                    document_id=document_id,
                    page=i + 1,
                    width=layout.width,
                    height=layout.height,
                    text=page_text,
                    blocks=layout.blocks_json(),
                    image_count=len(layout.image_rects),
                    region_count=len(layout.regions),
                    layout=layout.method,
                    ocr_used=page_ocr,
                )
            )
            report(0.05 + 0.75 * (i + 1) / n_pages)
    finally:
        pdf.close()

    chunk_texts = [chunk_slide(spec.title, spec.text) for spec in specs]
    vectors = _embed(services, course_id, document_id, chunk_texts, job_id)

    with services.sessionmaker() as session:
        slides = _save(session, document_id, course_id, pages, specs)
        chunks = _save_chunks(
            session,
            course_id,
            document_id,
            slides,
            chunk_texts,
            vectors,
            model=services.embedder.name,
        )
        services.vectors.write(session, chunks)
        document = session.get(Document, document_id)
        if document is None:  # deleted while we were working
            raise LookupError(f"document {document_id} not found")
        document.status = "ready"
        document.progress = 1.0
        document.error = None
        document.slide_count = len(slides)
        session.commit()
    if progress is not None:
        progress(1.0)
    return IngestResult(
        pages=len(pages), slides=len(specs), ocr_regions=ocr_regions, chunks=len(chunks)
    )


def _save(
    session: Session,
    document_id: uuid.UUID,
    course_id: uuid.UUID,
    pages: list[DocumentPage],
    specs: list[SlideSpec],
) -> list[Slide]:
    session.execute(delete(DocumentPage).where(DocumentPage.document_id == document_id))
    session.add_all(pages)

    existing = {
        s.number: s for s in session.scalars(select(Slide).where(Slide.document_id == document_id))
    }
    slides: list[Slide] = []
    for number, spec in enumerate(specs, start=1):
        slide = existing.pop(number, None)
        if slide is None:
            slide = Slide(document_id=document_id, course_id=course_id, number=number)
            session.add(slide)
        slide.page = spec.page
        slide.index_on_page = spec.index_on_page
        slide.bbox = spec.bbox
        slide.title = spec.title
        slide.text = spec.text
        slide.ocr_used = spec.ocr_used
        slide.content_hash = spec.content_hash
        slides.append(slide)
    for stale in existing.values():
        session.delete(stale)
    session.flush()
    return slides


def _embed(
    services: Services,
    course_id: uuid.UUID,
    document_id: uuid.UUID,
    chunk_texts: list[list[str]],
    job_id: uuid.UUID | None,
) -> dict[str, list[float]]:
    """Vectors for every chunk text, reusing stored ones for unchanged text.

    Runs before the write transaction: on SQLite a second connection (the usage ledger)
    can't write while another holds the write lock.
    """
    embedder = services.embedder
    with services.sessionmaker() as session:
        vectors: dict[str, list[float]] = {
            text: emb
            for text, emb in session.execute(
                select(Chunk.text, Chunk.embedding).where(
                    Chunk.document_id == document_id, Chunk.embedding_model == embedder.name
                )
            )
            if emb
        }
    todo = list(dict.fromkeys(t for texts in chunk_texts for t in texts if t not in vectors))
    if todo:
        result = embedder.embed(todo, input_type="document")
        vectors.update(zip(todo, result.vectors, strict=True))
        record_usage(
            services.sessionmaker,
            result.usage,
            purpose="embed",
            course_id=course_id,
            document_id=document_id,
            job_id=job_id,
        )
    return vectors


def _save_chunks(
    session: Session,
    course_id: uuid.UUID,
    document_id: uuid.UUID,
    slides: list[Slide],
    chunk_texts: list[list[str]],
    vectors: dict[str, list[float]],
    *,
    model: str | None = None,
) -> list[Chunk]:
    session.execute(delete(Chunk).where(Chunk.document_id == document_id))
    chunks = [
        Chunk(
            slide_id=slide.id,
            course_id=course_id,
            document_id=document_id,
            ordinal=ordinal,
            text=text,
            embedding=vectors[text],
            embedding_model=model,
        )
        for slide, texts in zip(slides, chunk_texts, strict=True)
        for ordinal, text in enumerate(texts)
    ]
    session.add_all(chunks)
    session.flush()
    return chunks


def mark_failed(services: Services, document_id: uuid.UUID, error: str, *, final: bool) -> None:
    with services.sessionmaker() as session:
        document = session.get(Document, document_id)
        if document is None:
            return
        document.error = error
        document.status = "failed" if final else "processing"
        session.commit()

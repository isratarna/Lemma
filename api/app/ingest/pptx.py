"""PPTX uploads: the conversion step that runs at the start of the ingest job.

Storage layout (deterministic, no schema change): the upload route stores the original at
``documents/<id>.pptx`` and sets ``Document.storage_key = "documents/<id>.pdf"``,
``content_type = PPTX_CONTENT_TYPE`` and ``page_count = 0``. This step converts the
original into ``storage_key`` and sets ``page_count``. After that the document is an
ordinary PDF to the rest of the pipeline and to ``GET /documents/{id}/file``.

Re-ingesting reuses the converted PDF when it already exists.
"""

import logging
import shutil
import tempfile
import uuid
from pathlib import Path, PurePosixPath

import pymupdf
from sqlalchemy import update

from app.convert import ConversionError, get_converter
from app.models import Document
from app.services import Services

log = logging.getLogger(__name__)

PPTX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.presentationml.presentation"


def source_key(storage_key: str) -> str:
    """Where the original .pptx lives, next to the converted PDF."""
    return str(PurePosixPath(storage_key).with_suffix(".pptx"))


def needs_conversion(content_type: str) -> bool:
    return content_type == PPTX_CONTENT_TYPE


def ensure_pdf(
    services: Services, document_id: uuid.UUID, *, storage_key: str, content_type: str
) -> int | None:
    """Convert the original if this is a PPTX whose PDF doesn't exist yet.

    Returns the new page count, or None when nothing had to be done. Raises
    ``ConversionFailed`` (``ConversionUnavailable`` / ``ConversionError``).
    """
    storage = services.storage
    if not needs_conversion(content_type) or storage.exists(storage_key):
        return None
    settings = services.settings
    converter = get_converter(settings)
    with tempfile.TemporaryDirectory(prefix="lemma-convert-") as work:
        src = Path(work) / "slides.pptx"
        with storage.open(source_key(storage_key)) as fh, src.open("wb") as out:
            shutil.copyfileobj(fh, out, length=1024 * 1024)
        pdf_path = converter.convert_to_pdf(
            src, Path(work) / "out", timeout=settings.pptx_convert_timeout_seconds
        )
        pages = _page_count(pdf_path)
        with pdf_path.open("rb") as fh:
            storage.save(storage_key, fh)
    with services.sessionmaker() as session:
        session.execute(update(Document).where(Document.id == document_id).values(page_count=pages))
        session.commit()
    log.info("Converted PPTX %s to a %d-page PDF with %s", document_id, pages, converter.name)
    return pages


def _page_count(path: Path) -> int:
    try:
        # From bytes, not the path: when opening fails, PyMuPDF keeps the file handle
        # alive with the exception, and on Windows the temp-dir cleanup then fails with a
        # PermissionError that hides this ConversionError.
        with pymupdf.open(stream=path.read_bytes(), filetype="pdf") as pdf:
            pages = pdf.page_count
    except Exception as exc:
        raise ConversionError(f"The converted PDF could not be read: {exc}") from exc
    if pages < 1:
        raise ConversionError("The converted PDF has no pages")
    return pages

import logging
import uuid
import zipfile
from collections.abc import Iterator
from pathlib import PurePath
from typing import Annotated, BinaryIO, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    File,
    Form,
    HTTPException,
    Request,
    UploadFile,
    status,
)
from fastapi.responses import FileResponse, Response, StreamingResponse
from pypdf import PdfReader
from sqlalchemy import select

from app import schemas
from app.config import MB, Settings
from app.db import DbSession
from app.deps import (
    CurrentUser,
    ServicesDep,
    StorageDep,
    get_owned_course,
    get_owned_document,
)
from app.ingest.jobs import enqueue_ingest
from app.ingest.pptx import PPTX_CONTENT_TYPE, needs_conversion, source_key
from app.models import Document
from app.storage import Storage

log = logging.getLogger(__name__)

PDF_CONTENT_TYPES = {"application/pdf", "application/x-pdf"}
PPTX_CONTENT_TYPES = {PPTX_CONTENT_TYPE}
# Types some clients send for any file; then the extension decides.
GENERIC_CONTENT_TYPES = {"", "application/octet-stream"}
ZIP_CONTENT_TYPES = {"application/zip", "application/x-zip-compressed"}
LEGACY_PPT_TYPES = {
    "application/vnd.ms-powerpoint",
    "application/vnd.ms-powerpoint.presentation.macroenabled.12",
}
ZIP_MAGIC = b"PK\x03\x04"
# Multipart framing + the "kind" field on top of the file itself.
MULTIPART_OVERHEAD_BYTES = 1 * MB


def _unsupported(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=detail)


def _clean_filename(name: str | None) -> str:
    # Browsers send a bare name, but strip any path components defensively.
    base = PurePath((name or "").replace("\\", "/")).name.strip()
    base = "".join(ch for ch in base if ch.isprintable())
    return (base or "document.pdf")[:255]


def _content_type(upload: UploadFile) -> str:
    return (upload.content_type or "").split(";")[0].strip().lower()


def _upload_format(upload: UploadFile, filename: str) -> Literal["pdf", "pptx"] | None:
    ctype = _content_type(upload)
    name = filename.lower()
    if ctype in PDF_CONTENT_TYPES:
        return "pdf"
    if ctype in PPTX_CONTENT_TYPES:
        return "pptx"
    # Some clients send a generic type; fall back to the extension.
    if ctype in GENERIC_CONTENT_TYPES and name.endswith(".pdf"):
        return "pdf"
    if ctype in GENERIC_CONTENT_TYPES | ZIP_CONTENT_TYPES and name.endswith(".pptx"):
        return "pptx"
    return None


def _accepted_format(upload: UploadFile, filename: str) -> Literal["pdf", "pptx"]:
    fmt = _upload_format(upload, filename)
    if fmt is not None:
        return fmt
    if _content_type(upload) in LEGACY_PPT_TYPES or filename.lower().endswith((".ppt", ".pptm")):
        raise _unsupported(
            "Old .ppt and macro-enabled .pptm files are not supported: save the deck "
            "as .pptx or export it to PDF."
        )
    raise _unsupported(
        f"Unsupported file type {upload.content_type or 'unknown'!r}: upload a PDF "
        "or a PowerPoint .pptx file."
    )


def _checked_size(fh: BinaryIO, settings: Settings) -> int:
    fh.seek(0, 2)
    size = fh.tell()
    if size > settings.max_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=f"File too large: limit is {settings.max_upload_bytes // MB} MB.",
        )
    if size == 0:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="File is empty."
        )
    return size


def _check_pptx(fh: BinaryIO) -> None:
    """A real .pptx: a zip (magic bytes) that holds ppt/presentation.xml. Nothing is
    extracted here; LibreOffice reads it later, in the ingest job."""
    fh.seek(0)
    if fh.read(4) != ZIP_MAGIC:
        raise _unsupported(
            "File is not a valid PPTX (not a zip archive; password-protected files are "
            "not supported)."
        )
    fh.seek(0)
    try:
        with zipfile.ZipFile(fh) as archive:
            names = set(archive.namelist())
    except (zipfile.BadZipFile, ValueError) as exc:
        raise _unsupported("File is not a valid PPTX (corrupt zip archive).") from exc
    if "ppt/presentation.xml" not in names:
        raise _unsupported("File is not a valid PPTX (no ppt/presentation.xml inside).")
    fh.seek(0)


def _read_page_count(fh: BinaryIO) -> int:
    fh.seek(0)
    if fh.read(1024).find(b"%PDF-") == -1:
        raise _unsupported("File is not a valid PDF (missing %PDF header).")
    fh.seek(0)
    try:
        reader = PdfReader(fh)
        if reader.is_encrypted and not reader.decrypt(""):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Password-protected PDFs are not supported.",
            )
        count = len(reader.pages)
    except HTTPException:
        raise
    except Exception as exc:
        log.info("PDF parse failed: %s", exc)
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Could not read the PDF; it may be corrupt.",
        ) from exc
    if count < 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="PDF has no pages."
        )
    return count


def _iter_blob(fh: BinaryIO, chunk: int = 1024 * 1024) -> Iterator[bytes]:
    """Stream a blob in fixed-size chunks and always close it."""
    try:
        while data := fh.read(chunk):
            yield data
    finally:
        fh.close()


def _ascii_filename(name: str) -> str:
    return "".join(ch if ch.isascii() and ch not in '"\\' else "_" for ch in name)


def _parse_byte_range(header: str, total: int) -> tuple[int, int] | None:
    """Parse one RFC 9110 byte range header against ``total`` bytes, or None if invalid."""
    if total <= 0:
        return None
    spec = header.strip()
    if not spec.lower().startswith("bytes="):
        return None
    part = spec[6:].strip()
    if "," in part or "-" not in part:
        return None
    start_s, _, end_s = part.partition("-")
    try:
        if not start_s:
            suffix = int(end_s)
            if suffix <= 0:
                return None
            return max(0, total - suffix), total - 1
        start = int(start_s)
        end = total - 1 if not end_s else int(end_s)
    except ValueError:
        return None
    if start < 0 or end < start or start >= total:
        return None
    return start, min(end, total - 1)


def _serve_remote_file(
    document: Document,
    filename: str,
    request: Request,
    storage: Storage,
    headers: dict[str, str],
) -> StreamingResponse | Response:
    disposition = f'inline; filename="{_ascii_filename(filename)}"'
    range_header = request.headers.get("range")
    size_fn = getattr(storage, "size", None)
    open_range_fn = getattr(storage, "open_range", None)
    if range_header and callable(size_fn) and callable(open_range_fn):
        total = size_fn(document.storage_key)
        if total is None:
            total = document.size_bytes
        parsed = _parse_byte_range(range_header, total) if total else None
        if total is not None and total > 0 and parsed is None:
            return Response(
                status_code=status.HTTP_416_RANGE_NOT_SATISFIABLE,
                headers={"Content-Range": f"bytes */{total}", "Accept-Ranges": "bytes"},
            )
        if parsed is not None:
            start, end = parsed
            return StreamingResponse(
                open_range_fn(document.storage_key, start, end),
                status_code=status.HTTP_206_PARTIAL_CONTENT,
                media_type="application/pdf",
                headers=headers
                | {
                    "Accept-Ranges": "bytes",
                    "Content-Range": f"bytes {start}-{end}/{total}",
                    "Content-Length": str(end - start + 1),
                    "Content-Disposition": disposition,
                },
            )
    extra_headers = {"Content-Disposition": disposition}
    if callable(open_range_fn):
        extra_headers["Accept-Ranges"] = "bytes"
    return StreamingResponse(
        _iter_blob(storage.open(document.storage_key)),
        media_type="application/pdf",
        headers=headers | extra_headers,
    )


def make_router(settings: Settings) -> APIRouter:
    router = APIRouter(tags=["documents"])

    @router.post(
        "/courses/{course_id}/documents",
        status_code=status.HTTP_201_CREATED,
        max_body_size=settings.max_upload_bytes + MULTIPART_OVERHEAD_BYTES,
    )
    def upload_document(
        course_id: uuid.UUID,
        file: Annotated[UploadFile, File()],
        kind: Annotated[schemas.DocumentKind, Form()],
        db: DbSession,
        user: CurrentUser,
        storage: StorageDep,
        services: ServicesDep,
        background: BackgroundTasks,
    ) -> schemas.Document:
        """Store a PDF or PPTX and queue its ingestion (status "uploaded" -> "processing"
        -> "ready" | "failed"; poll GET /documents/{id}).

        A PPTX is converted to PDF by the ingest job: until then its ``page_count`` is 0
        and ``GET /documents/{id}/file`` is 409."""
        course = get_owned_course(db, user, course_id)
        filename = _clean_filename(file.filename)

        fmt = _accepted_format(file, filename)
        fh = file.file
        size = _checked_size(fh, settings)

        document_id = uuid.uuid4()
        key = f"documents/{document_id}.pdf"
        if fmt == "pdf":
            page_count = _read_page_count(fh)
            content_type, blob_key = "application/pdf", key
        else:
            _check_pptx(fh)
            # The ingest job converts documents/<id>.pptx into documents/<id>.pdf (the
            # storage_key) and sets page_count (see app.ingest.pptx).
            page_count = 0
            content_type, blob_key = PPTX_CONTENT_TYPE, source_key(key)
        fh.seek(0)
        storage.save(blob_key, fh)
        document = Document(
            id=document_id,
            course_id=course.id,
            kind=kind,
            filename=filename,
            content_type=content_type,
            size_bytes=size,
            storage_key=key,
            page_count=page_count,
            status="uploaded",
        )
        db.add(document)
        try:
            db.commit()
        except Exception:
            db.rollback()
            storage.delete(blob_key)
            raise
        response = schemas.Document.model_validate(document)
        enqueue_ingest(db, services, document, user_id=user.id, background=background)
        return response

    @router.get("/courses/{course_id}/documents")
    def list_documents(
        course_id: uuid.UUID, db: DbSession, user: CurrentUser
    ) -> list[schemas.Document]:
        course = get_owned_course(db, user, course_id)
        # Explanation PDFs are generated, not uploaded: they are listed with their
        # explanation (GET /courses/{id}/explanations), not here.
        docs = db.scalars(
            select(Document)
            .where(Document.course_id == course.id, Document.kind != "explanation")
            .order_by(Document.created_at, Document.id)
        )
        return [schemas.Document.model_validate(d) for d in docs]

    @router.get("/documents/{document_id}")
    def get_document(document_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Document:
        return schemas.Document.model_validate(get_owned_document(db, user, document_id))

    @router.get(
        "/documents/{document_id}/file",
        response_class=FileResponse,
        response_model=None,
        responses={
            200: {"content": {"application/pdf": {}}},
            409: {"description": "A PPTX not converted to PDF (yet, or the conversion failed)"},
        },
    )
    def get_document_file(
        document_id: uuid.UUID,
        request: Request,
        db: DbSession,
        user: CurrentUser,
        storage: StorageDep,
    ) -> FileResponse | StreamingResponse | Response:
        """The PDF (for a PPTX upload, the converted PDF)."""
        document = get_owned_document(db, user, document_id)
        if not storage.exists(document.storage_key):
            if needs_conversion(document.content_type):
                detail = (
                    f"This PowerPoint file could not be converted to PDF: {document.error}"
                    if document.status == "failed"
                    else "The PowerPoint file is still being converted to PDF. Poll "
                    "GET /documents/{id} until page_count is above 0."
                )
                raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=detail)
            log.error("Blob missing for document %s (%s)", document.id, document.storage_key)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
        headers = {"Cache-Control": "private, max-age=3600"}
        filename = document.filename
        if needs_conversion(document.content_type):
            filename = str(PurePath(filename).with_suffix(".pdf"))
        path = storage.local_path(document.storage_key)
        if path is not None:
            # FileResponse supports HTTP Range requests, which PDF.js uses for big files.
            return FileResponse(
                path,
                media_type="application/pdf",
                filename=filename,
                content_disposition_type="inline",
                headers=headers,
            )
        return _serve_remote_file(document, filename, request, storage, headers)

    return router

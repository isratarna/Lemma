import logging
import uuid
from pathlib import PurePath
from typing import Annotated, BinaryIO

from fastapi import APIRouter, BackgroundTasks, File, Form, HTTPException, UploadFile, status
from fastapi.responses import FileResponse, StreamingResponse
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
from app.models import Document

log = logging.getLogger(__name__)

PDF_CONTENT_TYPES = {"application/pdf", "application/x-pdf"}
# Multipart framing + the "kind" field on top of the file itself.
MULTIPART_OVERHEAD_BYTES = 1 * MB


def _unsupported(detail: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, detail=detail)


def _clean_filename(name: str | None) -> str:
    # Browsers send a bare name, but strip any path components defensively.
    base = PurePath((name or "").replace("\\", "/")).name.strip()
    base = "".join(ch for ch in base if ch.isprintable())
    return (base or "document.pdf")[:255]


def _is_pdf_upload(upload: UploadFile, filename: str) -> bool:
    ctype = (upload.content_type or "").split(";")[0].strip().lower()
    if ctype in PDF_CONTENT_TYPES:
        return True
    # Some clients send a generic type; fall back to the extension.
    return ctype in {"", "application/octet-stream"} and filename.lower().endswith(".pdf")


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
        """Store the PDF and queue its ingestion (status "uploaded" -> "processing" ->
        "ready" | "failed"; poll GET /documents/{id})."""
        course = get_owned_course(db, user, course_id)
        filename = _clean_filename(file.filename)

        if not _is_pdf_upload(file, filename):
            raise _unsupported(
                f"Unsupported file type {file.content_type or 'unknown'!r}: only PDF "
                "(application/pdf) is accepted for now. Export PPTX slides to PDF first; "
                "PPTX conversion is coming later."
            )

        fh = file.file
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

        page_count = _read_page_count(fh)

        document_id = uuid.uuid4()
        key = f"documents/{document_id}.pdf"
        fh.seek(0)
        storage.save(key, fh)
        document = Document(
            id=document_id,
            course_id=course.id,
            kind=kind,
            filename=filename,
            content_type="application/pdf",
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
            storage.delete(key)
            raise
        response = schemas.Document.model_validate(document)
        enqueue_ingest(db, services, document, user_id=user.id, background=background)
        return response

    @router.get("/courses/{course_id}/documents")
    def list_documents(
        course_id: uuid.UUID, db: DbSession, user: CurrentUser
    ) -> list[schemas.Document]:
        course = get_owned_course(db, user, course_id)
        docs = db.scalars(
            select(Document)
            .where(Document.course_id == course.id)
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
        responses={200: {"content": {"application/pdf": {}}}},
    )
    def get_document_file(
        document_id: uuid.UUID, db: DbSession, user: CurrentUser, storage: StorageDep
    ) -> FileResponse | StreamingResponse:
        document = get_owned_document(db, user, document_id)
        if not storage.exists(document.storage_key):
            log.error("Blob missing for document %s (%s)", document.id, document.storage_key)
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="File not found")
        headers = {"Cache-Control": "private, max-age=3600"}
        path = storage.local_path(document.storage_key)
        if path is not None:
            # FileResponse supports HTTP Range requests, which PDF.js uses for big files.
            return FileResponse(
                path,
                media_type="application/pdf",
                filename=document.filename,
                content_disposition_type="inline",
                headers=headers,
            )
        return StreamingResponse(
            storage.open(document.storage_key), media_type="application/pdf", headers=headers
        )

    return router

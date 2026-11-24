import io
import os
import uuid
from datetime import datetime

from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.config import Settings

from . import pptxgen
from .conftest import make_pdf


def test_health(client: TestClient) -> None:
    res = client.get("/health")
    assert res.status_code == 200
    assert res.json() == {"status": "ok"}


def test_cors_allows_frontend_origin(client: TestClient) -> None:
    res = client.options(
        "/courses",
        headers={"Origin": "http://localhost:3000", "Access-Control-Request-Method": "POST"},
    )
    assert res.status_code == 200
    assert res.headers["access-control-allow-origin"] == "http://localhost:3000"


def test_course_crud(client: TestClient) -> None:
    res = client.post("/courses", json={"title": "  Linear Algebra  "})
    assert res.status_code == 201
    course = res.json()
    assert set(course) == {"id", "title", "description", "created_at"}
    assert course["title"] == "Linear Algebra"
    uuid.UUID(course["id"])
    assert datetime.fromisoformat(course["created_at"]).tzinfo is not None

    client.post("/courses", json={"title": "Probability"})
    listed = client.get("/courses").json()
    assert [c["title"] for c in listed] == ["Linear Algebra", "Probability"]

    res = client.get(f"/courses/{course['id']}")
    assert res.status_code == 200
    assert res.json() == course


def test_course_validation_and_unknown(client: TestClient) -> None:
    assert client.post("/courses", json={"title": "   "}).status_code == 422
    assert client.post("/courses", json={}).status_code == 422
    res = client.get(f"/courses/{uuid.uuid4()}")
    assert res.status_code == 404
    assert res.json() == {"detail": "Course not found"}
    assert client.get("/courses/not-a-uuid").status_code == 422


def test_upload_pdf_happy_path(
    client: TestClient, course: dict, pdf_bytes: bytes, settings: Settings
) -> None:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("past paper 2023.pdf", pdf_bytes, "application/pdf")},
        data={"kind": "past_paper"},
    )
    assert res.status_code == 201, res.text
    doc = res.json()
    assert set(doc) == {
        "id",
        "course_id",
        "kind",
        "filename",
        "page_count",
        "status",
        "progress",
        "error",
        "slide_count",
        "created_at",
    }
    assert doc["course_id"] == course["id"]
    assert doc["kind"] == "past_paper"
    assert doc["filename"] == "past paper 2023.pdf"
    assert doc["page_count"] == 3
    assert doc["status"] == "uploaded"
    assert (settings.storage_dir / "documents" / f"{doc['id']}.pdf").read_bytes() == pdf_bytes

    # Ingestion ran inline (INLINE_JOBS) right after the upload response.
    ready = client.get(f"/documents/{doc['id']}").json()
    assert ready == doc | {"status": "ready", "progress": 1.0, "slide_count": 3}
    assert client.get(f"/courses/{course['id']}/documents").json() == [ready]

    res = client.get(f"/documents/{doc['id']}/file")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.headers["content-disposition"].startswith("inline")
    assert res.content == pdf_bytes


def test_file_supports_range_requests(client: TestClient, document: dict) -> None:
    res = client.get(f"/documents/{document['id']}/file", headers={"Range": "bytes=0-4"})
    assert res.status_code == 206
    assert res.content == b"%PDF-"


def test_upload_rejects_non_pdf_types(client: TestClient, course: dict) -> None:
    """PDF and PPTX are accepted (see test_pptx.py); everything else is 415, and nothing
    is stored."""
    pptx = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
    cases = [
        # (filename, bytes, content type, words expected in the detail)
        ("notes.txt", b"hello", "text/plain", "upload a PDF or a PowerPoint .pptx"),
        ("notes.txt", b"hello", "application/octet-stream", "upload a PDF or a PowerPoint"),
        ("image.png", b"\x89PNG\r\n", "image/png", "Unsupported file type"),
        # A zip pretending to be a deck: magic bytes but no archive behind them...
        ("lecture.pptx", b"PK\x03\x04fake", pptx, "not a valid PPTX"),
        # ...a real zip that isn't a presentation...
        ("lecture.pptx", pptxgen.zip_without_presentation(), pptx, "no ppt/presentation.xml"),
        ("lecture.pptx", pptxgen.zip_without_presentation(), "application/zip", "presentation"),
        # ...and not a zip at all.
        ("lecture.pptx", b"definitely not a zip", pptx, "not a zip archive"),
        # Old and macro-enabled PowerPoint formats.
        ("old.ppt", b"\xd0\xcf\x11\xe0", "application/vnd.ms-powerpoint", ".ppt"),
        ("macro.pptm", b"PK\x03\x04", "application/octet-stream", ".pptm"),
        # A .pptx name doesn't make a text file a deck.
        ("notes.pptx", b"hello", "text/plain", "Unsupported file type"),
        # Claims to be a PDF but isn't.
        ("fake.pdf", b"definitely not a pdf", "application/pdf", "not a valid PDF"),
    ]
    for name, data, ctype, words in cases:
        res = client.post(
            f"/courses/{course['id']}/documents",
            files={"file": (name, data, ctype)},
            data={"kind": "slides"},
        )
        assert res.status_code == 415, (name, ctype, res.text)
        assert words in res.json()["detail"], (name, ctype, res.json()["detail"])
    assert client.get(f"/courses/{course['id']}/documents").json() == []
    stored = client.app.state.settings.storage_dir / "documents"
    assert not stored.exists() or not any(stored.iterdir())


def test_upload_accepts_octet_stream_with_pdf_extension(
    client: TestClient, course: dict, pdf_bytes: bytes
) -> None:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("slides.PDF", pdf_bytes, "application/octet-stream")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text


def test_upload_corrupt_pdf_is_422(client: TestClient, course: dict) -> None:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("broken.pdf", b"%PDF-1.7\ngarbage garbage", "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 422
    assert "corrupt" in res.json()["detail"]


def test_upload_validation(client: TestClient, course: dict, pdf_bytes: bytes) -> None:
    url = f"/courses/{course['id']}/documents"
    pdf = {"file": ("a.pdf", pdf_bytes, "application/pdf")}
    assert client.post(url, files=pdf, data={"kind": "lecture"}).status_code == 422
    assert client.post(url, files=pdf).status_code == 422
    assert client.post(url, data={"kind": "slides"}).status_code == 422
    res = client.post(f"/courses/{uuid.uuid4()}/documents", files=pdf, data={"kind": "slides"})
    assert res.status_code == 404


def test_upload_too_large(settings: Settings, make_client) -> None:
    small = settings.model_copy(update={"max_upload_bytes": 2_000})
    client = make_client(small)
    course = client.post("/courses", json={"title": "Big"}).json()
    big_pdf = make_pdf(200)
    assert len(big_pdf) > 2_000
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("big.pdf", big_pdf, "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 413
    assert "too large" in res.json()["detail"]


def test_unknown_document(client: TestClient) -> None:
    missing = uuid.uuid4()
    assert client.get(f"/documents/{missing}").status_code == 404
    assert client.get(f"/documents/{missing}/file").status_code == 404
    assert client.get(f"/courses/{missing}/documents").status_code == 404


def test_upload_larger_than_json_cap_is_allowed(client: TestClient, course: dict) -> None:
    """The upload route's own 50 MB limit overrides the 2 MB default body cap."""
    writer = PdfWriter()
    writer.add_blank_page(width=612, height=792)
    writer.add_attachment("padding.bin", os.urandom(3 * 1024 * 1024))
    buf = io.BytesIO()
    writer.write(buf)
    assert buf.tell() > 3 * 1024 * 1024
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("big.pdf", buf.getvalue(), "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    assert res.json()["page_count"] == 1

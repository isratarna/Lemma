"""PowerPoint uploads: stored as .pptx, converted to PDF by the ingest job, then ingested.

The pipeline tests use a fake converter (registered under PPTX_CONVERTER=fake), so they
run without LibreOffice. ``test_real_libreoffice_conversion`` runs only where ``soffice``
is installed (the Docker image, the api-postgres CI job).
"""

import shutil
import sys
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path

import pymupdf
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.convert import (
    UNAVAILABLE_MESSAGE,
    ConversionError,
    ConversionUnavailable,
    SofficeConverter,
    get_converter,
    register_converter,
    unregister_converter,
)
from app.convert.soffice import _run
from app.jobs.queue import claim_next, execute
from app.models import Job

from . import pdfgen, pptxgen

PPTX = "application/vnd.openxmlformats-officedocument.presentationml.presentation"
DECK = [
    ("Bayes rule", ["P(A|B) = P(B|A) P(A) / P(B)", "Posterior from prior and likelihood"]),
    ("Independence", ["P(A and B) = P(A) P(B)", "Conditional independence"]),
]


class FakeConverter:
    """Writes a PDF made from DECK (or fails on demand) and records each call."""

    name = "fake"

    def __init__(self) -> None:
        self.calls: list[Path] = []
        self.error: Exception | None = None

    def convert_to_pdf(self, source: Path, out_dir: Path, *, timeout: float) -> Path:
        self.calls.append(source)
        assert source.suffix == ".pptx"
        assert source.read_bytes()[:4] == b"PK\x03\x04"
        if self.error is not None:
            raise self.error
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / f"{source.stem}.pdf"
        out.write_bytes(pdfgen.deck(DECK))
        return out


@pytest.fixture
def fake_converter() -> Iterator[FakeConverter]:
    converter = FakeConverter()
    register_converter("fake", lambda _settings: converter)
    yield converter
    unregister_converter("fake")


def _settings(settings: Settings, **update: object) -> Settings:
    return settings.model_copy(update=update)


def upload_pptx(client: TestClient, course_id: str, data: bytes | None = None, **kw) -> dict:
    res = client.post(
        f"/courses/{course_id}/documents",
        files={
            "file": (
                kw.get("name", "Lecture 1.pptx"),
                data or pptxgen.pptx(DECK),
                kw.get("ctype", PPTX),
            )
        },
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    return res.json()


def _course(client: TestClient) -> str:
    return client.post("/courses", json={"title": "Probability"}).json()["id"]


def _drain(client: TestClient) -> None:
    services = client.app.state.services
    while (job_id := claim_next(services, "test-worker")) is not None:
        execute(services, job_id)


def test_pptx_upload_is_converted_then_ingested(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    fake_converter: FakeConverter,
) -> None:
    client = make_client(_settings(settings, pptx_converter="fake"))
    course_id = _course(client)
    created = upload_pptx(client, course_id)
    # The upload response is from before the job ran: nothing converted yet.
    assert (created["status"], created["page_count"], created["filename"]) == (
        "uploaded",
        0,
        "Lecture 1.pptx",
    )
    # Original stored next to where the PDF will go.
    stored = settings.storage_dir / "documents"
    assert (stored / f"{created['id']}.pptx").is_file()

    doc = client.get(f"/documents/{created['id']}").json()
    assert (doc["status"], doc["page_count"], doc["slide_count"]) == ("ready", 2, 2)
    assert doc["error"] is None
    assert len(fake_converter.calls) == 1

    slides = client.get(f"/documents/{created['id']}/slides").json()
    assert [s["title"] for s in slides] == ["Bayes rule", "Independence"]

    res = client.get(f"/documents/{created['id']}/file")
    assert res.status_code == 200
    assert res.headers["content-type"] == "application/pdf"
    assert res.content.startswith(b"%PDF-")
    # Served under the .pdf name (RFC 5987-encoded because of the space).
    assert "Lecture%201.pdf" in res.headers["content-disposition"]
    assert (stored / f"{created['id']}.pdf").is_file()

    # Margin notes work on the converted pages.
    res = client.put(f"/documents/{created['id']}/pages/2/notes/right", json={"text": "ok"})
    assert res.status_code == 200

    # Re-ingesting reuses the converted PDF.
    res = client.post(f"/documents/{created['id']}/ingest")
    assert res.status_code == 202
    assert len(fake_converter.calls) == 1
    assert client.get(f"/documents/{created['id']}").json()["status"] == "ready"


def test_pptx_before_conversion(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    fake_converter: FakeConverter,
) -> None:
    """With a separate worker (INLINE_JOBS=false) the document is visible before the job
    runs: page_count 0, the file route is 409, and notes can't be saved yet."""
    client = make_client(_settings(settings, pptx_converter="fake", inline_jobs=False))
    course_id = _course(client)
    doc_id = upload_pptx(client, course_id)["id"]

    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["page_count"], doc["slide_count"], doc["error"]) == (
        "uploaded",
        0,
        0,
        None,
    )
    res = client.get(f"/documents/{doc_id}/file")
    assert res.status_code == 409
    assert "still being converted" in res.json()["detail"]
    res = client.put(f"/documents/{doc_id}/pages/1/notes/left", json={"text": "early"})
    assert res.status_code == 422
    assert client.get(f"/documents/{doc_id}/slides").json() == []

    _drain(client)
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["page_count"]) == ("ready", 2)
    assert client.get(f"/documents/{doc_id}/file").status_code == 200


def test_pptx_accepted_with_generic_content_types(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    fake_converter: FakeConverter,
) -> None:
    client = make_client(_settings(settings, pptx_converter="fake"))
    course_id = _course(client)
    for ctype in ("application/octet-stream", "application/zip", "application/x-zip-compressed"):
        doc = upload_pptx(client, course_id, name="deck.PPTX", ctype=ctype)
        assert client.get(f"/documents/{doc['id']}").json()["status"] == "ready"


def test_soffice_missing_fails_the_document_clearly(
    make_client: Callable[[Settings], TestClient], settings: Settings
) -> None:
    client = make_client(_settings(settings, soffice_binary=f"no-such-soffice-{uuid.uuid4().hex}"))
    course_id = _course(client)
    doc_id = upload_pptx(client, course_id)["id"]

    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed"
    assert doc["page_count"] == 0
    assert doc["error"] == f"{UNAVAILABLE_MESSAGE} (LibreOffice is not installed)"

    # Failed at once: a missing converter is not retried.
    with client.app.state.sessionmaker() as s:
        job = s.query(Job).filter(Job.document_id == uuid.UUID(doc_id)).one()
        assert (job.status, job.attempts) == ("failed", 1)
        assert UNAVAILABLE_MESSAGE in (job.error or "")

    res = client.get(f"/documents/{doc_id}/file")
    assert res.status_code == 409
    assert "could not be converted" in res.json()["detail"]
    assert UNAVAILABLE_MESSAGE in res.json()["detail"]


def test_conversion_error_fails_without_retry_and_can_be_rerun(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    fake_converter: FakeConverter,
) -> None:
    client = make_client(_settings(settings, pptx_converter="fake", job_max_attempts=3))
    course_id = _course(client)
    fake_converter.error = ConversionError("LibreOffice could not convert the file (exit code 1)")
    doc_id = upload_pptx(client, course_id)["id"]
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed"
    assert doc["error"] == "LibreOffice could not convert the file (exit code 1)"
    assert len(fake_converter.calls) == 1

    # Fixed (say LibreOffice got installed): POST /ingest runs it again.
    fake_converter.error = None
    assert client.post(f"/documents/{doc_id}/ingest").status_code == 202
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["page_count"]) == ("ready", 2)


def test_unknown_converter_name() -> None:
    with pytest.raises(ConversionUnavailable, match="unknown PPTX_CONVERTER"):
        get_converter(Settings(pptx_converter="nope"))
    assert isinstance(get_converter(Settings()), SofficeConverter)


def test_converted_pdf_must_be_readable(
    make_client: Callable[[Settings], TestClient],
    settings: Settings,
    fake_converter: FakeConverter,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken(source: Path, out_dir: Path, *, timeout: float) -> Path:
        out_dir.mkdir(parents=True, exist_ok=True)
        out = out_dir / "slides.pdf"
        out.write_bytes(b"%PDF-1.4 truncated")
        return out

    monkeypatch.setattr(fake_converter, "convert_to_pdf", broken)
    client = make_client(_settings(settings, pptx_converter="fake"))
    doc_id = upload_pptx(client, _course(client))["id"]
    doc = client.get(f"/documents/{doc_id}").json()
    assert doc["status"] == "failed"
    assert "converted PDF" in doc["error"]


# -- SofficeConverter without LibreOffice --------------------------------------------------


def test_soffice_converter_reports_a_failing_binary(tmp_path: Path) -> None:
    # Python as a stand-in "soffice": it rejects LibreOffice's flags and exits non-zero.
    src = tmp_path / "slides.pptx"
    src.write_bytes(pptxgen.pptx(DECK))
    converter = SofficeConverter(sys.executable)
    with pytest.raises(ConversionError, match=r"could not convert the file \(exit code \d+\)"):
        converter.convert_to_pdf(src, tmp_path / "out", timeout=30)
    with pytest.raises(ConversionUnavailable, match="not installed"):
        SofficeConverter("no-such-binary-xyz").convert_to_pdf(src, tmp_path, timeout=1)


def test_soffice_run_timeout_kills_the_process(tmp_path: Path) -> None:
    cmd = [sys.executable, "-c", "import time; time.sleep(60)"]
    with pytest.raises(ConversionError, match="timed out"):
        _run(cmd, env={}, cwd=str(tmp_path), timeout=0.5)


# -- the real thing ------------------------------------------------------------------------

SOFFICE = shutil.which("soffice") or shutil.which("libreoffice")


@pytest.mark.skipif(SOFFICE is None, reason="LibreOffice (soffice) is not installed")
def test_real_libreoffice_conversion(
    tmp_path: Path, make_client: Callable[[Settings], TestClient], settings: Settings
) -> None:
    assert SOFFICE is not None
    src = tmp_path / "deck.pptx"
    src.write_bytes(pptxgen.pptx(DECK))
    out = SofficeConverter(SOFFICE).convert_to_pdf(src, tmp_path / "out", timeout=180)
    with pymupdf.open(str(out)) as pdf:
        assert pdf.page_count == 2
        text = pdf[0].get_text()
    assert "Bayes rule" in text

    # And through the API.
    client = make_client(_settings(settings, soffice_binary=SOFFICE))
    doc_id = upload_pptx(client, _course(client))["id"]
    doc = client.get(f"/documents/{doc_id}").json()
    assert (doc["status"], doc["page_count"]) == ("ready", 2), doc
    titles = [s["title"] for s in client.get(f"/documents/{doc_id}/slides").json()]
    assert titles[0] == "Bayes rule"

"""Fixtures for the seed script's tests: a real app on a temp SQLite DB (offline, fake model)
and a mocked ocw.mit.edu. Nothing here touches the network."""

import re
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

import httpx2 as httpx
import pymupdf
import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import create_app
from scripts import seed_demo

API_DIR = Path(__file__).resolve().parent.parent.parent


def pdf_bytes(*lines: str, landscape: bool = False) -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=792 if landscape else 612, height=612 if landscape else 792)
    for i, line in enumerate(lines):
        page.insert_text((56, 70 + 22 * i), line, fontsize=14 if landscape else 11)
    return doc.tobytes()


@dataclass
class FakeOcw:
    """ocw.mit.edu: resource pages that link a hashed PDF name, and the PDFs themselves."""

    requests: list[str] = field(default_factory=list)
    #: slug -> HTTP status for the PDF (e.g. 500), or "notpdf"
    pdf_problems: dict[str, int | str] = field(default_factory=dict)
    #: slug -> "404" (page missing) or "nolink" (page without a PDF link)
    page_problems: dict[str, str] = field(default_factory=dict)
    #: slug -> number of 503s to answer before the PDF
    flaky: dict[str, int] = field(default_factory=dict)
    pdf_hits: dict[str, int] = field(default_factory=dict)

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(str(request.url))
        path = request.url.path
        m = re.fullmatch(r"/courses/([^/]+)/resources/([^/]+)/", path)
        if m:
            course, slug = m.groups()
            problem = self.page_problems.get(slug)
            if problem == "404":
                return httpx.Response(404, text="not found")
            if problem == "nolink":
                return httpx.Response(200, text="<html><a href='/about/'>about</a></html>")
            html = (
                "<html><a href='/courses/other-course/zzz.pdf'>other</a>"
                f'<a href="/courses/{course}/0123abcd_{slug.upper()}.pdf">download</a></html>'
            )
            return httpx.Response(200, text=html)
        m = re.fullmatch(r"/courses/([^/]+)/0123abcd_(.+)\.pdf", path)
        if m:
            slug = m.group(2).lower()
            self.pdf_hits[slug] = self.pdf_hits.get(slug, 0) + 1
            if self.flaky.get(slug, 0) >= self.pdf_hits[slug]:
                return httpx.Response(503, text="busy")
            problem = self.pdf_problems.get(slug)
            if problem == "notpdf":
                return httpx.Response(200, content=b"<html>login</html>")
            if isinstance(problem, int):
                return httpx.Response(problem, text="error")
            return httpx.Response(200, content=self.pdf_for(slug))
        return httpx.Response(404, text="unknown")

    @staticmethod
    def pdf_for(slug: str) -> bytes:
        if "quiz" in slug or "final" in slug or "exam" in slug:
            return pdf_bytes(
                f"Exam {slug}",
                "1. Probability of events. [6 marks]",
                "(a) What is the probability of drawing two aces from a deck? [3 marks]",
                "(b) Compute the expected value of a fair die roll. [3 marks]",
            )
        return pdf_bytes(
            f"Lecture {slug}", "- sample spaces", "- probability axioms", landscape=True
        )

    def client(self) -> httpx.Client:
        return httpx.Client(
            transport=httpx.MockTransport(self.handler),
            follow_redirects=True,
            base_url=seed_demo.OCW,
        )


@pytest.fixture
def ocw() -> FakeOcw:
    return FakeOcw()


@pytest.fixture
def api(tmp_path: Path) -> Iterator[TestClient]:
    url = f"sqlite:///{(tmp_path / 'seed.db').as_posix()}"
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", url)
    cfg.attributes["configure_logger"] = False
    command.upgrade(cfg, "head")
    settings = Settings(
        database_url=url,
        storage_dir=tmp_path / "storage",
        ai_provider="fake",
        ai_backends="",
        anthropic_api_key=None,
        embedder="local",
        voyage_api_key=None,
        inline_jobs=True,
        job_retry_base_seconds=0.0,
    )
    with TestClient(create_app(settings)) as client:
        yield client

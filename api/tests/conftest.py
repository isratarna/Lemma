import io
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pypdf import PdfWriter

from app.config import Settings
from app.main import create_app

API_DIR = Path(__file__).resolve().parent.parent


def make_pdf(pages: int = 3) -> bytes:
    writer = PdfWriter()
    for _ in range(pages):
        writer.add_blank_page(width=612, height=792)
    buf = io.BytesIO()
    writer.write(buf)
    return buf.getvalue()


@pytest.fixture
def pdf_bytes() -> bytes:
    return make_pdf(3)


def alembic_config(database_url: str) -> Config:
    cfg = Config(str(API_DIR / "alembic.ini"))
    cfg.set_main_option("sqlalchemy.url", database_url)
    cfg.attributes["configure_logger"] = False
    return cfg


@pytest.fixture
def settings(tmp_path: Path) -> Settings:
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    # Build the schema with the real migrations so tests also exercise them.
    command.upgrade(alembic_config(url), "head")
    # Tests are always offline: fake LLM, local embedder, jobs run in-process.
    return Settings(
        database_url=url,
        storage_dir=tmp_path / "storage",
        ai_provider="fake",
        anthropic_api_key=None,
        embedder="local",
        voyage_api_key=None,
        inline_jobs=True,
        job_retry_base_seconds=0.0,
    )


@pytest.fixture
def make_client() -> Iterator[Callable[[Settings], TestClient]]:
    clients: list[TestClient] = []

    def _make(settings: Settings) -> TestClient:
        client = TestClient(create_app(settings))
        client.__enter__()  # run lifespan (creates the dev user)
        clients.append(client)
        return client

    yield _make
    for c in clients:
        c.__exit__(None, None, None)


@pytest.fixture
def client(settings: Settings, make_client: Callable[[Settings], TestClient]) -> TestClient:
    return make_client(settings)


@pytest.fixture
def course(client: TestClient) -> dict:
    res = client.post("/courses", json={"title": "Signals & Systems"})
    assert res.status_code == 201, res.text
    return res.json()


@pytest.fixture
def document(client: TestClient, course: dict, pdf_bytes: bytes) -> dict:
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("week1.pdf", pdf_bytes, "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text
    return res.json()

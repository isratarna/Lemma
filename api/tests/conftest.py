import io
import os
from collections.abc import Callable, Iterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi.testclient import TestClient
from pypdf import PdfWriter
from sqlalchemy import create_engine, inspect, make_url, text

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


# -- database: a temp SQLite file per test, or a Postgres override ------------------------
#
# Set TEST_DATABASE_URL (or DATABASE_URL) to a postgresql+psycopg:// URL to run the suite
# on Postgres, as the api-postgres CI job does. The database name must contain "test",
# because every table in it is emptied before each test. The schema is rebuilt once per
# session with the real migrations (after dropping the public schema), then each test
# TRUNCATEs the tables. Without an override every test gets a fresh SQLite file.


def _postgres_test_url() -> str | None:
    url = os.environ.get("TEST_DATABASE_URL") or os.environ.get("DATABASE_URL")
    if not url or url.startswith("sqlite"):
        return None
    parsed = make_url(url)
    if not parsed.get_backend_name().startswith("postgresql"):
        raise pytest.UsageError(f"Tests run on SQLite or Postgres, not {parsed.drivername}")
    if "test" not in (parsed.database or ""):
        raise pytest.UsageError(
            f"Refusing to run tests on database {parsed.database!r}: every table is emptied "
            "before each test, so its name must contain 'test'."
        )
    return url


POSTGRES_URL = _postgres_test_url()
ON_POSTGRES = POSTGRES_URL is not None

#: Mark for assertions that only hold on SQLite (file paths, SQLite-only fallbacks).
sqlite_only = pytest.mark.skipif(ON_POSTGRES, reason="SQLite-only assertion")
#: Mark for tests of the Postgres-only paths (SKIP LOCKED claims, pgvector search).
postgres_only = pytest.mark.skipif(not ON_POSTGRES, reason="needs TEST_DATABASE_URL (Postgres)")


@pytest.fixture(scope="session")
def _postgres_schema() -> Iterator[str]:
    assert POSTGRES_URL is not None
    engine = create_engine(POSTGRES_URL)
    with engine.begin() as conn:
        conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        conn.execute(text("CREATE SCHEMA public"))
    command.upgrade(alembic_config(POSTGRES_URL), "head")
    yield POSTGRES_URL
    engine.dispose()


def _truncate_all(url: str) -> None:
    engine = create_engine(url)
    try:
        tables = [t for t in inspect(engine).get_table_names() if t != "alembic_version"]
        with engine.begin() as conn:
            # Fail loudly instead of hanging if a leaked connection still holds a lock.
            conn.execute(text("SET LOCAL lock_timeout = '10s'"))
            if tables:
                names = ", ".join(f'"{t}"' for t in tables)
                conn.execute(text(f"TRUNCATE {names} RESTART IDENTITY CASCADE"))
    finally:
        engine.dispose()


@pytest.fixture
def database_url(request: pytest.FixtureRequest, tmp_path: Path) -> str:
    """A migrated, empty database for this test."""
    if ON_POSTGRES:
        url: str = request.getfixturevalue("_postgres_schema")
        _truncate_all(url)
        return url
    url = f"sqlite:///{(tmp_path / 'test.db').as_posix()}"
    # Build the schema with the real migrations so tests also exercise them.
    command.upgrade(alembic_config(url), "head")
    return url


@pytest.fixture
def settings(tmp_path: Path, database_url: str) -> Settings:
    url = database_url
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

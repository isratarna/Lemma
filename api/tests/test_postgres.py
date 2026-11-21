"""Postgres-only paths: SKIP LOCKED job claims and pgvector search.

Skipped unless the suite runs on Postgres (TEST_DATABASE_URL or DATABASE_URL, see
conftest.py); the api-postgres CI job is where these run.
"""

import threading
import uuid
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select, text

from app.ai.vectors import PgVectorIndex
from app.config import Settings
from app.jobs.queue import HANDLERS, JobContext, claim_next, enqueue, job_handler
from app.models import Job

from . import pdfgen
from .conftest import postgres_only

pytestmark = postgres_only


@pytest.fixture(autouse=True)
def _noop_handler() -> Iterator[None]:
    @job_handler("pg_noop")
    def _noop(ctx: JobContext) -> None:
        return None

    yield
    HANDLERS.pop("pg_noop", None)


@pytest.fixture
def worker_client(make_client: Callable[[Settings], TestClient], settings: Settings) -> TestClient:
    return make_client(settings.model_copy(update={"inline_jobs": False}))


def _enqueue(client: TestClient, n: int) -> list[uuid.UUID]:
    ids = []
    with client.app.state.sessionmaker() as session:
        for i in range(n):
            ids.append(enqueue(session, "pg_noop", {"i": i}).id)
    return ids


def test_running_on_postgres(client: TestClient) -> None:
    assert client.app.state.engine.dialect.name == "postgresql"


def test_claim_skips_a_locked_job(worker_client: TestClient) -> None:
    services = worker_client.app.state.services
    first, second = _enqueue(worker_client, 2)

    # Another worker holds a row lock on the oldest job (mid-claim).
    holder = services.sessionmaker()
    try:
        locked = holder.scalar(select(Job.id).where(Job.id == first).with_for_update())
        assert locked == first
        with ThreadPoolExecutor(1) as pool:
            # Without SKIP LOCKED this would block until the holder commits.
            claimed = pool.submit(claim_next, services, "w2").result(timeout=15)
        assert claimed == second
    finally:
        holder.rollback()
        holder.close()

    assert claim_next(services, "w3") == first
    assert claim_next(services, "w3") is None
    with services.sessionmaker() as session:
        rows = {j.id: (j.status, j.locked_by, j.attempts) for j in session.scalars(select(Job))}
    assert rows == {first: ("running", "w3", 1), second: ("running", "w2", 1)}


def test_concurrent_workers_claim_each_job_once(worker_client: TestClient) -> None:
    services = worker_client.app.state.services
    ids = set(_enqueue(worker_client, 30))
    claimed: list[uuid.UUID] = []
    lock = threading.Lock()

    def work(worker: str) -> None:
        while (job_id := claim_next(services, worker)) is not None:
            with lock:
                claimed.append(job_id)

    with ThreadPoolExecutor(4) as pool:
        for f in [pool.submit(work, f"w{i}") for i in range(4)]:
            f.result(timeout=60)
    assert sorted(claimed) == sorted(ids)


def test_pgvector_index_and_search(client: TestClient, course: dict) -> None:
    services = client.app.state.services
    assert isinstance(services.vectors, PgVectorIndex)

    deck = pdfgen.deck(
        [
            ("Bayes rule", ["posterior equals likelihood times prior over evidence"]),
            ("Poisson process", ["arrivals in disjoint intervals are independent"]),
            ("Markov chains", ["the future depends only on the present state"]),
        ]
    )
    res = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("deck.pdf", deck, "application/pdf")},
        data={"kind": "slides"},
    )
    assert res.status_code == 201, res.text

    with services.sessionmaker() as session:
        filled = session.scalar(text("SELECT count(*) FROM chunks WHERE embedding_vec IS NOT NULL"))
    assert filled == 3

    hits = client.get(f"/courses/{course['id']}/search", params={"q": "Poisson arrivals"}).json()
    assert hits
    assert hits[0]["slide"]["title"] == "Poisson process"

"""Job queue lifecycle: inline and worker modes, failures, retries, leases."""

import uuid
from collections.abc import Callable
from datetime import timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from app.ai.base import SpendCapExceeded
from app.config import Settings
from app.jobs.queue import HANDLERS, JobContext, claim_next, dispatch, enqueue, execute, job_handler
from app.models import Job, User, utcnow
from app.services import Services

from . import pdfgen

calls: dict[str, int] = {}


@pytest.fixture(autouse=True)
def _test_handlers():
    calls.clear()

    @job_handler("test_flaky")
    def flaky(ctx: JobContext) -> None:
        calls[str(ctx.job_id)] = calls.get(str(ctx.job_id), 0) + 1
        ctx.set_progress(0.5)
        if ctx.attempt <= ctx.payload.get("fail_times", 0):
            raise RuntimeError(f"boom on attempt {ctx.attempt}")

    yield
    HANDLERS.pop("test_flaky", None)


def _services(client: TestClient) -> Services:
    return client.app.state.services


def _dev_user_id(client: TestClient, settings: Settings) -> uuid.UUID:
    with client.app.state.sessionmaker() as session:
        user = session.query(User).filter_by(email=settings.dev_user_email).one()
        return user.id


def _enqueue(client: TestClient, settings: Settings, **payload) -> Job:
    with client.app.state.sessionmaker() as session:
        return enqueue(
            session,
            "test_flaky",
            payload,
            max_attempts=3,
            user_id=_dev_user_id(client, settings),
        )


def test_inline_job_succeeds_after_retries(client: TestClient, settings: Settings) -> None:
    job = _enqueue(client, settings, fail_times=2)
    res = client.get(f"/jobs/{job.id}").json()
    assert res["status"] == "queued"
    assert res["attempts"] == 0

    dispatch(_services(client), job.id)

    res = client.get(f"/jobs/{job.id}").json()
    assert set(res) >= {"id", "kind", "status", "progress", "error", "created_at", "finished_at"}
    assert (res["status"], res["attempts"], res["progress"]) == ("done", 3, 1.0)
    assert res["error"] is None
    assert res["finished_at"] is not None
    assert calls[str(job.id)] == 3


def test_inline_job_fails_then_manual_retry(client: TestClient, settings: Settings) -> None:
    job = _enqueue(client, settings, fail_times=99)
    dispatch(_services(client), job.id)
    res = client.get(f"/jobs/{job.id}").json()
    assert (res["status"], res["attempts"]) == ("failed", 3)
    assert res["error"] == "RuntimeError: boom on attempt 3"
    assert res["finished_at"] is not None

    # Retry makes a fresh set of attempts; still failing -> failed again.
    res = client.post(f"/jobs/{job.id}/retry")
    assert res.status_code == 202, res.text
    res = client.get(f"/jobs/{job.id}").json()
    assert (res["status"], res["attempts"]) == ("failed", 3)
    assert calls[str(job.id)] == 6

    # Only failed jobs can be retried.
    ok = _enqueue(client, settings)
    dispatch(_services(client), ok.id)
    assert client.post(f"/jobs/{ok.id}/retry").status_code == 409


def test_worker_mode_backoff_and_lease(
    settings: Settings, make_client: Callable[[Settings], TestClient]
) -> None:
    client = make_client(
        settings.model_copy(update={"inline_jobs": False, "job_retry_base_seconds": 60.0})
    )
    services = _services(client)
    job = _enqueue(client, settings, fail_times=1)
    dispatch(services, job.id)  # not inline: stays queued
    assert client.get(f"/jobs/{job.id}").json()["status"] == "queued"

    assert claim_next(services, "w1") == job.id
    assert claim_next(services, "w2") is None  # already claimed
    running = client.get(f"/jobs/{job.id}").json()
    assert (running["status"], running["attempts"]) == ("running", 1)

    assert execute(services, job.id) is False  # failed, will retry
    res = client.get(f"/jobs/{job.id}").json()
    assert (res["status"], res["error"]) == ("queued", "RuntimeError: boom on attempt 1")
    assert claim_next(services, "w1") is None  # backoff: run_after is in the future

    with services.sessionmaker() as session:
        session.execute(update(Job).where(Job.id == job.id).values(run_after=utcnow()))
        session.commit()
    assert claim_next(services, "w1") == job.id
    # Simulate a crashed worker: an expired lease makes the job claimable again.
    with services.sessionmaker() as session:
        session.execute(
            update(Job).where(Job.id == job.id).values(locked_until=utcnow() - timedelta(seconds=1))
        )
        session.commit()
    assert claim_next(services, "w2") == job.id
    assert execute(services, job.id) is True
    res = client.get(f"/jobs/{job.id}").json()
    assert (res["status"], res["attempts"], res["error"]) == ("done", 3, None)


def test_worker_mode_ingestion_and_failure(
    settings: Settings, make_client: Callable[[Settings], TestClient]
) -> None:
    client = make_client(settings.model_copy(update={"inline_jobs": False}))
    services = _services(client)
    course = client.post("/courses", json={"title": "Probability"}).json()

    def upload() -> dict:
        res = client.post(
            f"/courses/{course['id']}/documents",
            files={"file": ("d.pdf", pdfgen.deck(pdfgen.TOPIC_SLIDES[:2]), "application/pdf")},
            data={"kind": "slides"},
        )
        assert res.status_code == 201
        return res.json()

    def drain() -> None:
        while (job_id := claim_next(services, "worker")) is not None:
            execute(services, job_id)

    good = upload()
    assert client.get(f"/documents/{good['id']}").json()["status"] == "uploaded"
    drain()  # ingests, then the chained topic rebuild
    assert client.get(f"/documents/{good['id']}").json()["status"] == "ready"
    assert client.get(f"/courses/{course['id']}/topics").json()

    bad = upload()
    services.storage.delete(f"documents/{bad['id']}.pdf")
    drain()
    doc = client.get(f"/documents/{bad['id']}").json()
    assert doc["status"] == "failed"
    assert "no such file" in doc["error"].lower() or "FileNotFound" in doc["error"]
    job = client.post(f"/documents/{bad['id']}/ingest").json()
    assert job["status"] == "queued"  # a new job; the failed one stays as history


def test_ingest_endpoint_dedupes_active_job(
    settings: Settings, make_client: Callable[[Settings], TestClient]
) -> None:
    client = make_client(settings.model_copy(update={"inline_jobs": False}))
    course = client.post("/courses", json={"title": "C"}).json()
    doc = client.post(
        f"/courses/{course['id']}/documents",
        files={"file": ("d.pdf", pdfgen.deck(pdfgen.TOPIC_SLIDES[:1]), "application/pdf")},
        data={"kind": "slides"},
    ).json()
    first = client.post(f"/documents/{doc['id']}/ingest").json()
    second = client.post(f"/documents/{doc['id']}/ingest").json()
    assert first["id"] == second["id"]
    assert (first["kind"], first["document_id"]) == ("ingest_document", doc["id"])


def test_unknown_job_kind_is_rejected(client: TestClient) -> None:
    with client.app.state.sessionmaker() as session, pytest.raises(ValueError, match="no handler"):
        enqueue(session, "nope", {})


def test_spend_cap_fails_job_without_retrying(client: TestClient, settings: Settings) -> None:
    @job_handler("test_cap")
    def stop(_ctx: JobContext) -> None:
        calls["cap"] = calls.get("cap", 0) + 1
        raise SpendCapExceeded("cap reached")

    try:
        with client.app.state.sessionmaker() as session:
            job = enqueue(
                session,
                "test_cap",
                {},
                max_attempts=3,
                user_id=_dev_user_id(client, settings),
            )
        dispatch(_services(client), job.id)
        res = client.get(f"/jobs/{job.id}").json()
        assert (res["status"], res["attempts"]) == ("failed", 1)
        assert calls["cap"] == 1
        assert "SpendCapExceeded" in res["error"]
    finally:
        HANDLERS.pop("test_cap", None)

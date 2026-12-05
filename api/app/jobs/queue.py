"""Portable DB-backed job queue.

Lifecycle: ``queued`` -> ``running`` -> ``done`` | (``queued`` again with backoff, while
attempts remain) | ``failed``. A claim increments ``attempts`` and takes a lease
(``locked_until``); a ``running`` job whose lease expired (crashed worker) can be claimed
again.

Claiming is safe with several workers: ``SELECT ... FOR UPDATE SKIP LOCKED`` on Postgres;
on SQLite (single writer at a time) a conditional ``UPDATE ... WHERE status = ...`` whose
rowcount says whether this worker won.

``INLINE_JOBS=true`` (default in dev and tests): ``dispatch`` runs the job in-process,
either as a FastAPI background task (after the response is sent) or immediately; retries
then happen straight away instead of after a backoff.
"""

import logging
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any

from fastapi import BackgroundTasks
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.ai.base import SpendCapExceeded
from app.models import Job, utcnow
from app.services import Services

log = logging.getLogger(__name__)

MAX_ERROR_CHARS = 4000

Handler = Callable[["JobContext"], None]
HANDLERS: dict[str, Handler] = {}


def job_handler(kind: str) -> Callable[[Handler], Handler]:
    def register(fn: Handler) -> Handler:
        HANDLERS[kind] = fn
        return fn

    return register


@dataclass
class JobContext:
    services: Services
    job_id: uuid.UUID
    kind: str
    payload: dict[str, Any]
    attempt: int
    max_attempts: int
    user_id: uuid.UUID | None
    course_id: uuid.UUID | None
    document_id: uuid.UUID | None

    @property
    def is_last_attempt(self) -> bool:
        return self.attempt >= self.max_attempts

    def session(self) -> Session:
        return self.services.sessionmaker()

    def set_progress(self, progress: float) -> None:
        with self.session() as session:
            session.execute(
                update(Job)
                .where(Job.id == self.job_id)
                .values(progress=max(0.0, min(1.0, progress)), updated_at=utcnow())
            )
            session.commit()


# -- enqueue / dispatch ------------------------------------------------------------------


def enqueue(
    session: Session,
    kind: str,
    payload: dict[str, Any] | None = None,
    *,
    max_attempts: int = 3,
    user_id: uuid.UUID | None = None,
    course_id: uuid.UUID | None = None,
    document_id: uuid.UUID | None = None,
    dedupe: tuple[str, ...] = (),
) -> Job:
    """Add a job (committed). With ``dedupe`` (statuses, e.g. ``("queued", "running")``),
    return an existing job of the same kind for the same course/document in one of those
    statuses instead of adding another."""
    if kind not in HANDLERS:
        raise ValueError(f"no handler registered for job kind {kind!r}")
    if dedupe:
        existing = session.scalar(
            select(Job)
            .where(
                Job.kind == kind,
                Job.status.in_(dedupe),
                Job.course_id == course_id,
                Job.document_id == document_id,
            )
            .order_by(Job.created_at)
            .limit(1)
        )
        if existing is not None:
            return existing
    job = Job(
        kind=kind,
        payload=payload or {},
        max_attempts=max_attempts,
        user_id=user_id,
        course_id=course_id,
        document_id=document_id,
    )
    session.add(job)
    session.commit()
    return job


def dispatch(
    services: Services, job_id: uuid.UUID, background: BackgroundTasks | None = None
) -> None:
    """Run the job now if INLINE_JOBS, else leave it for the worker."""
    if not services.settings.inline_jobs:
        return
    if background is not None:
        background.add_task(run_inline, services, job_id)
    else:
        run_inline(services, job_id)


def run_inline(services: Services, job_id: uuid.UUID) -> None:
    """Run one job to completion in this process, retrying immediately on failure."""
    while True:
        if not _claim(services, job_id, worker_id="inline", ignore_run_after=True):
            return
        if execute(services, job_id):
            return


# -- claiming ----------------------------------------------------------------------------


def _claimable(now: datetime, *, ignore_run_after: bool = False) -> Any:
    queued = Job.status == "queued"
    if not ignore_run_after:
        queued = queued & (Job.run_after <= now)
    stale = (Job.status == "running") & (Job.locked_until < now)
    return or_(queued, stale)


def _lease_values(services: Services, worker_id: str, now: datetime) -> dict[str, Any]:
    return {
        "status": "running",
        "locked_by": worker_id,
        "locked_until": now + timedelta(seconds=services.settings.job_lease_seconds),
        "attempts": Job.attempts + 1,
        "started_at": now,
        "updated_at": now,
    }


def _claim(
    services: Services, job_id: uuid.UUID, *, worker_id: str, ignore_run_after: bool = False
) -> bool:
    now = utcnow()
    with services.sessionmaker() as session:
        result = session.execute(
            update(Job)
            .where(Job.id == job_id, _claimable(now, ignore_run_after=ignore_run_after))
            .values(**_lease_values(services, worker_id, now))
            .execution_options(synchronize_session=False)
        )
        session.commit()
        return result.rowcount == 1


def claim_next(services: Services, worker_id: str) -> uuid.UUID | None:
    """Claim the oldest runnable job, or return None."""
    now = utcnow()
    with services.sessionmaker() as session:
        query = select(Job.id).where(_claimable(now)).order_by(Job.created_at).limit(1)
        if session.get_bind().dialect.name == "postgresql":  # pragma: no cover - Postgres only
            job_id = session.scalar(query.with_for_update(skip_locked=True))
            if job_id is None:
                session.rollback()
                return None
            session.execute(
                update(Job)
                .where(Job.id == job_id)
                .values(**_lease_values(services, worker_id, now))
                .execution_options(synchronize_session=False)
            )
            session.commit()
            return job_id
    # SQLite: optimistic claim; a lost race just means trying the next candidate.
    for _ in range(5):
        with services.sessionmaker() as session:
            job_id = session.scalar(
                select(Job.id).where(_claimable(now)).order_by(Job.created_at).limit(1)
            )
        if job_id is None:
            return None
        if _claim(services, job_id, worker_id=worker_id):
            return job_id
    return None


# -- execution ---------------------------------------------------------------------------


def _backoff(services: Services, attempts: int) -> timedelta:
    base = services.settings.job_retry_base_seconds
    return timedelta(seconds=min(base * (2 ** max(0, attempts - 1)), 3600))


def execute(services: Services, job_id: uuid.UUID) -> bool:
    """Run a claimed job's handler. Returns True when the job reached a final state."""
    with services.sessionmaker() as session:
        job = session.get(Job, job_id)
        if job is None:
            return True
        ctx = JobContext(
            services=services,
            job_id=job.id,
            kind=job.kind,
            payload=dict(job.payload or {}),
            attempt=job.attempts,
            max_attempts=job.max_attempts,
            user_id=job.user_id,
            course_id=job.course_id,
            document_id=job.document_id,
        )
    handler = HANDLERS.get(ctx.kind)
    started = time.perf_counter()
    try:
        if handler is None:
            raise LookupError(f"no handler registered for job kind {ctx.kind!r}")
        handler(ctx)
    except Exception as exc:
        error = f"{type(exc).__name__}: {exc}"[:MAX_ERROR_CHARS]
        final = ctx.is_last_attempt or handler is None or isinstance(exc, SpendCapExceeded)
        log.warning(
            "Job %s (%s) attempt %d/%d failed: %s",
            ctx.job_id,
            ctx.kind,
            ctx.attempt,
            ctx.max_attempts,
            error,
            exc_info=final,
        )
        now = utcnow()
        values: dict[str, Any] = {
            "error": error,
            "locked_by": None,
            "locked_until": None,
            "updated_at": now,
        }
        if final:
            values |= {"status": "failed", "finished_at": now}
        else:
            values |= {"status": "queued", "run_after": now + _backoff(services, ctx.attempt)}
        with services.sessionmaker() as session:
            session.execute(update(Job).where(Job.id == ctx.job_id).values(**values))
            session.commit()
        return final

    now = utcnow()
    with services.sessionmaker() as session:
        session.execute(
            update(Job)
            .where(Job.id == ctx.job_id)
            .values(
                status="done",
                progress=1.0,
                error=None,
                locked_by=None,
                locked_until=None,
                finished_at=now,
                updated_at=now,
            )
        )
        session.commit()
    log.info("Job %s (%s) done in %.2fs", ctx.job_id, ctx.kind, time.perf_counter() - started)
    return True


def retry(session: Session, job: Job, max_attempts: int) -> Job:
    """Put a failed job back in the queue with a fresh set of attempts."""
    job.status = "queued"
    job.attempts = 0
    job.max_attempts = max_attempts
    job.progress = 0.0
    job.run_after = utcnow()
    job.finished_at = None
    job.locked_by = None
    job.locked_until = None
    session.commit()
    return job

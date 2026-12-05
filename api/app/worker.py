"""Job worker: ``python -m app.worker`` (from api/).

Polls the ``jobs`` table, claims one runnable job at a time and runs it. Run several workers
for parallelism; claims are safe (SKIP LOCKED on Postgres, conditional UPDATE on SQLite).
Set ``INLINE_JOBS=false`` for the API process so it leaves jobs to the worker.

Options: ``--once`` (drain the queue, then exit), ``--poll SECONDS`` (idle sleep, default 1).
"""

import argparse
import logging
import os
import signal
import socket
import time
import uuid

from app.config import get_settings
from app.db import make_engine, make_sessionmaker
from app.jobs import handlers as _job_handlers  # noqa: F401 - registers handlers
from app.jobs.queue import claim_next, execute
from app.papers.verifying import assert_safe_verifier_sandbox
from app.services import build_services

log = logging.getLogger("app.worker")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.worker")
    parser.add_argument("--once", action="store_true", help="exit when the queue is empty")
    parser.add_argument("--poll", type=float, default=1.0, help="idle poll interval (seconds)")
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    settings = get_settings()
    assert_safe_verifier_sandbox(settings)
    engine = make_engine(settings.database_url)
    services = build_services(settings, engine, make_sessionmaker(engine))
    worker_id = f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
    log.info("Worker %s started (llm=%s)", worker_id, type(services.llm).__name__)

    stopping = False

    def _stop(_sig: int, _frame: object) -> None:
        nonlocal stopping
        stopping = True
        log.info("Stopping after the current job...")

    signal.signal(signal.SIGINT, _stop)
    signal.signal(signal.SIGTERM, _stop)

    try:
        while not stopping:
            job_id = claim_next(services, worker_id)
            if job_id is None:
                if args.once:
                    break
                time.sleep(args.poll)
                continue
            log.info("Running job %s", job_id)
            execute(services, job_id)
    finally:
        engine.dispose()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

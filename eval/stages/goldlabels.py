"""Apply the gold labels file inside a transaction that is always rolled back.

The app stores gold labels as ``manual`` rows, and manual rows override the mapper's rows
everywhere (trends, plan, quizzes). The evaluation must not leave them behind in a course
someone is using, so nothing here is ever committed.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any

from sqlalchemy.orm import Session

from app.papers import labels
from eval.context import EvalContext
from eval.formats import load_labels


@contextmanager
def gold_session(
    ctx: EvalContext, *, apply_labels: bool = True
) -> Iterator[tuple[Session, dict[str, Any] | None]]:
    """A session with the labels file applied (if any, and wanted), rolled back on exit.

    Yields ``(session, import_result)``. Do not call an LLM while it is open: on SQLite
    the open write transaction blocks the usage ledger's writes.
    """
    data = load_labels(ctx.options.labels) if (apply_labels and ctx.options.labels) else None
    with ctx.services.sessionmaker() as session:
        try:
            result = labels.import_labels(session, ctx.course_id, data) if data else None
            session.flush()
            yield session, result
        finally:
            session.rollback()

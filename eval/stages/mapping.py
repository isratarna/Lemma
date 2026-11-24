"""Question -> topic mapping: accuracy and micro/macro F1 against hand labels.

Reuses ``app.papers.eval`` through ``app.papers.labels.course_mapping_eval``: the mapper's
``auto`` rows are scored against the gold (``manual``) rows.
"""

import uuid
from typing import Any

from app.papers import labels
from eval.context import EvalContext
from eval.stages import skipped
from eval.stages.goldlabels import gold_session


def _uuid(value: str) -> Any:
    try:
        return uuid.UUID(value)
    except ValueError:
        return value


def run(ctx: EvalContext) -> dict[str, Any]:
    with gold_session(ctx) as (session, imported):
        result, names = labels.course_mapping_eval(
            session, ctx.course_id, min_confidence=ctx.options.min_confidence
        )
    if result.n_questions == 0:
        return skipped(
            "No hand-labelled questions. Pass --labels FILE (format in eval/README.md), or "
            "label questions in the app."
        )
    data = result.to_dict()
    per_topic = sorted(
        (
            {**t, "name": names.get(_uuid(t["topic_id"]), t["topic_id"])}
            for t in data.pop("per_topic")
        ),
        key=lambda t: (-t["support"], t["name"]),
    )
    source = str(ctx.options.labels) if ctx.options.labels else "manual labels in the database"
    return {
        "status": "ok",
        "labels_source": source,
        "min_confidence": ctx.options.min_confidence,
        "import": imported,
        "per_topic": per_topic,
        **data,
        "note": (
            "n_questions counts hand-labelled leaf questions. PLAN.md's target sample is "
            "about 150; fewer gives wide error bars."
        ),
    }

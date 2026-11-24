"""One module per PLAN.md section 5 metric. Each ``run(ctx)`` returns a JSON-able dict with a
``status`` of ``ok``, ``skipped`` (with a ``reason``) or ``error``."""

from typing import Any


def skipped(reason: str) -> dict[str, Any]:
    return {"status": "skipped", "reason": reason}

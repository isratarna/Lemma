"""$ and seconds per course, from the usage ledger and the jobs table.

The headline is what processing the course cost *before* this evaluation started (the ledger
snapshot the runner takes first); the evaluation's own spend is reported separately.
"""

from typing import Any

from sqlalchemy import case, func, select

from app.models import Job, LLMCall
from eval.context import EvalContext, delta
from eval.metrics import ratio
from eval.stages import skipped


def _by_purpose(ctx: EvalContext) -> dict[str, dict[str, Any]]:
    with ctx.services.sessionmaker() as session:
        rows = session.execute(
            select(
                LLMCall.purpose,
                func.count(LLMCall.id),
                func.coalesce(func.sum(case((LLMCall.cache_hit.is_(True), 1), else_=0)), 0),
                func.coalesce(func.sum(LLMCall.cost_usd), 0.0),
                func.coalesce(func.sum(LLMCall.latency_ms), 0),
            )
            .where(LLMCall.course_id == ctx.course_id)
            .group_by(LLMCall.purpose)
            .order_by(LLMCall.purpose)
        ).all()
    return {
        purpose: {
            "calls": int(calls),
            "cache_hits": int(hits),
            "cost_usd": round(float(cost), 6),
            "model_seconds": round(int(ms) / 1000.0, 2),
        }
        for purpose, calls, hits, cost, ms in rows
    }


def _job_seconds(ctx: EvalContext) -> dict[str, dict[str, float]]:
    out: dict[str, dict[str, float]] = {}
    with ctx.services.sessionmaker() as session:
        rows = session.execute(
            select(Job.kind, Job.started_at, Job.finished_at).where(
                Job.course_id == ctx.course_id, Job.status == "done"
            )
        )
        for kind, started, finished in rows:
            entry = out.setdefault(kind, {"jobs": 0, "seconds": 0.0})
            entry["jobs"] += 1
            if started and finished:
                entry["seconds"] = round(entry["seconds"] + (finished - started).total_seconds(), 3)
    return out


def run(ctx: EvalContext) -> dict[str, Any]:
    now = ctx.ledger()
    # Rows that existed before the run are the course's processing cost.
    before = ctx.shared.get("ledger_before", now)
    jobs = _job_seconds(ctx)
    if before["calls"] == 0 and not jobs:
        return skipped(
            "The usage ledger and job table are empty for this course: nothing was processed "
            "through the app, so there is no cost to report."
        )
    wall = round(sum(v["seconds"] for v in jobs.values()), 2)
    slides = len(ctx.slides())
    return {
        "status": "ok",
        "course_processing": {
            "cost_usd": round(before["cost_usd"], 4),
            "model_calls": int(before["calls"]),
            "input_tokens": int(before["input_tokens"]),
            "output_tokens": int(before["output_tokens"]),
            "model_seconds": round(before["latency_s"], 2),
            "job_wall_seconds": wall,
            "slides": slides,
            "cost_usd_per_100_slides": round(100 * ratio(before["cost_usd"], slides), 4),
            "job_seconds_per_100_slides": round(100 * ratio(wall, slides), 2),
        },
        "jobs": jobs,
        "by_purpose_all_time": _by_purpose(ctx),
        "evaluation_itself": {k: round(v, 4) for k, v in delta(now, before).items()},
        "note": (
            "Calls answered from the result cache are recorded at cost 0, so a course that was "
            "re-processed shows less than its first-time cost. Free and local models also cost 0."
        ),
    }

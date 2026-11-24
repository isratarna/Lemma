"""Topic-prediction backtest, rolling mode: for each paper, predict its topics from the
earlier papers only, and score the top-k against what the paper really asked."""

from typing import Any

from app.papers import trends as paper_trends
from eval.context import EvalContext
from eval.stages import skipped
from eval.stages.goldlabels import gold_session


def _backtest(session: Any, ctx: EvalContext, k: int) -> dict[str, Any] | None:
    data = paper_trends.load(session, ctx.course_id)
    result = paper_trends.backtest(data, k=k, mode="rolling")
    if not result.folds:
        return None
    papers = {str(p.document_id): p for p in data.papers}
    names = data.topic_names
    return {
        "k": result.k,
        "mode": result.mode,
        "papers_used": len(data.papers),
        "skipped_papers": [f"{s['filename']} ({s['reason']})" for s in data.skipped],
        "folds": [
            {
                "paper": papers[f.held_out_paper_id].filename,
                "year": f.sitting[0],
                "train_papers": f.train_papers,
                "predicted": [names.get(t, t) for t in f.predicted],
                "actual": [names.get(t, t) for t in f.actual],
                "hits": f.hits,
                "precision": round(f.precision, 4),
                "recall": round(f.recall, 4),
                "baseline_precision": round(f.baseline_precision, 4),
                "random_precision": round(f.random_precision, 4),
            }
            for f in result.folds
        ],
        "mean_precision": round(result.mean_precision, 4),
        "mean_recall": round(result.mean_recall, 4),
        "baseline_mean_precision": round(result.baseline_mean_precision, 4),
        "baseline_mean_recall": round(result.baseline_mean_recall, 4),
        "random_mean_precision": round(result.random_mean_precision, 4),
    }


def run(ctx: EvalContext) -> dict[str, Any]:
    k = ctx.options.backtest_k
    variants: dict[str, dict[str, Any] | None] = {}
    if ctx.options.labels:
        with gold_session(ctx) as (session, _):
            variants["with gold labels"] = _backtest(session, ctx, k)
    with gold_session(ctx, apply_labels=False) as (session, _):
        variants["with the stored mapping"] = _backtest(session, ctx, k)
    usable = {name: v for name, v in variants.items() if v}
    if not usable:
        return skipped(
            "Needs at least two past papers with a known year and mapped questions "
            "(rolling mode trains on earlier papers only)."
        )
    return {
        "status": "ok",
        "headline": next(iter(usable)),
        "variants": usable,
        "note": (
            "Baseline = the k topics that appeared in most earlier papers. Random = chance. "
            "The prediction is only worth reporting if it beats both."
        ),
    }

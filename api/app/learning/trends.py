"""Past-paper analytics: which topics come up, how much they are worth, and what is likely next.

Input is one ``PaperQuestion`` per (sub)question, already mapped to topics. A question tagged
with several topics splits its marks equally between them.

Per topic, over the papers given:

* ``frequency``: share of papers that contain the topic at all.
* ``marks_share``: share of all marks (pooled over every paper).
* ``trend_score``: recency-weighted mean of the topic's per-paper share of marks. A paper's
  weight halves every ``half_life_sittings`` exam sittings back from the latest one. This is
  the best single estimate of "what share of the next paper is this topic", so it is the
  ``exam_weight`` the planner and triage want (see ``TrendReport.exam_weights``).
* ``trend_slope`` / ``direction``: least-squares slope of the per-paper share against sitting
  order (needs 3+ sittings), labelled rising / steady / falling.
* ``last_seen`` and ``sittings_since_seen``.
* ``predict_score``: recency-weighted probability that the topic appears in the next paper,
  smoothed with a Beta(0.5, 0.5) prior so one appearance is not read as certainty.

Sittings: papers are ordered by ``(year, term)``. ``term`` is any integer that orders sittings
within a year (0 if there is one per year). Papers from the same sitting (paper 1 and paper 2)
share an age.

``backtest_topic_prediction`` evaluates ``predict_score`` by holding out one paper at a time and
scoring its top-k predicted topics against the topics actually on that paper (precision@k and
recall@k), next to a plain "most frequent topics" baseline and the random-guess expectation.
"""

from __future__ import annotations

import math
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field, replace
from enum import StrEnum
from typing import Literal

Sitting = tuple[int, int]
"""(year, term)."""


class TrendDirection(StrEnum):
    RISING = "rising"
    STEADY = "steady"
    FALLING = "falling"


@dataclass(frozen=True, slots=True)
class PaperQuestion:
    paper_id: str
    year: int
    topic_ids: tuple[str, ...]
    marks: float
    term: int = 0
    question_id: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "topic_ids", tuple(dict.fromkeys(self.topic_ids)))
        if not math.isfinite(self.marks) or self.marks < 0:
            raise ValueError(f"marks must be a non-negative number, got {self.marks!r}")

    @property
    def sitting(self) -> Sitting:
        return (self.year, self.term)


@dataclass(frozen=True, slots=True)
class TopicTrend:
    topic_id: str
    rank: int
    papers_with_topic: int
    frequency: float
    total_marks: float
    marks_share: float
    trend_score: float
    trend_slope: float
    direction: TrendDirection
    last_seen: Sitting | None
    sittings_since_seen: int | None
    predict_score: float


@dataclass(frozen=True, slots=True)
class TrendReport:
    topics: tuple[TopicTrend, ...]
    """Sorted by ``predict_score`` (best first); ``rank`` is 1-based."""
    n_papers: int
    n_sittings: int
    total_marks: float
    unmapped_marks_share: float
    half_life_sittings: float

    def by_id(self) -> dict[str, TopicTrend]:
        return {t.topic_id: t for t in self.topics}

    def top(self, k: int) -> list[str]:
        return [t.topic_id for t in self.topics[:k]]

    def exam_weights(self, *, normalise: bool = True) -> dict[str, float]:
        """``trend_score`` per topic, optionally rescaled to sum to 1 over mapped topics."""
        raw = {t.topic_id: t.trend_score for t in self.topics}
        total = sum(raw.values())
        if not normalise or total <= 0:
            return raw
        return {k: v / total for k, v in raw.items()}


@dataclass(slots=True)
class _Paper:
    paper_id: str
    sitting: Sitting
    index: int = 0
    total: float = 0.0
    topic_marks: dict[str, float] = field(default_factory=dict)

    def share(self, topic_id: str) -> float:
        return self.topic_marks.get(topic_id, 0.0) / self.total if self.total > 0 else 0.0


def _build_papers(questions: Iterable[PaperQuestion]) -> list[_Paper]:
    papers: dict[str, _Paper] = {}
    for q in questions:
        paper = papers.get(q.paper_id)
        if paper is None:
            paper = papers[q.paper_id] = _Paper(q.paper_id, q.sitting)
        elif paper.sitting != q.sitting:
            raise ValueError(f"paper {q.paper_id!r} has questions from two sittings")
        paper.total += q.marks
        for topic in q.topic_ids:
            paper.topic_marks[topic] = paper.topic_marks.get(topic, 0.0) + q.marks / len(
                q.topic_ids
            )
    sittings = sorted({p.sitting for p in papers.values()})
    index = {s: i for i, s in enumerate(sittings)}
    for p in papers.values():
        p.index = index[p.sitting]
    return sorted(papers.values(), key=lambda p: (p.sitting, p.paper_id))


def _slope(xs: Sequence[float], ys: Sequence[float]) -> float:
    n = len(xs)
    mx, my = sum(xs) / n, sum(ys) / n
    sxx = sum((x - mx) ** 2 for x in xs)
    if sxx == 0:
        return 0.0
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys, strict=True)) / sxx


def _compute(
    papers: Sequence[_Paper],
    ages: dict[str, float],
    *,
    half_life: float,
    universe: Iterable[str] = (),
    steady_band: float,
    presence_prior: tuple[float, float],
) -> TrendReport:
    topics = sorted({t for p in papers for t in p.topic_marks} | set(universe))
    weights = {p.paper_id: 0.5 ** (ages[p.paper_id] / half_life) for p in papers}
    w_total = sum(weights.values())
    grand_total = sum(p.total for p in papers)
    mapped_total = sum(sum(p.topic_marks.values()) for p in papers)
    n_sittings = len({p.sitting for p in papers})
    latest_index = max((p.index for p in papers), default=0)
    a, b = presence_prior

    # Least-squares slope over sittings: average shares of papers in the same sitting first.
    by_sitting: dict[int, list[_Paper]] = {}
    for p in papers:
        by_sitting.setdefault(p.index, []).append(p)
    sitting_order = sorted(by_sitting)

    rows: list[TopicTrend] = []
    for topic in topics:
        present = [p for p in papers if topic in p.topic_marks]
        total_marks = sum(p.topic_marks.get(topic, 0.0) for p in papers)
        weighted_share = (
            sum(weights[p.paper_id] * p.share(topic) for p in papers) / w_total if w_total else 0.0
        )
        weighted_presence = sum(weights[p.paper_id] for p in present)
        predict = (weighted_presence + a) / (w_total + a + b)
        slope = 0.0
        if n_sittings >= 3:
            ys = [
                sum(p.share(topic) for p in by_sitting[i]) / len(by_sitting[i])
                for i in sitting_order
            ]
            slope = _slope([float(i) for i in sitting_order], ys)
        if slope > steady_band:
            direction = TrendDirection.RISING
        elif slope < -steady_band:
            direction = TrendDirection.FALLING
        else:
            direction = TrendDirection.STEADY
        last = max(present, key=lambda p: p.index, default=None)
        rows.append(
            TopicTrend(
                topic_id=topic,
                rank=0,
                papers_with_topic=len(present),
                frequency=len(present) / len(papers) if papers else 0.0,
                total_marks=total_marks,
                marks_share=total_marks / grand_total if grand_total else 0.0,
                trend_score=weighted_share,
                trend_slope=slope,
                direction=direction,
                last_seen=None if last is None else last.sitting,
                sittings_since_seen=None if last is None else latest_index - last.index,
                predict_score=predict,
            )
        )
    rows.sort(key=lambda r: (-r.predict_score, -r.trend_score, -r.total_marks, r.topic_id))
    ranked = tuple(replace(r, rank=i) for i, r in enumerate(rows, start=1))
    return TrendReport(
        topics=ranked,
        n_papers=len(papers),
        n_sittings=n_sittings,
        total_marks=grand_total,
        unmapped_marks_share=1.0 - mapped_total / grand_total if grand_total else 0.0,
        half_life_sittings=half_life,
    )


def analyse_trends(
    questions: Iterable[PaperQuestion],
    *,
    half_life_sittings: float = 3.0,
    topics: Iterable[str] = (),
    steady_band: float = 0.01,
    presence_prior: tuple[float, float] = (0.5, 0.5),
) -> TrendReport:
    """Per-topic trend statistics over a set of past papers.

    ``topics`` adds topics that never appeared (they get zero frequency and a small prior
    ``predict_score``). ``steady_band`` is the slope (share of marks per sitting) inside which a
    topic counts as steady.
    """
    if half_life_sittings <= 0:
        raise ValueError("half_life_sittings must be positive")
    papers = _build_papers(questions)
    latest = max((p.index for p in papers), default=0)
    ages = {p.paper_id: float(latest - p.index) for p in papers}
    return _compute(
        papers,
        ages,
        half_life=half_life_sittings,
        universe=topics,
        steady_band=steady_band,
        presence_prior=presence_prior,
    )


# --------------------------------------------------------------------------------------------
# Backtest
# --------------------------------------------------------------------------------------------

BacktestMode = Literal["leave_one_out", "rolling"]


@dataclass(frozen=True, slots=True)
class BacktestFold:
    held_out_paper_id: str
    sitting: Sitting
    train_papers: int
    predicted: tuple[str, ...]
    actual: tuple[str, ...]
    hits: int
    precision: float
    recall: float
    baseline_predicted: tuple[str, ...]
    baseline_precision: float
    baseline_recall: float
    random_precision: float


@dataclass(frozen=True, slots=True)
class BacktestResult:
    k: int
    mode: BacktestMode
    folds: tuple[BacktestFold, ...]
    mean_precision: float
    mean_recall: float
    baseline_mean_precision: float
    baseline_mean_recall: float
    random_mean_precision: float


def _pr(predicted: Sequence[str], actual: set[str]) -> tuple[int, float, float]:
    hits = sum(1 for t in predicted if t in actual)
    precision = hits / len(predicted) if predicted else 0.0
    recall = hits / len(actual) if actual else 0.0
    return hits, precision, recall


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def backtest_topic_prediction(
    questions: Iterable[PaperQuestion],
    *,
    k: int = 5,
    mode: BacktestMode = "leave_one_out",
    half_life_sittings: float = 3.0,
    min_train_papers: int = 1,
) -> BacktestResult:
    """Hold out each paper in turn and score the top-``k`` predicted topics against it.

    ``leave_one_out`` trains on every other paper, weighting each by its distance in sittings
    from the held-out one. ``rolling`` trains only on earlier sittings (the honest "predict the
    next exam" setting; early papers with fewer than ``min_train_papers`` behind them are
    skipped). Papers without any topic are skipped. The baseline ranks topics by how many
    training papers they appear in.
    """
    if k < 1:
        raise ValueError("k must be >= 1")
    if mode not in ("leave_one_out", "rolling"):
        raise ValueError(f"unknown mode {mode!r}")
    papers = _build_papers(questions)
    folds: list[BacktestFold] = []
    for held in papers:
        actual = set(held.topic_marks)
        if not actual:
            continue
        if mode == "leave_one_out":
            train = [p for p in papers if p.paper_id != held.paper_id]
        else:
            train = [p for p in papers if p.index < held.index]
        if len(train) < max(min_train_papers, 1):
            continue
        ages = {p.paper_id: float(abs(held.index - p.index)) for p in train}
        report = _compute(
            train,
            ages,
            half_life=half_life_sittings,
            steady_band=0.01,
            presence_prior=(0.5, 0.5),
        )
        predicted = tuple(report.top(k))
        hits, precision, recall = _pr(predicted, actual)

        counts: dict[str, tuple[int, float]] = {}
        for p in train:
            for t, m in p.topic_marks.items():
                n, total = counts.get(t, (0, 0.0))
                counts[t] = (n + 1, total + m)
        baseline = tuple(
            t for t, _ in sorted(counts.items(), key=lambda kv: (-kv[1][0], -kv[1][1], kv[0]))
        )[:k]
        _, b_precision, b_recall = _pr(baseline, actual)
        universe = {t.topic_id for t in report.topics}
        random_precision = len(actual & universe) / len(universe) if universe else 0.0
        folds.append(
            BacktestFold(
                held_out_paper_id=held.paper_id,
                sitting=held.sitting,
                train_papers=len(train),
                predicted=predicted,
                actual=tuple(sorted(actual)),
                hits=hits,
                precision=precision,
                recall=recall,
                baseline_predicted=baseline,
                baseline_precision=b_precision,
                baseline_recall=b_recall,
                random_precision=random_precision,
            )
        )
    return BacktestResult(
        k=k,
        mode=mode,
        folds=tuple(folds),
        mean_precision=_mean([f.precision for f in folds]),
        mean_recall=_mean([f.recall for f in folds]),
        baseline_mean_precision=_mean([f.baseline_precision for f in folds]),
        baseline_mean_recall=_mean([f.baseline_recall for f in folds]),
        random_mean_precision=_mean([f.random_precision for f in folds]),
    )

import pytest

from app.learning.trends import (
    PaperQuestion,
    TrendDirection,
    analyse_trends,
    backtest_topic_prediction,
)


def q(paper: str, year: int, topics: tuple[str, ...], marks: float, term: int = 0) -> PaperQuestion:
    return PaperQuestion(paper_id=paper, year=year, topic_ids=topics, marks=marks, term=term)


def synthetic() -> list[PaperQuestion]:
    """Six yearly papers of 100 marks.

    core: every paper, 40 marks. rising: absent, then 10/20/30 in the last three years.
    falling: 30/20/10 in the first three years, then gone. rare: once, in 2019.
    filler: the rest of each paper.
    """
    out: list[PaperQuestion] = []
    rising = {2022: 10, 2023: 20, 2024: 30}
    falling = {2019: 30, 2020: 20, 2021: 10}
    for year in range(2019, 2025):
        pid = f"P{year}"
        out.append(q(pid, year, ("core",), 40))
        used = 40
        if year in rising:
            out.append(q(pid, year, ("rising",), rising[year]))
            used += rising[year]
        if year in falling:
            out.append(q(pid, year, ("falling",), falling[year]))
            used += falling[year]
        if year == 2019:
            out.append(q(pid, year, ("rare",), 5))
            used += 5
        out.append(q(pid, year, ("filler",), 100 - used))
    return out


def test_trend_ranking_on_synthetic_dataset() -> None:
    report = analyse_trends(synthetic())
    stats = report.by_id()
    assert report.n_papers == 6
    assert report.n_sittings == 6
    assert report.total_marks == pytest.approx(600)
    assert report.top(1) == ["core"]
    assert [t.rank for t in report.topics] == list(range(1, len(report.topics) + 1))

    core, rising, falling, rare = (stats[t] for t in ("core", "rising", "falling", "rare"))
    assert core.frequency == 1.0
    assert core.marks_share == pytest.approx(240 / 600)
    assert core.trend_score == pytest.approx(0.4)
    assert core.direction == TrendDirection.STEADY

    assert rising.frequency == pytest.approx(0.5)
    assert falling.frequency == pytest.approx(0.5)
    assert rising.marks_share == pytest.approx(falling.marks_share)  # same total marks...
    assert rising.trend_score > falling.trend_score  # ...but recency favours the rising one
    assert rising.predict_score > falling.predict_score
    assert rising.rank < falling.rank
    assert rising.direction == TrendDirection.RISING
    assert falling.direction == TrendDirection.FALLING
    assert rising.trend_slope > 0 > falling.trend_slope

    assert rising.last_seen == (2024, 0)
    assert rising.sittings_since_seen == 0
    assert falling.last_seen == (2021, 0)
    assert falling.sittings_since_seen == 3
    assert rare.papers_with_topic == 1
    assert rare.rank > falling.rank


def test_exam_weights_sum_to_one() -> None:
    weights = analyse_trends(synthetic()).exam_weights()
    assert sum(weights.values()) == pytest.approx(1.0)
    assert max(weights, key=weights.__getitem__) == "core"


def test_multi_topic_questions_split_marks_and_unmapped_marks() -> None:
    report = analyse_trends(
        [
            q("A", 2024, ("x", "y"), 10),
            q("A", 2024, ("x",), 10),
            q("A", 2024, (), 5),  # not mapped to a topic yet
        ]
    )
    stats = report.by_id()
    assert stats["x"].total_marks == pytest.approx(15)
    assert stats["y"].total_marks == pytest.approx(5)
    assert report.unmapped_marks_share == pytest.approx(5 / 25)


def test_unseen_topics_and_terms() -> None:
    questions = [
        q("Jan", 2024, ("a",), 10, term=1),
        q("May", 2024, ("b",), 10, term=2),
        q("Dec", 2023, ("a",), 10, term=3),
    ]
    report = analyse_trends(questions, topics=["never"])
    stats = report.by_id()
    assert stats["b"].sittings_since_seen == 0  # May 2024 is the latest sitting
    assert stats["a"].last_seen == (2024, 1)
    assert stats["never"].papers_with_topic == 0
    assert stats["never"].last_seen is None
    assert 0 < stats["never"].predict_score < stats["a"].predict_score


def test_validation() -> None:
    with pytest.raises(ValueError, match="two sittings"):
        analyse_trends([q("A", 2023, ("x",), 1), q("A", 2024, ("x",), 1)])
    with pytest.raises(ValueError, match="marks"):
        q("A", 2023, ("x",), -1)
    with pytest.raises(ValueError, match="half_life"):
        analyse_trends([], half_life_sittings=0)
    empty = analyse_trends([])
    assert empty.topics == ()
    assert empty.n_papers == 0


def toy() -> list[PaperQuestion]:
    # P1: A, B   P2: A, C   P3: A, B   P4: A, B   (A always worth more)
    papers = {1: ("A", "B"), 2: ("A", "C"), 3: ("A", "B"), 4: ("A", "B")}
    out = []
    for i, (big, small) in papers.items():
        out.append(q(f"P{i}", 2019 + i, (big,), 10))
        out.append(q(f"P{i}", 2019 + i, (small,), 5))
    return out


def test_backtest_rolling_toy_case() -> None:
    result = backtest_topic_prediction(toy(), k=2, mode="rolling")
    folds = {f.held_out_paper_id: f for f in result.folds}
    assert set(folds) == {"P2", "P3", "P4"}  # P1 has no history

    # P2, trained on P1 only: predicts A, B; actual A, C.
    assert folds["P2"].predicted == ("A", "B")
    assert (folds["P2"].precision, folds["P2"].recall) == (0.5, 0.5)
    # P3, trained on P1-P2: C (seen last sitting) beats B (seen two sittings ago).
    assert folds["P3"].predicted == ("A", "C")
    assert (folds["P3"].precision, folds["P3"].recall) == (0.5, 0.5)
    # Baseline ranks by count, then marks, then id: A, then B and C tie, B wins on id.
    assert folds["P3"].baseline_predicted == ("A", "B")
    assert folds["P3"].baseline_precision == 1.0
    # P4, trained on P1-P3: A, B both seen twice or more and recently.
    assert folds["P4"].predicted == ("A", "B")
    assert (folds["P4"].precision, folds["P4"].recall) == (1.0, 1.0)

    assert result.mean_precision == pytest.approx(2 / 3)
    assert result.mean_recall == pytest.approx(2 / 3)
    assert result.baseline_mean_precision == pytest.approx((0.5 + 1 + 1) / 3)
    assert result.random_mean_precision == pytest.approx((1 / 2 + 2 / 3 + 2 / 3) / 3)


def test_backtest_leave_one_out() -> None:
    result = backtest_topic_prediction(toy(), k=2)
    assert result.mode == "leave_one_out"
    assert len(result.folds) == 4
    for fold in result.folds:
        assert fold.train_papers == 3
        assert 0 <= fold.precision <= 1
        assert 0 <= fold.recall <= 1
    # P2's C only exists in P2, so it can never be predicted when P2 is held out.
    p2 = next(f for f in result.folds if f.held_out_paper_id == "P2")
    assert "C" not in p2.predicted
    assert p2.recall == 0.5


def test_backtest_perfectly_predictable() -> None:
    questions = [q(f"P{y}", y, (t,), 10) for y in range(2018, 2024) for t in ("x", "y", "z")]
    result = backtest_topic_prediction(questions, k=3)
    assert result.mean_precision == 1.0
    assert result.mean_recall == 1.0


def test_backtest_validation() -> None:
    with pytest.raises(ValueError, match="k must be"):
        backtest_topic_prediction(toy(), k=0)
    with pytest.raises(ValueError, match="mode"):
        backtest_topic_prediction(toy(), mode="future")  # type: ignore[arg-type]
    assert backtest_topic_prediction([]).folds == ()

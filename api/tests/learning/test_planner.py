import itertools
import json
from datetime import date, timedelta

import pytest

from app.learning.planner import (
    BlockKind,
    PlannerConfig,
    PlanTopic,
    StudyPlan,
    build_plan,
)

TODAY = date(2026, 5, 4)  # a Monday


def topics() -> list[PlanTopic]:
    return [
        PlanTopic("eigen", exam_weight=0.30, mastery=0.20, hours_to_learn=6, name="Eigenvalues"),
        PlanTopic(
            "svd", exam_weight=0.20, mastery=0.10, hours_to_learn=4, prerequisites=("eigen",)
        ),
        PlanTopic("det", exam_weight=0.10, mastery=0.85, hours_to_learn=2),
        PlanTopic("lu", exam_weight=0.15, mastery=0.40, hours_to_learn=3),
        PlanTopic("misc", exam_weight=0.05, mastery=0.30, hours_to_learn=2),
    ]


def plan(days: int = 7, hours: float = 3, **kw: object) -> StudyPlan:
    args: dict[str, object] = {
        "today": TODAY,
        "exam_date": TODAY + timedelta(days=days),
        "hours_per_day": hours,
        "topics": topics(),
    }
    args.update(kw)
    return build_plan(**args)  # type: ignore[arg-type]


def learn_blocks(p: StudyPlan) -> list:
    return [b for b in p.blocks if b.kind == BlockKind.LEARN]


def test_never_exceeds_daily_hours() -> None:
    overrides = {TODAY + timedelta(days=2): 0.5, TODAY + timedelta(days=3): 0}
    p = plan(hours=2.5, day_overrides=overrides, reviews_due={TODAY: 200})
    for day in p.days:
        assert day.planned_minutes <= day.capacity_minutes
        assert all(b.minutes > 0 for b in day.blocks)
    assert p.days[2].capacity_minutes == 30
    assert p.days[3].blocks == ()


def test_high_weight_low_mastery_first() -> None:
    p = plan()
    first = learn_blocks(p)[0]
    assert first.topic_id == "eigen"
    assert first.date == TODAY
    assert "worth about 30% of the exam. you know about 20% of it now" in first.reason.lower()
    # det is nearly mastered and cheap: it should come after the weak, heavy topics.
    order = list(dict.fromkeys(b.topic_id for b in learn_blocks(p)))
    assert order.index("det") > order.index("lu")


def test_respects_prerequisites() -> None:
    cfg = PlannerConfig()
    p = plan()
    mastery = {t.topic_id: t.mastery for t in topics()}
    for block in p.blocks:
        if block.kind == BlockKind.LEARN and block.topic_id == "svd":
            assert mastery["eigen"] >= cfg.prerequisite_threshold
        if block.kind == BlockKind.LEARN and block.mastery_after is not None:
            mastery[block.topic_id] = block.mastery_after  # type: ignore[index]
    assert any(b.topic_id == "svd" for b in learn_blocks(p))


def test_prerequisite_inherits_dependant_value() -> None:
    # The prerequisite is worth nothing by itself but unlocks the heaviest topic.
    items = [
        PlanTopic("base", exam_weight=0.0, mastery=0.1, hours_to_learn=2),
        PlanTopic("big", exam_weight=0.6, mastery=0.1, hours_to_learn=5, prerequisites=("base",)),
        PlanTopic("small", exam_weight=0.1, mastery=0.1, hours_to_learn=3),
    ]
    p = build_plan(today=TODAY, exam_date=TODAY + timedelta(days=5), hours_per_day=2, topics=items)
    first = learn_blocks(p)[0]
    assert first.topic_id == "base"
    assert first.unlocks == "big"
    assert first.reason.startswith("Learn this before big")
    assert p.projected_mastery["big"] > 0.5


def test_unknown_prerequisites_ignored_and_cycles_rejected() -> None:
    ok = [PlanTopic("a", 0.5, 0.2, 2, prerequisites=("not-in-course", "a"))]
    assert build_plan(today=TODAY, exam_date=TODAY + timedelta(days=2), hours_per_day=1, topics=ok)
    cyc = [PlanTopic("a", 0.5, 0.2, 2, prerequisites=("b",)), PlanTopic("b", 0.5, 0.2, 2, ("a",))]
    with pytest.raises(ValueError, match="cycle"):
        build_plan(today=TODAY, exam_date=TODAY + timedelta(days=2), hours_per_day=1, topics=cyc)


def test_includes_reviews() -> None:
    due = {TODAY - timedelta(days=3): 4, TODAY: 6, TODAY + timedelta(days=2): 10}
    p = plan(reviews_due=due)
    reviews = [b for b in p.blocks if b.kind == BlockKind.REVIEW]
    assert reviews[0].date == TODAY
    assert reviews[0].review_cards == 10  # overdue cards roll into today
    assert reviews[0].topic == "review"
    assert reviews[0].topic_id is None
    assert "10 mistake cards to go over again" in reviews[0].reason
    assert {b.date for b in reviews} == {TODAY, TODAY + timedelta(days=2)}
    assert sum(b.review_cards for b in reviews) == 20
    assert p.unscheduled_reviews == 0
    # Reviews come first in the day.
    assert p.days[0].blocks[0].kind == BlockKind.REVIEW


def test_review_backlog_carries_over_and_is_capped() -> None:
    cfg = PlannerConfig()
    p = plan(hours=1, reviews_due={TODAY: 300}, days=3)
    first = p.days[0].blocks[0]
    assert first.kind == BlockKind.REVIEW
    assert first.minutes <= max(cfg.review_slot_minutes, 60 * cfg.max_review_fraction)
    assert "carried over" in first.reason
    assert p.days[1].blocks[0].kind == BlockKind.REVIEW
    assert p.unscheduled_reviews > 0
    assert any("did not fit" in n for n in p.notes)


def test_interleaving_and_spacing() -> None:
    p = plan(days=8)
    for day in p.days:
        learns = [b for b in day.blocks if b.kind == BlockKind.LEARN]
        for a, b in itertools.pairwise(learns):
            assert a.topic_id != b.topic_id
    assert len({b.topic_id for b in p.days[0].blocks}) >= 2
    revisits = [b for b in p.blocks if b.kind == BlockKind.REVISIT]
    assert any(b.topic_id == "eigen" and b.date == TODAY + timedelta(days=1) for b in revisits)
    assert any(b.topic_id == "eigen" and b.date == TODAY + timedelta(days=3) for b in revisits)
    assert all("Quick recap" in b.reason for b in revisits)


def test_last_day_is_light_review() -> None:
    p = plan(days=5, hours=4, reviews_due={TODAY + timedelta(days=4): 8})
    last = p.days[-1]
    assert last.is_light_day
    assert last.capacity_minutes == 120
    kinds = {b.kind for b in last.blocks}
    assert BlockKind.LEARN not in kinds
    assert BlockKind.LIGHT_REVIEW in kinds
    assert BlockKind.REVIEW in kinds
    assert not any(d.is_light_day for d in p.days[:-1])


def test_exam_tomorrow() -> None:
    p = plan(days=1, hours=3)
    assert len(p.days) == 1
    assert not p.days[0].is_light_day  # one day left: use it fully
    assert p.days[0].planned_minutes == 180
    assert learn_blocks(p)[0].topic_id == "eigen"


def test_exam_today_and_past() -> None:
    p = plan(days=0)
    assert p.days == ()
    assert p.blocks == []
    assert any("exam is today" in n for n in p.notes)
    assert p.projected_mastery == p.initial_mastery
    with pytest.raises(ValueError, match="past"):
        plan(days=-1)


def test_zero_hours() -> None:
    p = plan(hours=0, reviews_due={TODAY: 5})
    assert all(d.blocks == () for d in p.days)
    assert any("No study time" in n for n in p.notes)
    assert p.unscheduled_reviews == 5
    assert p.expected_score_after == pytest.approx(p.expected_score_before)


def test_more_time_than_needed() -> None:
    cfg = PlannerConfig()
    p = plan(days=30, hours=8)
    assert p.unused_minutes > 0
    assert all(m >= cfg.mastery_target - 1e-9 for m in p.projected_mastery.values())
    assert p.topics_not_covered == ()
    assert any("more time than you need" in n for n in p.notes)


def test_not_enough_time_reports_uncovered_topics() -> None:
    p = plan(days=1, hours=1)
    assert p.topics_not_covered
    assert any("Not enough time" in n for n in p.notes)


def test_score_improves_and_reasons_are_explainable() -> None:
    p = plan()
    assert p.expected_score_after > p.expected_score_before
    for block in p.blocks:
        assert block.reason
        if block.kind == BlockKind.LEARN:
            assert "% of the exam" in block.reason
            assert block.mastery_after is not None
            assert block.mastery_before is not None
            assert block.mastery_after > block.mastery_before
            assert block.expected_gain > 0


def test_deterministic_and_order_independent() -> None:
    a = plan()
    b = plan(topics=list(reversed(topics())))
    assert a == b
    assert a.to_dict() == plan().to_dict()


def test_to_dict_is_json() -> None:
    data = json.loads(json.dumps(plan(reviews_due={TODAY: 3}).to_dict()))
    assert data["days"][0]["blocks"][0]["topic"] == "review"
    assert data["exam_date"] == (TODAY + timedelta(days=7)).isoformat()


def test_validation() -> None:
    with pytest.raises(ValueError, match="exam_weight"):
        PlanTopic("x", exam_weight=1.5, mastery=0.1, hours_to_learn=1)
    with pytest.raises(ValueError, match="hours_to_learn"):
        PlanTopic("x", exam_weight=0.5, mastery=0.1, hours_to_learn=0)
    with pytest.raises(ValueError, match="unique"):
        plan(topics=[*topics(), topics()[0]])
    with pytest.raises(ValueError, match="hours"):
        plan(hours=-1)

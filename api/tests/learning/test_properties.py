"""Property-based tests (hypothesis) for invariants that must hold on any input."""

from datetime import date, timedelta

from hypothesis import given, settings
from hypothesis import strategies as st

from app.learning.bkt import BKTParams, update
from app.learning.planner import BlockKind, PlannerConfig, PlanTopic, build_plan
from app.learning.triage import TriageItem, triage

prob = st.floats(min_value=0.01, max_value=0.99, allow_nan=False)
params = st.builds(
    BKTParams,
    p_init=prob,
    p_learn=prob,
    p_slip=st.floats(min_value=0.01, max_value=0.45),
    p_guess=st.floats(min_value=0.01, max_value=0.45),
)


@given(params, st.floats(0, 1), st.floats(0, 1), st.floats(0, 1))
def test_bkt_update_bounded_and_monotone_in_credit(
    p: BKTParams, prior: float, c1: float, c2: float
) -> None:
    lo, hi = sorted((c1, c2))
    a, b = update(prior, lo, p), update(prior, hi, p)
    assert 0.0 <= a <= 1.0
    assert 0.0 <= b <= 1.0
    assert a <= b + 1e-12
    # A correct answer never lowers mastery (slip + guess < 1), and nothing leaves [0, 1].
    assert update(prior, True, p) >= prior - 1e-12


@st.composite
def topic_sets(draw: st.DrawFn) -> list[PlanTopic]:
    n = draw(st.integers(min_value=0, max_value=7))
    out: list[PlanTopic] = []
    for i in range(n):
        earlier = [t.topic_id for t in out]
        prereqs = draw(st.lists(st.sampled_from(earlier), max_size=2)) if earlier else []
        out.append(
            PlanTopic(
                topic_id=f"t{i}",
                exam_weight=draw(st.floats(0, 0.4)),
                mastery=draw(st.floats(0, 1)),
                hours_to_learn=draw(st.floats(0.25, 12)),
                prerequisites=tuple(prereqs),
            )
        )
    return out


@settings(max_examples=60, deadline=None)
@given(
    topic_sets(),
    st.integers(min_value=0, max_value=10),
    st.floats(min_value=0, max_value=10),
    st.dictionaries(st.integers(-3, 10), st.integers(0, 80), max_size=5),
    st.dictionaries(st.integers(0, 9), st.floats(0, 12), max_size=3),
)
def test_planner_invariants(
    topics: list[PlanTopic],
    days: int,
    hours: float,
    due: dict[int, int],
    overrides: dict[int, float],
) -> None:
    today = date(2026, 6, 1)
    cfg = PlannerConfig()
    plan = build_plan(
        today=today,
        exam_date=today + timedelta(days=days),
        hours_per_day=hours,
        topics=topics,
        reviews_due={today + timedelta(days=k): v for k, v in due.items()},
        day_overrides={today + timedelta(days=k): v for k, v in overrides.items()},
    )
    assert len(plan.days) == days
    mastery = {t.topic_id: t.mastery for t in topics}
    prereqs = {t.topic_id: [p for p in t.prerequisites if p != t.topic_id] for t in topics}
    for day in plan.days:
        assert 0 <= day.planned_minutes <= day.capacity_minutes
        for block in day.blocks:
            assert block.minutes > 0
            assert block.reason
            if block.kind == BlockKind.LEARN:
                tid = block.topic_id
                assert tid is not None
                assert all(mastery[p] >= cfg.prerequisite_threshold for p in prereqs[tid])
                assert block.mastery_after is not None
                mastery[tid] = block.mastery_after
    assert plan.expected_score_after >= plan.expected_score_before - 1e-9
    total_due = sum(v for k, v in due.items() if k < days)
    assert sum(b.review_cards for b in plan.blocks) + plan.unscheduled_reviews == total_due


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.builds(
            TriageItem,
            item_id=st.text("abcdef", min_size=1, max_size=4),
            exam_weight=st.floats(0, 0.5),
            mastery=st.floats(0, 1),
            hours_to_learn=st.floats(0.1, 10),
        ),
        max_size=12,
    ),
    st.floats(0, 30),
)
def test_triage_never_exceeds_budget(items: list[TriageItem], hours: float) -> None:
    result = triage(items, hours_total=hours)
    assert result.used_minutes <= result.budget_minutes
    assert sum(e.minutes_allocated for e in result.entries) == result.used_minutes
    above = [e.above_cutoff for e in result.entries]
    assert above == sorted(above, reverse=True)  # the line is a single cut
    rates = [e.marks_per_hour for e in result.entries]
    assert rates == sorted(rates, reverse=True)

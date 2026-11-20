import json
import math
from datetime import UTC, date, datetime, timedelta, timezone

import pytest

from app.learning.srs import (
    DEFAULT_FSRS_WEIGHTS,
    CardPhase,
    CardState,
    CaughtMistake,
    FSRSConfig,
    FSRSScheduler,
    Grade,
    MistakeCard,
    MistakeSource,
    due_counts_by_day,
    mistake_card_id,
    mistake_to_card,
)

T0 = datetime(2026, 3, 1, 9, 0, tzinfo=UTC)
W = DEFAULT_FSRS_WEIGHTS


def no_steps() -> FSRSScheduler:
    return FSRSScheduler(FSRSConfig(learning_steps=(), relearning_steps=()))


def test_default_weights_are_fsrs6() -> None:
    assert len(W) == 21
    assert W[:4] == pytest.approx((0.212, 1.2931, 2.3065, 8.2956))


def test_first_good_matches_reference_formulas() -> None:
    out = no_steps().review(CardState.new(T0), Grade.GOOD, T0)
    # S0(Good) = w2; D0(G) = w4 - e^(w5 * (G - 1)) + 1; interval at R = 0.9 equals S.
    assert out.state.stability == pytest.approx(W[2])
    assert out.state.difficulty == pytest.approx(W[4] - math.exp(W[5] * 2) + 1)
    assert out.interval == timedelta(days=round(W[2]))
    assert out.state.phase == CardPhase.REVIEW


def test_second_good_matches_reference_formulas() -> None:
    sched = no_steps()
    first = sched.review(CardState.new(T0), Grade.GOOD, T0).state
    s, d = first.stability, first.difficulty
    assert s is not None
    assert d is not None
    elapsed = (first.due - T0).days
    decay = -W[20]
    factor = 0.9 ** (1 / decay) - 1
    r = (1 + factor * elapsed / s) ** decay
    s_next = s * (1 + math.exp(W[8]) * (11 - d) * s ** (-W[9]) * (math.exp((1 - r) * W[10]) - 1))
    d0_easy = W[4] - math.exp(W[5] * 3) + 1
    d_next = W[7] * d0_easy + (1 - W[7]) * d  # Good: no difficulty delta, mean reversion only

    out = sched.review(first, Grade.GOOD, first.due)
    assert out.retrievability_before == pytest.approx(r)
    assert out.state.stability == pytest.approx(s_next)
    assert out.state.difficulty == pytest.approx(d_next)
    assert out.interval == timedelta(days=round(s_next))
    assert round(s_next) == 11  # FSRS-6 default weights: 2 days, then 11 days


def test_intervals_grow_with_good_and_reset_with_again() -> None:
    sched = FSRSScheduler()  # default learning steps: 1 min, 10 min
    state = CardState.new(T0)
    now = T0
    intervals = []
    for _ in range(6):
        out = sched.review(state, Grade.GOOD, now)
        intervals.append(out.interval)
        state, now = out.state, out.state.due
    assert intervals[0] == timedelta(minutes=10)
    assert state.phase == CardPhase.REVIEW
    assert intervals == sorted(intervals)
    assert len(set(intervals)) == len(intervals)  # strictly increasing
    assert intervals[-1] > timedelta(days=30)

    stability_before = state.stability
    lapse = sched.review(state, Grade.AGAIN, now)
    assert lapse.state.phase == CardPhase.RELEARNING
    assert lapse.interval == timedelta(minutes=10)
    assert lapse.state.lapses == 1
    assert lapse.state.reps == 7
    assert lapse.state.stability is not None
    assert stability_before is not None
    assert lapse.state.stability < stability_before
    after = sched.review(lapse.state, Grade.GOOD, lapse.state.due)
    assert after.state.phase == CardPhase.REVIEW
    assert after.interval < intervals[-1]


def test_preview_orders_buttons() -> None:
    sched = no_steps()
    state = sched.review(CardState.new(T0), Grade.GOOD, T0).state
    preview = sched.preview(state, state.due)
    ivals = [preview[g].interval for g in (Grade.AGAIN, Grade.HARD, Grade.GOOD, Grade.EASY)]
    assert ivals == sorted(ivals)
    assert ivals[0] < ivals[-1]


def test_deterministic() -> None:
    sched = FSRSScheduler()
    grades = [Grade.GOOD, Grade.GOOD, Grade.HARD, Grade.AGAIN, Grade.GOOD, Grade.EASY]

    def run() -> CardState:
        state, now = CardState.new(T0), T0
        for g in grades:
            state = sched.review(state, g, now).state
            now = state.due
        return state

    assert run() == run()


def test_state_json_roundtrip() -> None:
    sched = FSRSScheduler()
    state = sched.review(CardState.new(T0), Grade.EASY, T0).state
    text = state.to_json()
    data = json.loads(text)
    assert data["v"] == 1
    assert data["phase"] == "review"
    assert CardState.from_json(text) == state
    assert CardState.from_dict(CardState.new(T0).to_dict()) == CardState.new(T0)


def test_review_log_dict_is_json() -> None:
    out = FSRSScheduler().review(CardState.new(T0), Grade.GOOD, T0)
    row = json.loads(json.dumps(out.log_dict()))
    assert row["grade"] == 3
    assert row["interval_seconds"] == 600


def test_config_roundtrip() -> None:
    cfg = FSRSConfig(desired_retention=0.85, learning_steps=(timedelta(minutes=5),))
    assert FSRSConfig.from_dict(json.loads(json.dumps(cfg.to_dict()))) == cfg


def test_timezones() -> None:
    with pytest.raises(ValueError, match="timezone-aware"):
        CardState.new(datetime(2026, 1, 1))
    dhaka = timezone(timedelta(hours=6))
    state = CardState.new(datetime(2026, 1, 1, 15, 0, tzinfo=dhaka))
    assert state.due == datetime(2026, 1, 1, 9, 0, tzinfo=UTC)
    out = FSRSScheduler().review(state, Grade.GOOD, datetime(2026, 1, 1, 15, 0, tzinfo=dhaka))
    assert out.state.due.tzinfo == UTC


def test_not_after_caps_due_date() -> None:
    sched = no_steps()
    state = sched.review(CardState.new(T0), Grade.EASY, T0).state
    exam = state.due + timedelta(days=1)
    out = sched.review(state, Grade.EASY, state.due, not_after=exam)
    assert out.state.due == exam


def test_retrievability() -> None:
    sched = no_steps()
    assert sched.retrievability(CardState.new(T0), T0) == 0
    state = sched.review(CardState.new(T0), Grade.GOOD, T0).state
    assert sched.retrievability(state, state.due) == pytest.approx(0.9, abs=0.02)
    assert sched.retrievability(state, state.due + timedelta(days=30)) < 0.9


def test_due_counts_by_day() -> None:
    states = [
        CardState.new(datetime(2026, 2, 20, tzinfo=UTC)),  # overdue: counted on start
        CardState.new(datetime(2026, 3, 1, 23, tzinfo=UTC)),
        CardState.new(datetime(2026, 3, 3, 8, tzinfo=UTC)),
        CardState.new(datetime(2026, 3, 3, 9, tzinfo=UTC)),
        CardState.new(datetime(2026, 3, 9, tzinfo=UTC)),  # on/after end: excluded
    ]
    counts = due_counts_by_day(states, date(2026, 3, 1), date(2026, 3, 9))
    assert counts == {date(2026, 3, 1): 2, date(2026, 3, 3): 2}
    plus6 = timezone(timedelta(hours=6))
    local = due_counts_by_day(states[1:2], date(2026, 3, 1), date(2026, 3, 9), plus6)
    assert local == {date(2026, 3, 2): 1}


def mistake(**kw: object) -> CaughtMistake:
    base: dict[str, object] = {
        "source": MistakeSource.NOTE_CHECKER,
        "prompt": "Determinant of a 2x2 matrix [[a, b], [c, d]]",
        "correction": "ad - bc",
        "caught_at": T0,
        "topic_id": "linalg",
        "student_answer": "ab - cd",
        "explanation": "Multiply the diagonals, then subtract.",
        "document_id": "doc1",
        "page": 12,
    }
    base.update(kw)
    return CaughtMistake(**base)  # type: ignore[arg-type]


def test_mistake_becomes_new_due_card() -> None:
    card = mistake_to_card(mistake())
    assert card.state.is_new
    assert card.state.is_due(T0)
    assert card.state.phase == CardPhase.LEARNING
    assert "You wrote: ab - cd" in card.front
    assert card.back.startswith("ad - bc")
    assert "slide 12" in card.back
    assert card.tags == ("mistake", "note_checker")
    assert card.card_id.startswith("mb_")
    delayed = mistake_to_card(mistake(), first_due_delay=timedelta(hours=1))
    assert not delayed.state.is_due(T0)


def test_mistake_card_id_dedupes() -> None:
    a = mistake_card_id(mistake())
    assert a == mistake_card_id(mistake(prompt="  determinant of a 2x2   matrix [[a, b], [c, d]] "))
    later = mistake(caught_at=T0 + timedelta(days=3), source=MistakeSource.QUIZ)
    assert a == mistake_card_id(later)
    assert a != mistake_card_id(mistake(correction="a*d - b*c, the area scale factor"))


def test_mistake_card_roundtrip_and_review() -> None:
    card = mistake_to_card(mistake(), tags=["week3"])
    restored = MistakeCard.from_dict(json.loads(json.dumps(card.to_dict())))
    assert restored == card
    reviewed = card.with_state(FSRSScheduler().review(card.state, Grade.AGAIN, T0).state)
    assert reviewed.state.reps == 1
    assert reviewed.card_id == card.card_id


def test_mistake_needs_content() -> None:
    with pytest.raises(ValueError, match="prompt"):
        mistake_to_card(mistake(correction="  "))

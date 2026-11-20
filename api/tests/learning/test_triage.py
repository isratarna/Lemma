import json

import pytest

from app.learning.triage import TriageItem, slide_items, triage


def items() -> list[TriageItem]:
    return [
        TriageItem("eigen", exam_weight=0.30, mastery=0.20, hours_to_learn=6),
        TriageItem("lu", exam_weight=0.20, mastery=0.50, hours_to_learn=4),
        TriageItem("misc", exam_weight=0.05, mastery=0.10, hours_to_learn=3),
        TriageItem("det", exam_weight=0.10, mastery=0.90, hours_to_learn=2),  # already strong
    ]


def test_ranked_by_marks_per_hour_with_cutoff() -> None:
    result = triage(items(), hours_total=4, days=3)
    rates = [e.marks_per_hour for e in result.entries]
    assert rates == sorted(rates, reverse=True)
    assert [e.item.item_id for e in result.entries] == ["eigen", "lu", "misc"]
    assert [i.item_id for i in result.already_strong] == ["det"]

    eigen, lu, misc = result.entries
    assert eigen.above_cutoff
    assert eigen.minutes_allocated == eigen.minutes_needed
    assert lu.partial  # straddles the line
    assert lu.minutes_allocated == 240 - eigen.minutes_needed
    assert not misc.above_cutoff
    assert misc.minutes_allocated == 0
    assert "Below the line" in misc.reason
    assert result.cutoff_rank == 2
    assert result.used_minutes == result.budget_minutes == 240
    assert result.minutes_per_day == 80
    assert result.gain_below_cutoff > 0
    assert [e.cumulative_minutes for e in result.entries] == sorted(
        e.cumulative_minutes for e in result.entries
    )


def test_everything_fits() -> None:
    result = triage(items(), hours_total=40)
    assert all(e.above_cutoff and not e.partial for e in result.entries)
    assert result.cutoff_rank == len(result.entries)
    assert result.gain_below_cutoff == pytest.approx(0)
    assert any("Everything fits" in n for n in result.notes)


def test_zero_hours_and_exam_today() -> None:
    result = triage(items(), hours_total=0, days=0)
    assert result.cutoff_rank == 0
    assert not any(e.above_cutoff for e in result.entries)
    assert result.expected_gain == 0
    assert result.minutes_per_day is None
    assert any("exam is today" in n for n in result.notes)


def test_tiny_remainder_is_not_a_partial_block() -> None:
    result = triage(items(), hours_total=0.1)  # 6 minutes < min_minutes
    assert result.cutoff_rank == 0


def test_slide_items_split_topic_weight() -> None:
    topics = items()[:2]
    slides = {"eigen": ["s1", "s2", "s3"], "lu": ["s4"]}
    out = slide_items(topics, slides, slide_weights={"s1": 2.0}, slide_labels={"s1": "Slide 1"})
    by_id = {i.item_id: i for i in out}
    assert set(by_id) == {"s1", "s2", "s3", "s4"}
    assert sum(by_id[s].exam_weight for s in ("s1", "s2", "s3")) == pytest.approx(0.30)
    assert by_id["s1"].exam_weight == pytest.approx(2 * by_id["s2"].exam_weight)
    assert by_id["s1"].kind == "slide"
    assert by_id["s1"].topic_id == "eigen"
    assert by_id["s1"].label == "Slide 1"
    assert by_id["s2"].hours_to_learn == pytest.approx(2)

    ranked = triage(out, hours_total=2)
    assert ranked.entries[0].item.item_id == "s1"  # heavier slide, same time


def test_slide_items_keeps_topics_without_slides() -> None:
    out = slide_items(items()[:1], {})
    assert out == items()[:1]


def test_to_dict_is_json_and_validation() -> None:
    data = json.loads(json.dumps(triage(items(), hours_total=3, days=2).to_dict()))
    assert data["entries"][0]["item_id"] == "eigen"
    with pytest.raises(ValueError, match="hours_total"):
        triage(items(), hours_total=-1)
    with pytest.raises(ValueError, match="mastery"):
        TriageItem("x", exam_weight=0.1, mastery=2, hours_to_learn=1)

"""Triage mode: "my exam is in N days and I have H hours, what should I study?".

Each topic (or slide) is costed as the time needed to lift it from current mastery to
``target_mastery`` (default 80%, "good enough to score"), and valued as the expected marks that
time gains, ``exam_weight x (mastery_after - mastery)``. Items are ranked by marks per hour, and
the cumulative time is compared with the budget: everything above the cut-off line fits, the
item that straddles the line gets the remaining minutes (if that is at least ``min_minutes``),
and everything below the line is what the student is consciously skipping. This is the greedy
solution to the fractional knapsack.

``slide_items`` turns topics into per-slide items, spreading each topic's weight and study time
over its slides (optionally with per-slide relative weights, e.g. how often a slide's content is
examined), so the ranked list can point at actual slides.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, replace
from typing import Any, Literal

from app.learning.gain import hours_to_reach, mastery_after, time_constant

ItemKind = Literal["topic", "slide"]


@dataclass(frozen=True, slots=True)
class TriageItem:
    item_id: str
    exam_weight: float
    """Share of the paper's marks, 0..1."""
    mastery: float
    hours_to_learn: float
    """Hours from scratch to ~90% mastery (see ``gain.LEARN_TARGET``)."""
    kind: ItemKind = "topic"
    topic_id: str | None = None
    label: str | None = None

    def __post_init__(self) -> None:
        for attr in ("exam_weight", "mastery"):
            value = getattr(self, attr)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{attr} of {self.item_id!r} must be in [0, 1], got {value!r}")
        time_constant(self.hours_to_learn)


@dataclass(frozen=True, slots=True)
class TriageEntry:
    rank: int
    item: TriageItem
    minutes_needed: int
    """Minutes to reach the target mastery."""
    minutes_allocated: int
    """Minutes that fit in the budget (0 below the line; less than needed if it straddles)."""
    expected_gain: float
    """Marks gained (fraction of the paper) if the needed minutes are spent."""
    marks_per_hour: float
    mastery_after: float
    cumulative_minutes: int
    above_cutoff: bool
    reason: str

    @property
    def partial(self) -> bool:
        return 0 < self.minutes_allocated < self.minutes_needed

    def to_dict(self) -> dict[str, Any]:
        return {
            "rank": self.rank,
            "item_id": self.item.item_id,
            "kind": self.item.kind,
            "topic_id": self.item.topic_id,
            "label": self.item.label or self.item.item_id,
            "exam_weight": self.item.exam_weight,
            "mastery": self.item.mastery,
            "minutes_needed": self.minutes_needed,
            "minutes_allocated": self.minutes_allocated,
            "expected_gain": self.expected_gain,
            "marks_per_hour": self.marks_per_hour,
            "mastery_after": self.mastery_after,
            "cumulative_minutes": self.cumulative_minutes,
            "above_cutoff": self.above_cutoff,
            "partial": self.partial,
            "reason": self.reason,
        }


@dataclass(frozen=True, slots=True)
class TriageResult:
    entries: tuple[TriageEntry, ...]
    """Ranked by marks per hour; entries with ``above_cutoff`` come first."""
    already_strong: tuple[TriageItem, ...]
    """Items already at the target mastery, or worth no marks: nothing to gain from them."""
    budget_minutes: int
    used_minutes: int
    cutoff_rank: int
    """Rank of the last entry above the line (0 if none fits): draw the line after it."""
    expected_gain: float
    """Marks expected from the allocated minutes (fraction of the paper)."""
    gain_below_cutoff: float
    """Marks left on the table by the items below the line."""
    days: int | None
    minutes_per_day: int | None
    notes: tuple[str, ...]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entries": [e.to_dict() for e in self.entries],
            "already_strong": [i.item_id for i in self.already_strong],
            "budget_minutes": self.budget_minutes,
            "used_minutes": self.used_minutes,
            "cutoff_rank": self.cutoff_rank,
            "expected_gain": self.expected_gain,
            "gain_below_cutoff": self.gain_below_cutoff,
            "days": self.days,
            "minutes_per_day": self.minutes_per_day,
            "notes": list(self.notes),
        }


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _round_up(minutes: float, step: int) -> int:
    return max(step, step * math.ceil(minutes / step - 1e-9))


_Costed = tuple[float, str, TriageItem, int, float, float]
"""(marks per hour, item_id, item, minutes needed, gain, mastery after)."""


def _cost(
    items: Sequence[TriageItem], target: float, min_minutes: int, step: int
) -> tuple[list[_Costed], list[TriageItem]]:
    costed: list[_Costed] = []
    strong: list[TriageItem] = []
    for item in items:
        if item.mastery >= target or item.exam_weight <= 0:
            strong.append(item)
            continue
        tau = time_constant(item.hours_to_learn)
        minutes = _round_up(max(hours_to_reach(item.mastery, target, tau) * 60, min_minutes), step)
        m1 = mastery_after(item.mastery, minutes / 60, tau)
        gain = item.exam_weight * (m1 - item.mastery)
        costed.append((gain / (minutes / 60), item.item_id, item, minutes, gain, m1))
    costed.sort(key=lambda r: (-r[0], r[1]))
    return costed, sorted(strong, key=lambda i: i.item_id)


def _reason(item: TriageItem, minutes: int, alloc: int, m1: float, rate: float) -> str:
    label = item.label or item.item_id
    reason = (
        f"{label}: worth ~{_pct(item.exam_weight)} of marks, mastery {_pct(item.mastery)}. "
        f"About {minutes} min should lift it to {_pct(m1)}, "
        f"~{rate * 100:.1f} marks per 100 per hour."
    )
    if 0 < alloc < minutes:
        reason += f" Only {alloc} min fit before the exam."
    elif alloc == 0:
        reason += " Below the line: skip unless time frees up."
    return reason


def triage(
    items: Sequence[TriageItem],
    *,
    hours_total: float,
    days: int | None = None,
    target_mastery: float = 0.8,
    min_minutes: int = 10,
    granularity_minutes: int = 5,
) -> TriageResult:
    """Rank items by marks per hour and mark where ``hours_total`` runs out.

    ``days`` (until the exam) only affects ``minutes_per_day`` and the notes.
    """
    if not math.isfinite(hours_total) or hours_total < 0:
        raise ValueError("hours_total must be a non-negative number")
    if not 0 < target_mastery < 1:
        raise ValueError("target_mastery must be in (0, 1)")
    if days is not None and days < 0:
        raise ValueError("days must be >= 0")
    budget = round(hours_total * 60)
    costed, strong = _cost(items, target_mastery, min_minutes, granularity_minutes)

    entries: list[TriageEntry] = []
    cumulative = used = cutoff = 0
    total_gain = left = 0.0
    for rank, (rate, _id, item, minutes, gain, m1) in enumerate(costed, start=1):
        remaining = budget - used
        alloc = minutes if minutes <= remaining else (remaining if remaining >= min_minutes else 0)
        tau = time_constant(item.hours_to_learn)
        got = item.exam_weight * (mastery_after(item.mastery, alloc / 60, tau) - item.mastery)
        if alloc == minutes:
            got = gain
        elif alloc == 0:
            got = 0.0
        used += alloc
        cumulative += minutes
        total_gain += got
        left += gain - got
        if alloc > 0:
            cutoff = rank
        entries.append(
            TriageEntry(
                rank,
                item,
                minutes,
                alloc,
                gain,
                rate,
                m1,
                cumulative,
                alloc > 0,
                _reason(item, minutes, alloc, m1, rate),
            )
        )

    notes: list[str] = []
    if days == 0:
        notes.append("The exam is today: start at the top and stop when you have to leave.")
    if budget == 0:
        notes.append("No study time given, so everything is below the line.")
    elif entries and cutoff == len(entries) and not entries[-1].partial:
        notes.append(
            f"Everything fits, with about {budget - used} min to spare: "
            "use it for practice questions."
        )
    return TriageResult(
        entries=tuple(entries),
        already_strong=tuple(strong),
        budget_minutes=budget,
        used_minutes=used,
        cutoff_rank=cutoff,
        expected_gain=total_gain,
        gain_below_cutoff=left,
        days=days,
        minutes_per_day=budget // days if days else None,
        notes=tuple(notes),
    )


def slide_items(
    topics: Sequence[TriageItem],
    slides_by_topic: Mapping[str, Sequence[str]],
    *,
    slide_weights: Mapping[str, float] | None = None,
    slide_labels: Mapping[str, str] | None = None,
) -> list[TriageItem]:
    """Split topic items into per-slide items.

    A slide's exam weight is its topic's weight times its share of the topic's slide weights
    (equal by default), and its study time is the same share of the topic's time, so every slide
    of a topic has the topic's marks-per-hour unless ``slide_weights`` says otherwise. A slide
    listed under several topics gets one item per topic. Topics without slides are kept as
    topic items.
    """
    rel = slide_weights or {}
    labels = slide_labels or {}
    out: list[TriageItem] = []
    for topic in topics:
        slides = list(dict.fromkeys(slides_by_topic.get(topic.item_id, ())))
        if not slides:
            out.append(topic)
            continue
        w = [max(float(rel.get(s, 1.0)), 0.0) for s in slides]
        total = sum(w) or float(len(slides))
        if not sum(w):
            w = [1.0] * len(slides)
        hours_each = topic.hours_to_learn / len(slides)
        for slide, share in zip(slides, w, strict=True):
            out.append(
                replace(
                    topic,
                    item_id=slide,
                    exam_weight=topic.exam_weight * share / total,
                    hours_to_learn=hours_each,
                    kind="slide",
                    topic_id=topic.item_id,
                    label=labels.get(slide, slide),
                )
            )
    return out

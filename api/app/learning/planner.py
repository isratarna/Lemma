"""Day-by-day study planner: time budget x topic weight x weakness, up to exam day.

Deterministic greedy allocation (see ``gain.py`` for the gain model). Each day, in order:

1. **SRS reviews** due that day (overdue ones roll forward), sized from the card count and
   capped at the daily review slot (``review_slot_minutes``, or ``max_review_fraction`` of the
   day if that is larger). Cards that do not fit carry over to the next day.
2. **Spaced recaps** (``revisit``): a short block on a topic 1, 3 and 7 days after it was first
   studied, capped at ``max_revisit_fraction`` of the day.
3. **Learning blocks** of ``block_minutes``: repeatedly give the next block to the topic with the
   highest expected marks per hour, ``exam_weight x (1 - mastery) x learnability``, then update
   that topic's projected mastery (diminishing returns). Rules on top:

   * prerequisites: a topic is only studied once each prerequisite reaches
     ``prerequisite_threshold`` projected mastery. A blocked topic lends its value to the
     prerequisites it is waiting on, so they get scheduled first ("prerequisite for X");
   * interleaving: never the same topic twice in a row while another topic is worth studying,
     and at most ``max_blocks_per_topic_per_day`` blocks of a topic per day unless nothing else
     is left;
   * a topic stops getting time once its projected mastery reaches ``mastery_target``; leftover
     time is reported as free, not filled with busywork.

The last day before the exam (when the plan has 2+ days) is a **light day**: a fraction of the
usual time, SRS reviews, recaps and short reviews of the highest-weight topics, no new material.
The exam day itself is not planned. Every block carries a human-readable ``reason``.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from enum import StrEnum
from typing import Any

from app.learning.gain import block_gain, mastery_after, time_constant

_EPS = 1e-12


class BlockKind(StrEnum):
    LEARN = "learn"
    REVISIT = "revisit"
    REVIEW = "review"
    LIGHT_REVIEW = "light_review"


@dataclass(frozen=True, slots=True)
class PlanTopic:
    topic_id: str
    exam_weight: float
    """Expected share of the paper's marks, 0..1 (``TrendReport.exam_weights()``)."""
    mastery: float
    """Current P(known), 0..1 (BKT ``p_known``)."""
    hours_to_learn: float
    """Estimated hours from scratch to ~90% mastery (``gain.LEARN_TARGET``)."""
    prerequisites: tuple[str, ...] = ()
    name: str | None = None

    def __post_init__(self) -> None:
        object.__setattr__(self, "prerequisites", tuple(self.prerequisites))
        for attr in ("exam_weight", "mastery"):
            value = getattr(self, attr)
            if not math.isfinite(value) or not 0.0 <= value <= 1.0:
                raise ValueError(f"{attr} of {self.topic_id!r} must be in [0, 1], got {value!r}")
        time_constant(self.hours_to_learn)  # validates > 0

    @property
    def label(self) -> str:
        return self.name or self.topic_id


@dataclass(frozen=True, slots=True)
class PlannerConfig:
    block_minutes: int = 45
    min_block_minutes: int = 15
    review_slot_minutes: int = 20
    seconds_per_review: int = 30
    max_review_fraction: float = 0.4
    revisit_offsets_days: tuple[int, ...] = (1, 3, 7)
    revisit_minutes: int = 15
    max_revisit_fraction: float = 0.3
    max_blocks_per_topic_per_day: int = 2
    mastery_target: float = 0.95
    prerequisite_threshold: float = 0.6
    light_last_day: bool = True
    light_day_fraction: float = 0.5
    light_review_topics: int = 3

    def __post_init__(self) -> None:
        if self.block_minutes < self.min_block_minutes or self.min_block_minutes < 1:
            raise ValueError("need 1 <= min_block_minutes <= block_minutes")
        if not 0 < self.prerequisite_threshold < self.mastery_target < 1:
            raise ValueError("need 0 < prerequisite_threshold < mastery_target < 1")


@dataclass(frozen=True, slots=True)
class PlanBlock:
    date: date
    kind: BlockKind
    topic_id: str | None
    """``None`` for SRS review blocks (see ``topic``)."""
    minutes: int
    reason: str
    mastery_before: float | None = None
    mastery_after: float | None = None
    expected_gain: float = 0.0
    """Expected marks gained, as a fraction of the paper."""
    unlocks: str | None = None
    """Set when the block is scheduled mainly because it is a prerequisite of this topic."""
    review_cards: int = 0

    @property
    def topic(self) -> str:
        return self.topic_id if self.topic_id is not None else "review"

    def to_dict(self) -> dict[str, Any]:
        return {
            "date": self.date.isoformat(),
            "kind": self.kind.value,
            "topic": self.topic,
            "topic_id": self.topic_id,
            "minutes": self.minutes,
            "reason": self.reason,
            "mastery_before": self.mastery_before,
            "mastery_after": self.mastery_after,
            "expected_gain": self.expected_gain,
            "unlocks": self.unlocks,
            "review_cards": self.review_cards,
        }


@dataclass(frozen=True, slots=True)
class DayPlan:
    date: date
    capacity_minutes: int
    is_light_day: bool
    blocks: tuple[PlanBlock, ...]

    @property
    def planned_minutes(self) -> int:
        return sum(b.minutes for b in self.blocks)

    @property
    def free_minutes(self) -> int:
        return self.capacity_minutes - self.planned_minutes


@dataclass(frozen=True, slots=True)
class StudyPlan:
    today: date
    exam_date: date
    days: tuple[DayPlan, ...]
    initial_mastery: dict[str, float]
    projected_mastery: dict[str, float]
    expected_score_before: float
    """sum(exam_weight x mastery): rough expected share of marks before the plan."""
    expected_score_after: float
    unused_minutes: int
    unscheduled_reviews: int
    topics_not_covered: tuple[str, ...]
    """Topics with exam weight that got no learning time and are below the mastery target."""
    notes: tuple[str, ...]

    @property
    def blocks(self) -> list[PlanBlock]:
        return [b for d in self.days for b in d.blocks]

    def to_dict(self) -> dict[str, Any]:
        return {
            "today": self.today.isoformat(),
            "exam_date": self.exam_date.isoformat(),
            "days": [
                {
                    "date": d.date.isoformat(),
                    "capacity_minutes": d.capacity_minutes,
                    "planned_minutes": d.planned_minutes,
                    "is_light_day": d.is_light_day,
                    "blocks": [b.to_dict() for b in d.blocks],
                }
                for d in self.days
            ],
            "initial_mastery": dict(self.initial_mastery),
            "projected_mastery": dict(self.projected_mastery),
            "expected_score_before": self.expected_score_before,
            "expected_score_after": self.expected_score_after,
            "unused_minutes": self.unused_minutes,
            "unscheduled_reviews": self.unscheduled_reviews,
            "topics_not_covered": list(self.topics_not_covered),
            "notes": list(self.notes),
        }


def _pct(x: float) -> str:
    return f"{round(x * 100)}%"


def _days_ago(n: int) -> str:
    return "yesterday" if n == 1 else f"{n} days ago"


@dataclass(slots=True)
class _Draft:
    kind: BlockKind
    topic_id: str | None
    minutes: int
    reason: str = ""
    mastery_before: float | None = None
    mastery_after: float | None = None
    expected_gain: float = 0.0
    unlocks: str | None = None
    review_cards: int = 0

    def freeze(self, day: date) -> PlanBlock:
        return PlanBlock(
            date=day,
            kind=self.kind,
            topic_id=self.topic_id,
            minutes=self.minutes,
            reason=self.reason,
            mastery_before=self.mastery_before,
            mastery_after=self.mastery_after,
            expected_gain=self.expected_gain,
            unlocks=self.unlocks,
            review_cards=self.review_cards,
        )


@dataclass(frozen=True, slots=True)
class _Candidate:
    score: float
    topic_id: str
    unlocks: str | None


@dataclass(slots=True)
class _DayState:
    day: date
    remaining: int
    drafts: list[_Draft] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)

    def add(self, draft: _Draft) -> None:
        self.drafts.append(draft)
        self.remaining -= draft.minutes


def _check_acyclic(prereqs: Mapping[str, tuple[str, ...]]) -> None:
    state: dict[str, int] = {}  # 1 = visiting, 2 = done

    def visit(node: str, path: list[str]) -> None:
        if state.get(node) == 2:
            return
        if state.get(node) == 1:
            cycle = [*path[path.index(node) :], node]
            raise ValueError("prerequisite cycle: " + " -> ".join(cycle))
        state[node] = 1
        for p in prereqs[node]:
            visit(p, [*path, node])
        state[node] = 2

    for node in sorted(prereqs):
        visit(node, [])


class _Planner:
    def __init__(self, topics: Sequence[PlanTopic], config: PlannerConfig, days: list[date]):
        self.cfg = config
        self.days = days
        self.day_set = set(days)
        self.topics = {t.topic_id: t for t in topics}
        if len(self.topics) != len(topics):
            raise ValueError("topic_ids must be unique")
        self.order = sorted(self.topics)
        self.tau = {tid: time_constant(t.hours_to_learn) for tid, t in self.topics.items()}
        self.m = {tid: t.mastery for tid, t in self.topics.items()}
        self.prereqs = {
            tid: tuple(sorted({p for p in t.prerequisites if p in self.topics and p != tid}))
            for tid, t in self.topics.items()
        }
        _check_acyclic(self.prereqs)
        self.first_studied: dict[str, date] = {}
        self.learned: set[str] = set()
        self.revisits: dict[date, list[str]] = {}
        self.dropped_revisits = 0
        self.backlog = 0

    # ---- prerequisite helpers -----------------------------------------------------------

    def ready(self, tid: str) -> bool:
        return all(self.m[p] >= self.cfg.prerequisite_threshold for p in self.prereqs[tid])

    def blockers(self, tid: str) -> set[str]:
        """Unmet prerequisites of ``tid``, transitively."""
        out: set[str] = set()
        stack = [p for p in self.prereqs[tid] if self.m[p] < self.cfg.prerequisite_threshold]
        while stack:
            p = stack.pop()
            if p in out:
                continue
            out.add(p)
            stack.extend(q for q in self.prereqs[p] if self.m[q] < self.cfg.prerequisite_threshold)
        return out

    # ---- learning choice ----------------------------------------------------------------

    def candidates(self, hours: float) -> list[_Candidate]:
        open_topics = [t for t in self.order if self.m[t] < self.cfg.mastery_target]
        own = {
            t: block_gain(self.topics[t].exam_weight, self.m[t], hours, self.tau[t]) / hours
            for t in open_topics
        }
        best: dict[str, _Candidate] = {}

        def offer(tid: str, score: float, unlocks: str | None) -> None:
            cur = best.get(tid)
            if cur is None or score > cur.score + _EPS:
                best[tid] = _Candidate(score, tid, unlocks)

        for t in open_topics:
            if self.ready(t):
                offer(t, own[t], None)
            else:
                for p in sorted(self.blockers(t)):
                    if self.ready(p):
                        offer(p, own[t], t)
        return sorted(best.values(), key=lambda c: (-c.score, c.topic_id))

    def pick(self, cands: list[_Candidate], last: str | None, st: _DayState) -> _Candidate | None:
        useful = [c for c in cands if c.score > _EPS]
        cap = self.cfg.max_blocks_per_topic_per_day
        for ok in (
            lambda c: c.topic_id != last and st.counts.get(c.topic_id, 0) < cap,
            lambda c: c.topic_id != last,
            lambda c: True,
        ):
            for c in useful:
                if ok(c):
                    return c
        return None

    def learn_reason(self, tid: str, m0: float, m1: float, gain: float, unlocks: str | None) -> str:
        t = self.topics[tid]
        own = (
            f"worth about {_pct(t.exam_weight)} of the exam. You know about {_pct(m0)} of it now, "
            f"and about {_pct(m1)} after this session (+{gain * 100:.1f} marks out of 100)"
        )
        if unlocks is None:
            return own[0].upper() + own[1:] + "."
        dep = self.topics[unlocks]
        return (
            f"Learn this before {dep.label} (worth about {_pct(dep.exam_weight)} of the exam), "
            f"which builds on it. {t.label} is {own}."
        )

    def study(self, st: _DayState, cand: _Candidate, minutes: int) -> None:
        tid = cand.topic_id
        t = self.topics[tid]
        m0 = self.m[tid]
        m1 = mastery_after(m0, minutes / 60.0, self.tau[tid])
        gain = t.exam_weight * (m1 - m0)
        self.m[tid] = m1
        last = st.drafts[-1] if st.drafts else None
        if last is not None and last.kind == BlockKind.LEARN and last.topic_id == tid:
            last.minutes += minutes
            last.mastery_after = m1
            last.expected_gain += gain
            last.unlocks = last.unlocks or cand.unlocks
            last.reason = self.learn_reason(
                tid, last.mastery_before or m0, m1, last.expected_gain, last.unlocks
            )
            st.remaining -= minutes
        else:
            st.add(
                _Draft(
                    BlockKind.LEARN,
                    tid,
                    minutes,
                    self.learn_reason(tid, m0, m1, gain, cand.unlocks),
                    m0,
                    m1,
                    gain,
                    cand.unlocks,
                )
            )
            st.counts[tid] = st.counts.get(tid, 0) + 1
        self.learned.add(tid)
        if tid not in self.first_studied:
            self.first_studied[tid] = st.day
            for off in self.cfg.revisit_offsets_days:
                rd = st.day + timedelta(days=off)
                if rd in self.day_set:
                    self.revisits.setdefault(rd, []).append(tid)

    def learning_blocks(self, st: _DayState) -> None:
        cfg = self.cfg
        last: str | None = st.drafts[-1].topic_id if st.drafts else None
        while st.remaining >= cfg.min_block_minutes:
            if st.remaining < cfg.block_minutes + cfg.min_block_minutes:
                chunk = st.remaining
            else:
                chunk = cfg.block_minutes
            cand = self.pick(self.candidates(chunk / 60.0), last, st)
            if cand is None:
                return
            self.study(st, cand, chunk)
            last = cand.topic_id

    # ---- other block types --------------------------------------------------------------

    def review_block(self, st: _DayState, capacity: int, light: bool) -> None:
        cfg = self.cfg
        if self.backlog <= 0 or st.remaining <= 0:
            return
        need = math.ceil(self.backlog * cfg.seconds_per_review / 60)
        need = max(5, 5 * math.ceil(need / 5))
        limit = (
            capacity
            if light
            else max(cfg.review_slot_minutes, math.floor(capacity * cfg.max_review_fraction))
        )
        minutes = min(need, limit, st.remaining)
        cleared = min(self.backlog, minutes * 60 // cfg.seconds_per_review)
        if cleared <= 0:
            return
        self.backlog -= cleared
        reason = f"{cleared} mistake card{'s' if cleared != 1 else ''} to go over again"
        if self.backlog:
            reason += f"; {self.backlog} more carried over to the next day"
        st.add(_Draft(BlockKind.REVIEW, None, minutes, reason + ".", review_cards=cleared))

    def revisit_blocks(self, st: _DayState, capacity: int, light: bool) -> None:
        cfg = self.cfg
        pending = sorted(
            set(self.revisits.pop(st.day, [])),
            key=lambda t: (-self.topics[t].exam_weight, t),
        )
        budget = capacity if light else math.floor(capacity * cfg.max_revisit_fraction)
        for tid in pending:
            minutes = min(cfg.revisit_minutes, st.remaining)
            if minutes < min(cfg.revisit_minutes, cfg.min_block_minutes) or minutes > budget:
                self.dropped_revisits += 1
                continue
            budget -= minutes
            first = self.first_studied[tid]
            t = self.topics[tid]
            reason = (
                f"Quick recap of {t.label}, first studied {first:%a %d %b} "
                f"({_days_ago((st.day - first).days)}), so it sticks. "
                f"Worth about {_pct(t.exam_weight)} of the exam."
            )
            m = self.m[tid]
            st.add(_Draft(BlockKind.REVISIT, tid, minutes, reason, m, m))
            st.counts[tid] = st.counts.get(tid, 0) + 1

    def light_blocks(self, st: _DayState) -> None:
        cfg = self.cfg
        done_today = {d.topic_id for d in st.drafts}
        ranked = sorted(
            (t for t in self.order if self.topics[t].exam_weight > 0 and t not in done_today),
            key=lambda t: (-self.topics[t].exam_weight, t),
        )[: cfg.light_review_topics]
        n = min(len(ranked), st.remaining // cfg.min_block_minutes)
        if n <= 0:
            return
        each, extra = divmod(st.remaining, n)
        for i, tid in enumerate(ranked[:n]):
            t = self.topics[tid]
            minutes = each + (1 if i < extra else 0)
            reason = (
                f"Day before the exam: a light recap only, nothing new. {t.label} is worth "
                f"about {_pct(t.exam_weight)} of the exam, and you know about "
                f"{_pct(self.m[tid])} of it."
            )
            st.add(_Draft(BlockKind.LIGHT_REVIEW, tid, minutes, reason, self.m[tid], self.m[tid]))

    def plan_day(self, day: date, capacity: int, light: bool) -> DayPlan:
        st = _DayState(day, capacity)
        self.review_block(st, capacity, light)
        self.revisit_blocks(st, capacity, light)
        if light:
            self.light_blocks(st)
        else:
            self.learning_blocks(st)
        return DayPlan(day, capacity, light, tuple(d.freeze(day) for d in st.drafts))


def _capacity(day: date, hours_per_day: float, overrides: Mapping[date, float]) -> int:
    hours = overrides.get(day, hours_per_day)
    if not math.isfinite(hours) or hours < 0:
        raise ValueError(f"hours for {day} must be a non-negative number, got {hours!r}")
    return round(min(hours, 24.0) * 60)


def build_plan(
    *,
    today: date,
    exam_date: date,
    hours_per_day: float,
    topics: Sequence[PlanTopic],
    reviews_due: Mapping[date, int] | None = None,
    day_overrides: Mapping[date, float] | None = None,
    config: PlannerConfig | None = None,
) -> StudyPlan:
    """Plan every day from ``today`` up to (not including) ``exam_date``.

    ``reviews_due`` maps a date to the number of SRS cards due that day
    (``srs.due_counts_by_day``); dates before ``today`` count as overdue. ``day_overrides``
    replaces ``hours_per_day`` on given dates (0 for a day off).
    """
    cfg = config or PlannerConfig()
    if exam_date < today:
        raise ValueError("exam_date is in the past")
    overrides = dict(day_overrides or {})
    days = [today + timedelta(days=i) for i in range((exam_date - today).days)]
    planner = _Planner(topics, cfg, days)
    notes: list[str] = []

    due = dict(reviews_due or {})
    planner.backlog = sum(n for d, n in due.items() if d < today)

    plans: list[DayPlan] = []
    for i, day in enumerate(days):
        planner.backlog += max(0, due.get(day, 0))
        capacity = _capacity(day, hours_per_day, overrides)
        light = cfg.light_last_day and len(days) >= 2 and i == len(days) - 1
        if light:
            capacity = round(capacity * cfg.light_day_fraction)
        plans.append(planner.plan_day(day, capacity, light))

    total_capacity = sum(p.capacity_minutes for p in plans)
    unused = sum(p.free_minutes for p in plans)
    initial = {t.topic_id: t.mastery for t in topics}
    weights = {t.topic_id: t.exam_weight for t in topics}
    not_covered = tuple(
        t
        for t in planner.order
        if weights[t] > 0 and t not in planner.learned and planner.m[t] < cfg.mastery_target
    )

    if not days:
        notes.append(
            "The exam is today, so there are no days left to plan. Use triage mode "
            "for a last-minute priority list."
        )
    elif total_capacity == 0:
        notes.append("No study time is available before the exam.")
    if sum(weights.values()) > 1.0 + 1e-6:
        notes.append("Topic exam weights add up to more than 100%; expected scores are rough.")
    if not_covered:
        notes.append(
            f"Not enough time for {len(not_covered)} topic(s) that carry marks: "
            + ", ".join(planner.topics[t].label for t in not_covered)
            + "."
        )
    elif days and unused >= cfg.min_block_minutes and total_capacity > 0:
        notes.append(
            f"You have more time than you need: about {unused / 60:.1f} hours are left free once "
            f"you know every topic to about {_pct(cfg.mastery_target)}."
        )
    if planner.backlog:
        notes.append(f"{planner.backlog} mistake card(s) did not fit before the exam.")
    if planner.dropped_revisits:
        notes.append(f"{planner.dropped_revisits} quick recap(s) were dropped for lack of time.")

    return StudyPlan(
        today=today,
        exam_date=exam_date,
        days=tuple(plans),
        initial_mastery=initial,
        projected_mastery=dict(planner.m),
        expected_score_before=sum(weights[t] * initial[t] for t in initial),
        expected_score_after=sum(weights[t] * planner.m[t] for t in initial),
        unused_minutes=unused,
        unscheduled_reviews=planner.backlog,
        topics_not_covered=not_covered,
        notes=tuple(notes),
    )

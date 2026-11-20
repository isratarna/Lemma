"""Spaced repetition: FSRS scheduling behind a small, swappable interface, plus the mistake bank.

The scheduling maths comes from the maintained ``fsrs`` package (py-fsrs, FSRS-6, 21 default
weights), pinned in requirements.txt. Nothing outside this module imports ``fsrs``: callers use
``CardState``, ``Grade`` and the ``Scheduler`` protocol, so the engine can be swapped (or the
formulas inlined) without touching the planner, the DB layer or the API.

FSRS in brief (Ye et al.; see the README in this folder):

* Each card has a stability ``S`` (days until recall probability drops to 90%) and a
  difficulty ``D`` in [1, 10].
* Retrievability after ``t`` days: ``R(t) = (1 + F * t / S) ** -w20`` with
  ``F = 0.9 ** (-1 / w20) - 1``, so ``R(S) = 0.9``.
* The next interval is the ``t`` where ``R(t)`` equals the desired retention (0.9 by default,
  so the interval equals ``S``).
* A successful review multiplies ``S`` by a factor that is larger for easier cards, lower
  ``S`` and lower ``R`` (reviewing when nearly forgotten helps most); Again shrinks ``S`` and
  sends the card back through short relearning steps.

Determinism: fuzzing is off by default, so the same history always gives the same due date.
"""

from __future__ import annotations

import hashlib
import json
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, date, datetime, timedelta, tzinfo
from enum import IntEnum, StrEnum
from typing import Any, Protocol

import fsrs
from fsrs.scheduler import DEFAULT_PARAMETERS as _FSRS_DEFAULT_PARAMETERS

STATE_SCHEMA_VERSION = 1


class Grade(IntEnum):
    """The four FSRS answer buttons."""

    AGAIN = 1
    HARD = 2
    GOOD = 3
    EASY = 4


class CardPhase(StrEnum):
    LEARNING = "learning"
    REVIEW = "review"
    RELEARNING = "relearning"


_PHASE_TO_FSRS = {
    CardPhase.LEARNING: fsrs.State.Learning,
    CardPhase.REVIEW: fsrs.State.Review,
    CardPhase.RELEARNING: fsrs.State.Relearning,
}
_FSRS_TO_PHASE = {v: k for k, v in _PHASE_TO_FSRS.items()}


def _utc(dt: datetime) -> datetime:
    if dt.tzinfo is None or dt.utcoffset() is None:
        raise ValueError("datetimes must be timezone-aware")
    return dt.astimezone(UTC)


def _iso(dt: datetime | None) -> str | None:
    return None if dt is None else _utc(dt).isoformat()


def _parse(value: str | None) -> datetime | None:
    return None if value is None else _utc(datetime.fromisoformat(value))


@dataclass(frozen=True, slots=True)
class CardState:
    """Scheduling state of one card. JSON-serialisable via ``to_dict``/``to_json``.

    ``stability`` and ``difficulty`` are ``None`` until the first review. ``step`` is the
    index into the (re)learning steps, ``None`` once the card is in ``REVIEW``.
    """

    due: datetime
    phase: CardPhase = CardPhase.LEARNING
    step: int | None = 0
    stability: float | None = None
    difficulty: float | None = None
    last_review: datetime | None = None
    reps: int = 0
    lapses: int = 0

    def __post_init__(self) -> None:
        object.__setattr__(self, "due", _utc(self.due))
        if self.last_review is not None:
            object.__setattr__(self, "last_review", _utc(self.last_review))
        object.__setattr__(self, "phase", CardPhase(self.phase))

    @classmethod
    def new(cls, now: datetime) -> CardState:
        """A brand-new card, due immediately."""
        return cls(due=now)

    @property
    def is_new(self) -> bool:
        return self.reps == 0

    def is_due(self, now: datetime) -> bool:
        return self.due <= _utc(now)

    def to_dict(self) -> dict[str, Any]:
        return {
            "v": STATE_SCHEMA_VERSION,
            "due": _iso(self.due),
            "phase": self.phase.value,
            "step": self.step,
            "stability": self.stability,
            "difficulty": self.difficulty,
            "last_review": _iso(self.last_review),
            "reps": self.reps,
            "lapses": self.lapses,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> CardState:
        version = int(data.get("v", STATE_SCHEMA_VERSION))
        if version != STATE_SCHEMA_VERSION:
            raise ValueError(f"unsupported card state version {version}")
        due = _parse(data["due"])
        if due is None:
            raise ValueError("card state needs a due date")
        return cls(
            due=due,
            phase=CardPhase(data.get("phase", CardPhase.LEARNING)),
            step=data.get("step"),
            stability=data.get("stability"),
            difficulty=data.get("difficulty"),
            last_review=_parse(data.get("last_review")),
            reps=int(data.get("reps", 0)),
            lapses=int(data.get("lapses", 0)),
        )

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), separators=(",", ":"))

    @classmethod
    def from_json(cls, text: str) -> CardState:
        return cls.from_dict(json.loads(text))


@dataclass(frozen=True, slots=True)
class ReviewOutcome:
    """The result of grading a card: the new state plus a log row for the DB."""

    state: CardState
    grade: Grade
    reviewed_at: datetime
    retrievability_before: float
    interval: timedelta

    def log_dict(self) -> dict[str, Any]:
        """A row for a review log table (useful later for fitting personal FSRS weights)."""
        return {
            "grade": int(self.grade),
            "reviewed_at": _iso(self.reviewed_at),
            "retrievability_before": self.retrievability_before,
            "interval_seconds": int(self.interval.total_seconds()),
            "due": _iso(self.state.due),
        }


class Scheduler(Protocol):
    """What the rest of the app relies on. ``FSRSScheduler`` is the implementation."""

    def review(
        self,
        state: CardState,
        grade: Grade,
        now: datetime,
        *,
        not_after: datetime | None = None,
    ) -> ReviewOutcome: ...

    def retrievability(self, state: CardState, now: datetime) -> float: ...

    def preview(self, state: CardState, now: datetime) -> dict[Grade, ReviewOutcome]: ...


@dataclass(frozen=True, slots=True)
class FSRSConfig:
    """FSRS settings. ``parameters=None`` means the package's default FSRS-6 weights."""

    desired_retention: float = 0.9
    learning_steps: tuple[timedelta, ...] = (timedelta(minutes=1), timedelta(minutes=10))
    relearning_steps: tuple[timedelta, ...] = (timedelta(minutes=10),)
    maximum_interval_days: int = 36500
    parameters: tuple[float, ...] | None = None
    enable_fuzzing: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "desired_retention": self.desired_retention,
            "learning_steps_s": [int(s.total_seconds()) for s in self.learning_steps],
            "relearning_steps_s": [int(s.total_seconds()) for s in self.relearning_steps],
            "maximum_interval_days": self.maximum_interval_days,
            "parameters": None if self.parameters is None else list(self.parameters),
            "enable_fuzzing": self.enable_fuzzing,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> FSRSConfig:
        params = data.get("parameters")
        return cls(
            desired_retention=float(data.get("desired_retention", 0.9)),
            learning_steps=tuple(
                timedelta(seconds=s) for s in data.get("learning_steps_s", (60, 600))
            ),
            relearning_steps=tuple(
                timedelta(seconds=s) for s in data.get("relearning_steps_s", (600,))
            ),
            maximum_interval_days=int(data.get("maximum_interval_days", 36500)),
            parameters=None if params is None else tuple(float(p) for p in params),
            enable_fuzzing=bool(data.get("enable_fuzzing", False)),
        )


DEFAULT_FSRS_WEIGHTS: tuple[float, ...] = tuple(_FSRS_DEFAULT_PARAMETERS)


class FSRSScheduler:
    """``Scheduler`` backed by py-fsrs."""

    def __init__(self, config: FSRSConfig | None = None) -> None:
        self.config = config or FSRSConfig()
        if not 0.0 < self.config.desired_retention < 1.0:
            raise ValueError("desired_retention must be in (0, 1)")
        self._engine = fsrs.Scheduler(
            parameters=self.config.parameters or DEFAULT_FSRS_WEIGHTS,
            desired_retention=self.config.desired_retention,
            learning_steps=self.config.learning_steps,
            relearning_steps=self.config.relearning_steps,
            maximum_interval=self.config.maximum_interval_days,
            enable_fuzzing=self.config.enable_fuzzing,
        )

    @staticmethod
    def _to_fsrs(state: CardState) -> fsrs.Card:
        return fsrs.Card(
            card_id=0,  # identity lives in our DB, not in the engine
            state=_PHASE_TO_FSRS[state.phase],
            step=state.step,
            stability=state.stability,
            difficulty=state.difficulty,
            due=state.due,
            last_review=state.last_review,
        )

    def retrievability(self, state: CardState, now: datetime) -> float:
        """Predicted recall probability now (0 for a card never reviewed)."""
        return float(self._engine.get_card_retrievability(self._to_fsrs(state), _utc(now)))

    def review(
        self,
        state: CardState,
        grade: Grade,
        now: datetime,
        *,
        not_after: datetime | None = None,
    ) -> ReviewOutcome:
        """Grade a card. ``not_after`` (e.g. the exam) caps the next due date."""
        now = _utc(now)
        grade = Grade(grade)
        r_before = self.retrievability(state, now)
        card, _log = self._engine.review_card(
            self._to_fsrs(state), fsrs.Rating(int(grade)), review_datetime=now
        )
        due = card.due
        if not_after is not None:
            due = min(due, max(_utc(not_after), now))
        lapse = grade == Grade.AGAIN and state.phase == CardPhase.REVIEW
        new_state = CardState(
            due=due,
            phase=_FSRS_TO_PHASE[card.state],
            step=card.step,
            stability=card.stability,
            difficulty=card.difficulty,
            last_review=card.last_review,
            reps=state.reps + 1,
            lapses=state.lapses + (1 if lapse else 0),
        )
        return ReviewOutcome(new_state, grade, now, r_before, due - now)

    def preview(self, state: CardState, now: datetime) -> dict[Grade, ReviewOutcome]:
        """What each button would do (for showing "Good: 3d" under the buttons)."""
        return {g: self.review(state, g, now) for g in Grade}


def due_counts_by_day(
    states: Iterable[CardState],
    start: date,
    end: date,
    tz: tzinfo = UTC,
) -> dict[date, int]:
    """Cards due per local day in ``[start, end)``; overdue cards count on ``start``.

    This is the ``reviews_due`` input for the planner. Cards due on or after ``end`` (e.g. the
    exam day) are left out.
    """
    counts: dict[date, int] = {}
    for st in states:
        day = st.due.astimezone(tz).date()
        day = max(day, start)
        if day >= end:
            continue
        counts[day] = counts.get(day, 0) + 1
    return dict(sorted(counts.items()))


# --------------------------------------------------------------------------------------------
# Mistake bank
# --------------------------------------------------------------------------------------------


class MistakeSource(StrEnum):
    NOTE_CHECKER = "note_checker"
    QUIZ = "quiz"
    PRACTICE = "practice"


@dataclass(frozen=True, slots=True)
class CaughtMistake:
    """A mistake found by the note checker, a quiz or practice-answer grading."""

    source: MistakeSource
    prompt: str
    """What the card asks: the question, or the claim that was wrong."""
    correction: str
    """The correct answer or statement."""
    caught_at: datetime
    topic_id: str | None = None
    student_answer: str = ""
    explanation: str = ""
    document_id: str | None = None
    page: int | None = None
    origin_id: str | None = None
    """ID of the note, quiz attempt or checker finding that produced it (for dedupe/links)."""


@dataclass(frozen=True, slots=True)
class MistakeCard:
    card_id: str
    front: str
    back: str
    source: MistakeSource
    state: CardState
    topic_id: str | None = None
    document_id: str | None = None
    page: int | None = None
    origin_id: str | None = None
    tags: tuple[str, ...] = field(default_factory=tuple)

    def to_dict(self) -> dict[str, Any]:
        return {
            "card_id": self.card_id,
            "front": self.front,
            "back": self.back,
            "source": self.source.value,
            "state": self.state.to_dict(),
            "topic_id": self.topic_id,
            "document_id": self.document_id,
            "page": self.page,
            "origin_id": self.origin_id,
            "tags": list(self.tags),
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> MistakeCard:
        return cls(
            card_id=str(data["card_id"]),
            front=str(data["front"]),
            back=str(data["back"]),
            source=MistakeSource(data["source"]),
            state=CardState.from_dict(data["state"]),
            topic_id=data.get("topic_id"),
            document_id=data.get("document_id"),
            page=data.get("page"),
            origin_id=data.get("origin_id"),
            tags=tuple(data.get("tags", ())),
        )

    def with_state(self, state: CardState) -> MistakeCard:
        return replace(self, state=state)


def _norm(text: str) -> str:
    return " ".join(text.split()).casefold()


def mistake_card_id(mistake: CaughtMistake) -> str:
    """Stable ID from the mistake's content, so the same mistake caught twice is one card."""
    key = "\x1f".join(
        [
            mistake.topic_id or "",
            mistake.document_id or "",
            str(mistake.page or ""),
            _norm(mistake.prompt),
            _norm(mistake.correction),
        ]
    )
    return "mb_" + hashlib.sha256(key.encode("utf-8")).hexdigest()[:24]


def mistake_to_card(
    mistake: CaughtMistake,
    *,
    first_due_delay: timedelta = timedelta(0),
    tags: Sequence[str] = (),
) -> MistakeCard:
    """Turn a caught mistake into a new spaced-repetition card.

    The card is new (FSRS learning step 0) and due ``first_due_delay`` after the mistake was
    caught. The front shows the prompt and what the student wrote; the back shows the
    correction, the explanation and the source slide.
    """
    if not mistake.prompt.strip() or not mistake.correction.strip():
        raise ValueError("a mistake card needs a prompt and a correction")
    front = mistake.prompt.strip()
    if mistake.student_answer.strip():
        front += f"\n\nYou wrote: {mistake.student_answer.strip()}\nWhat is wrong with it?"
    back_parts = [mistake.correction.strip()]
    if mistake.explanation.strip():
        back_parts.append(mistake.explanation.strip())
    if mistake.page is not None:
        back_parts.append(f"Source: slide {mistake.page}")
    caught = _utc(mistake.caught_at)
    return MistakeCard(
        card_id=mistake_card_id(mistake),
        front=front,
        back="\n\n".join(back_parts),
        source=MistakeSource(mistake.source),
        state=CardState.new(caught + first_due_delay),
        topic_id=mistake.topic_id,
        document_id=mistake.document_id,
        page=mistake.page,
        origin_id=mistake.origin_id,
        tags=("mistake", mistake.source.value, *tags),
    )

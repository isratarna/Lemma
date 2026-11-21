"""Exam settings, the study plan, triage and the mastery overview for one student and course.

Inputs, all recomputed on each request (cheap at course scale):

- **Exam weight** per topic: past-paper trend weights, shrunk towards uniform by the number
  of papers (``app.papers.trends.exam_weights``).
- **Mastery**: BKT ``p_known`` from ``topic_knowledge``; ``DEFAULT_PARAMS.p_init`` for a topic
  never practised.
- **Hours to learn**: from the topic's slide count, ``MINUTES_PER_SLIDE`` each, at least
  ``MIN_TOPIC_HOURS``.
- **Reviews due** per day: from the student's cards, in the student's timezone.

``today`` is the current date in the student's timezone (``ExamSetting.timezone``).
"""

import math
import uuid
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.learning import (
    DEFAULT_PARAMS,
    MASTERY_THRESHOLD,
    PlanTopic,
    StudyPlan,
    TriageItem,
    TriageResult,
    build_plan,
    due_counts_by_day,
    slide_items,
    triage,
)
from app.models import Card, Document, ExamSetting, Slide, TopicKnowledgeRow
from app.papers import store
from app.papers.trends import exam_weights
from app.study.cards import course_states

MINUTES_PER_SLIDE = 6.0
MIN_TOPIC_HOURS = 0.5
DEFAULT_HOURS_PER_DAY = 2.0


def zone(name: str) -> ZoneInfo:
    try:
        return ZoneInfo(name)
    except (ZoneInfoNotFoundError, ValueError):
        return ZoneInfo("UTC")


def local_today(tz_name: str, now: datetime | None = None) -> date:
    return (now or datetime.now(UTC)).astimezone(zone(tz_name)).date()


def exam_start(setting: ExamSetting) -> datetime | None:
    """Midnight at the start of exam day in the student's timezone (as UTC), or None."""
    if setting.exam_date is None:
        return None
    local = datetime.combine(setting.exam_date, time.min, tzinfo=zone(setting.timezone))
    return local.astimezone(UTC)


def get_exam(session: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> ExamSetting:
    """The stored settings, or unsaved defaults (never added to the session)."""
    row = session.get(ExamSetting, (user_id, course_id))
    if row is not None:
        return row
    return ExamSetting(
        user_id=user_id,
        course_id=course_id,
        exam_date=None,
        hours_per_day=DEFAULT_HOURS_PER_DAY,
        timezone="UTC",
        day_overrides={},
    )


def overrides_of(setting: ExamSetting) -> dict[date, float]:
    out: dict[date, float] = {}
    for key, hours in (setting.day_overrides or {}).items():
        try:
            out[date.fromisoformat(key)] = float(hours)
        except (TypeError, ValueError):
            continue
    return out


@dataclass(frozen=True)
class TopicInput:
    topic_id: uuid.UUID
    name: str
    order: int
    exam_weight: float
    mastery: float
    attempts: int
    credit_total: float
    last_practised_at: datetime | None
    slide_ids: tuple[uuid.UUID, ...]
    hours_to_learn: float

    def plan_topic(self) -> PlanTopic:
        return PlanTopic(
            topic_id=str(self.topic_id),
            exam_weight=self.exam_weight,
            mastery=self.mastery,
            hours_to_learn=self.hours_to_learn,
            name=self.name,
        )

    def triage_item(self) -> TriageItem:
        return TriageItem(
            item_id=str(self.topic_id),
            exam_weight=self.exam_weight,
            mastery=self.mastery,
            hours_to_learn=self.hours_to_learn,
            label=self.name,
        )


def hours_to_learn(slide_count: int) -> float:
    return max(MIN_TOPIC_HOURS, slide_count * MINUTES_PER_SLIDE / 60)


def topic_inputs(
    session: Session, user_id: uuid.UUID, course_id: uuid.UUID
) -> tuple[list[TopicInput], int]:
    """Per course topic: weight, mastery and time estimate. Returns (inputs, papers used)."""
    topics = store.course_topics(session, course_id)
    if not topics:
        return [], 0
    weights, papers_used = exam_weights(session, course_id)
    slides = store.slide_topics(session, [t.id for t in topics])
    knowledge = {
        row.topic_id: row
        for row in session.scalars(
            select(TopicKnowledgeRow).where(
                TopicKnowledgeRow.user_id == user_id, TopicKnowledgeRow.course_id == course_id
            )
        )
    }
    out: list[TopicInput] = []
    for t in topics:
        k = knowledge.get(t.id)
        sids = tuple(slides.get(t.id, ()))
        out.append(
            TopicInput(
                topic_id=t.id,
                name=t.name,
                order=t.order,
                exam_weight=min(1.0, max(0.0, weights.get(str(t.id), 0.0))),
                mastery=min(1.0, max(0.0, k.p_known)) if k else DEFAULT_PARAMS.p_init,
                attempts=k.attempts if k else 0,
                credit_total=k.credit_total if k else 0.0,
                last_practised_at=k.last_practised_at if k else None,
                slide_ids=sids,
                hours_to_learn=hours_to_learn(len(sids)),
            )
        )
    return out, papers_used


def due_cards_by_topic(
    session: Session, user_id: uuid.UUID, course_id: uuid.UUID, now: datetime
) -> dict[uuid.UUID, int]:
    rows = session.execute(
        select(Card.topic_id, func.count(Card.id))
        .where(Card.user_id == user_id, Card.course_id == course_id, Card.due <= now)
        .group_by(Card.topic_id)
    )
    return {tid: int(n) for tid, n in rows if tid is not None}


# -- plan ----------------------------------------------------------------------------------


@dataclass
class PlanOutcome:
    today: date
    plan: StudyPlan | None
    inputs: list[TopicInput]
    papers_used: int
    notes: list[str]


def course_plan(
    session: Session,
    user_id: uuid.UUID,
    course_id: uuid.UUID,
    setting: ExamSetting,
    *,
    now: datetime | None = None,
) -> PlanOutcome:
    now = now or datetime.now(UTC)
    today = local_today(setting.timezone, now)
    inputs, papers_used = topic_inputs(session, user_id, course_id)
    notes: list[str] = []
    if setting.exam_date is None:
        notes.append("Set an exam date (PUT /courses/{id}/exam) to get a day-by-day plan.")
        return PlanOutcome(today, None, inputs, papers_used, notes)
    if setting.exam_date < today:
        notes.append("The exam date has passed. Set the next exam date to plan again.")
        return PlanOutcome(today, None, inputs, papers_used, notes)
    if not inputs:
        notes.append("The course has no topics yet: upload slides and wait for processing.")
    if papers_used == 0 and inputs:
        notes.append(
            "No past papers with mapped questions yet, so every topic is weighted equally."
        )
    reviews = due_counts_by_day(
        course_states(session, user_id, course_id),
        today,
        setting.exam_date,
        zone(setting.timezone),
    )
    plan = build_plan(
        today=today,
        exam_date=setting.exam_date,
        hours_per_day=setting.hours_per_day,
        topics=[i.plan_topic() for i in inputs],
        reviews_due=reviews,
        day_overrides=overrides_of(setting),
    )
    return PlanOutcome(today, plan, inputs, papers_used, notes)


# -- triage --------------------------------------------------------------------------------


class TriageInputError(ValueError):
    pass


@dataclass
class TriageOutcome:
    today: date
    hours: float
    days: int | None
    by: str
    result: TriageResult
    inputs: list[TopicInput]
    papers_used: int
    slide_labels: dict[str, str]
    notes: list[str]


def available_hours(setting: ExamSetting, today: date) -> float:
    """Study hours from ``today`` up to the exam under the settings (with day overrides)."""
    if setting.exam_date is None or setting.exam_date <= today:
        return 0.0
    overrides = overrides_of(setting)
    total = 0.0
    for i in range((setting.exam_date - today).days):
        day = today + timedelta(days=i)
        total += min(24.0, max(0.0, overrides.get(day, setting.hours_per_day)))
    return total


def _slide_labels(session: Session, slide_ids: set[uuid.UUID]) -> dict[str, str]:
    if not slide_ids:
        return {}
    rows = session.execute(
        select(Slide.id, Slide.number, Slide.title, Document.filename)
        .join(Document, Slide.document_id == Document.id)
        .where(Slide.id.in_(slide_ids))
    )
    return {
        str(sid): f"{filename}, slide {number}" + (f": {title}" if title else "")
        for sid, number, title, filename in rows
    }


def course_triage(
    session: Session,
    user_id: uuid.UUID,
    course_id: uuid.UUID,
    setting: ExamSetting,
    *,
    hours: float | None,
    days: int | None,
    by: str = "topic",
    now: datetime | None = None,
) -> TriageOutcome:
    now = now or datetime.now(UTC)
    today = local_today(setting.timezone, now)
    notes: list[str] = []
    if days is None and setting.exam_date is not None and setting.exam_date >= today:
        days = (setting.exam_date - today).days
    if hours is None:
        if setting.exam_date is None:
            raise TriageInputError("Give hours=, or set an exam date to use the study budget.")
        hours = available_hours(setting, today)
        notes.append(f"Using the study budget up to the exam: {hours:g} hours.")
    if not math.isfinite(hours) or hours < 0:
        raise TriageInputError("hours must be a non-negative number")

    inputs, papers_used = topic_inputs(session, user_id, course_id)
    if papers_used == 0 and inputs:
        notes.append(
            "No past papers with mapped questions yet, so every topic is weighted equally."
        )
    items = [i.triage_item() for i in inputs]
    labels: dict[str, str] = {}
    if by == "slide":
        slides_by_topic = {str(i.topic_id): [str(s) for s in i.slide_ids] for i in inputs}
        labels = _slide_labels(session, {s for i in inputs for s in i.slide_ids})
        items = slide_items(items, slides_by_topic, slide_labels=labels)
    result = triage(items, hours_total=hours, days=days)
    return TriageOutcome(today, hours, days, by, result, inputs, papers_used, labels, notes)


# -- mastery -------------------------------------------------------------------------------


def is_mastered(p_known: float) -> bool:
    return p_known >= MASTERY_THRESHOLD

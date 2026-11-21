"""The student's study state: review cards, exam settings, plan, triage and mastery.

All of it is per user. On a read-only demo course a signed-in student may still review
cards and save exam settings (``write=False``: nothing about the course changes), and an
anonymous visitor reads empty defaults.
"""

import uuid
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import APIRouter, HTTPException, Query, status
from sqlalchemy import select

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, check_course_access, get_owned_course, not_found
from app.learning import Grade
from app.models import Card, Course, ExamSetting, utcnow
from app.study import cards as card_store
from app.study import plan as study
from app.study.cards import card_schema

router = APIRouter(tags=["study"])

GRADES = {"again": Grade.AGAIN, "hard": Grade.HARD, "good": Grade.GOOD, "easy": Grade.EASY}


def _exam_out(setting: ExamSetting, saved: bool, now: datetime) -> schemas.ExamSettings:
    today = study.local_today(setting.timezone, now)
    return schemas.ExamSettings(
        course_id=setting.course_id,
        exam_date=setting.exam_date,
        hours_per_day=setting.hours_per_day,
        timezone=setting.timezone,
        day_overrides=study.overrides_of(setting),
        today=today,
        days_left=(setting.exam_date - today).days if setting.exam_date else None,
        saved=saved,
        updated_at=setting.updated_at if saved else None,
    )


def _exam(db: DbSession, user: CurrentUser, course_id: uuid.UUID) -> tuple[ExamSetting, bool]:
    setting = study.get_exam(db, user.id, course_id)
    return setting, setting in db


# -- review cards --------------------------------------------------------------------------


@router.get("/courses/{course_id}/reviews/due")
def due_reviews(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> schemas.DueCards:
    """Cards due now (most overdue first), with what each grade button would do."""
    course = get_owned_course(db, user, course_id)
    now = datetime.now(UTC)
    due, total, upcoming = card_store.counts(db, user.id, course.id, now)
    return schemas.DueCards(
        course_id=course.id,
        now=now,
        due_count=due,
        total_cards=total,
        next_due_at=upcoming,
        cards=[
            card_schema(c, now) for c in card_store.due_cards(db, user.id, course.id, now, limit)
        ],
    )


@router.get("/courses/{course_id}/cards")
def list_cards(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    topic_id: uuid.UUID | None = None,
) -> list[schemas.Card]:
    """Every card of the student in this course (the mistake bank), by due date."""
    course = get_owned_course(db, user, course_id)
    query = select(Card).where(Card.user_id == user.id, Card.course_id == course.id)
    if topic_id is not None:
        query = query.where(Card.topic_id == topic_id)
    now = datetime.now(UTC)
    return [card_schema(c, now) for c in db.scalars(query.order_by(Card.due, Card.id))]


def _owned_card(db: DbSession, user: CurrentUser, card_id: uuid.UUID) -> Card:
    row = db.execute(
        select(Card, Course)
        .join(Course, Course.id == Card.course_id)
        .where(Card.id == card_id, Card.user_id == user.id)
    ).first()
    if row is None:
        raise not_found("Card")
    card, course = row
    check_course_access(user, course, write=False, what="Card")
    return card


@router.post("/cards/{card_id}/review")
def review_card(
    card_id: uuid.UUID, body: schemas.ReviewCreate, db: DbSession, user: CurrentUser
) -> schemas.ReviewResult:
    """Grade a card (1 again, 2 hard, 3 good, 4 easy). The next due date never goes past
    the start of exam day, when one is set."""
    card = _owned_card(db, user, card_id)
    grade = GRADES[body.grade] if isinstance(body.grade, str) else Grade(body.grade)
    setting, _saved = _exam(db, user, card.course_id)
    now = utcnow()
    exam = study.exam_start(setting)
    outcome = card_store.review_card(
        db, card, grade, now, not_after=exam if exam and exam > now else None
    )
    db.commit()
    log = outcome.log_dict()
    return schemas.ReviewResult(
        card=card_schema(card, now),
        review=schemas.ReviewLog(
            grade=log["grade"],
            reviewed_at=outcome.reviewed_at,
            retrievability_before=log["retrievability_before"],
            interval_seconds=log["interval_seconds"],
            due=outcome.state.due,
        ),
    )


# -- exam settings -------------------------------------------------------------------------


@router.get("/courses/{course_id}/exam")
def get_exam(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.ExamSettings:
    """The exam date and study budget (defaults until saved: no date, 2 h a day, UTC)."""
    course = get_owned_course(db, user, course_id)
    setting, saved = _exam(db, user, course.id)
    return _exam_out(setting, saved, datetime.now(UTC))


@router.put("/courses/{course_id}/exam")
def put_exam(
    course_id: uuid.UUID, body: schemas.ExamSettingsIn, db: DbSession, user: CurrentUser
) -> schemas.ExamSettings:
    course = get_owned_course(db, user, course_id, write=False)
    setting, saved = _exam(db, user, course.id)
    if not saved:
        db.add(setting)
    setting.exam_date = body.exam_date
    setting.hours_per_day = body.hours_per_day
    setting.timezone = body.timezone
    setting.day_overrides = {d.isoformat(): h for d, h in sorted(body.day_overrides.items())}
    setting.updated_at = utcnow()
    db.commit()
    return _exam_out(setting, True, datetime.now(UTC))


# -- plan, triage, mastery -----------------------------------------------------------------


@router.get("/courses/{course_id}/plan")
def get_plan(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.StudyPlan:
    """Day-by-day plan to the exam: SRS reviews, spaced recaps, then the topics with the
    most marks per hour (exam weight from past papers x weakness from quizzes)."""
    course = get_owned_course(db, user, course_id)
    setting, saved = _exam(db, user, course.id)
    now = datetime.now(UTC)
    outcome = study.course_plan(db, user.id, course.id, setting, now=now)
    names = {str(i.topic_id): i.name for i in outcome.inputs}
    plan = None
    if outcome.plan is not None:
        p = outcome.plan
        plan = schemas.Plan(
            today=p.today,
            exam_date=p.exam_date,
            days=[
                schemas.PlanDay(
                    date=d.date,
                    capacity_minutes=d.capacity_minutes,
                    planned_minutes=d.planned_minutes,
                    is_light_day=d.is_light_day,
                    blocks=[
                        schemas.PlanBlock(
                            date=b.date,
                            kind=b.kind.value,
                            topic_id=uuid.UUID(b.topic_id) if b.topic_id else None,
                            topic_name=names.get(b.topic_id) if b.topic_id else None,
                            minutes=b.minutes,
                            reason=b.reason,
                            mastery_before=b.mastery_before,
                            mastery_after=b.mastery_after,
                            expected_gain=b.expected_gain,
                            unlocks=b.unlocks,
                            review_cards=b.review_cards,
                        )
                        for b in d.blocks
                    ],
                )
                for d in p.days
            ],
            projected_mastery={uuid.UUID(k): v for k, v in p.projected_mastery.items()},
            expected_score_before=p.expected_score_before,
            expected_score_after=p.expected_score_after,
            unused_minutes=p.unused_minutes,
            unscheduled_reviews=p.unscheduled_reviews,
            topics_not_covered=[uuid.UUID(t) for t in p.topics_not_covered],
            notes=list(p.notes),
        )
    return schemas.StudyPlan(
        course_id=course.id,
        exam=_exam_out(setting, saved, now),
        plan=plan,
        inputs=[
            schemas.PlanTopicInput(
                topic_id=i.topic_id,
                name=i.name,
                exam_weight=i.exam_weight,
                mastery=i.mastery,
                hours_to_learn=i.hours_to_learn,
                slide_count=len(i.slide_ids),
            )
            for i in outcome.inputs
        ],
        papers_used=outcome.papers_used,
        notes=outcome.notes,
    )


@router.get("/courses/{course_id}/triage")
def get_triage(
    course_id: uuid.UUID,
    db: DbSession,
    user: CurrentUser,
    hours: Annotated[float | None, Query(ge=0, le=1000)] = None,
    days: Annotated[int | None, Query(ge=0, le=365)] = None,
    by: Literal["topic", "slide"] = "topic",
) -> schemas.Triage:
    """ "N days, H hours left": everything ranked by marks per hour with a cut-off line.
    Without ``hours``, the study budget up to the exam date is used."""
    course = get_owned_course(db, user, course_id)
    setting, _saved = _exam(db, user, course.id)
    try:
        outcome = study.course_triage(
            db, user.id, course.id, setting, hours=hours, days=days, by=by
        )
    except study.TriageInputError as exc:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(exc)
        ) from exc
    r = outcome.result
    entries = [
        schemas.TriageEntry(
            rank=e.rank,
            item_id=uuid.UUID(e.item.item_id),
            kind=e.item.kind,
            topic_id=uuid.UUID(e.item.topic_id) if e.item.topic_id else None,
            label=e.item.label or e.item.item_id,
            exam_weight=e.item.exam_weight,
            mastery=e.item.mastery,
            minutes_needed=e.minutes_needed,
            minutes_allocated=e.minutes_allocated,
            expected_gain=e.expected_gain,
            marks_per_hour=e.marks_per_hour,
            mastery_after=e.mastery_after,
            cumulative_minutes=e.cumulative_minutes,
            above_cutoff=e.above_cutoff,
            partial=e.partial,
            reason=e.reason,
        )
        for e in r.entries
    ]
    return schemas.Triage(
        course_id=course.id,
        today=outcome.today,
        hours=outcome.hours,
        days=outcome.days,
        by=outcome.by,  # type: ignore[arg-type]
        budget_minutes=r.budget_minutes,
        used_minutes=r.used_minutes,
        cutoff_rank=r.cutoff_rank,
        expected_gain=r.expected_gain,
        gain_below_cutoff=r.gain_below_cutoff,
        minutes_per_day=r.minutes_per_day,
        entries=entries,
        already_strong=[uuid.UUID(i.item_id) for i in r.already_strong],
        papers_used=outcome.papers_used,
        notes=outcome.notes + list(r.notes),
    )


@router.get("/courses/{course_id}/mastery")
def get_mastery(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Mastery:
    """Per topic: BKT mastery, practice so far, exam weight and due cards."""
    course = get_owned_course(db, user, course_id)
    inputs, papers_used = study.topic_inputs(db, user.id, course.id)
    due = study.due_cards_by_topic(db, user.id, course.id, datetime.now(UTC))
    topics = [
        schemas.TopicMastery(
            topic_id=i.topic_id,
            name=i.name,
            order=i.order,
            p_known=i.mastery,
            mastered=study.is_mastered(i.mastery),
            attempts=i.attempts,
            mean_credit=round(i.credit_total / i.attempts, 3) if i.attempts else None,
            last_practised_at=i.last_practised_at,
            exam_weight=i.exam_weight,
            slide_count=len(i.slide_ids),
            hours_to_learn=i.hours_to_learn,
            due_cards=due.get(i.topic_id, 0),
        )
        for i in inputs
    ]
    return schemas.Mastery(
        course_id=course.id,
        expected_score=round(sum(t.exam_weight * t.p_known for t in topics), 4),
        mastered_topics=sum(t.mastered for t in topics),
        papers_used=papers_used,
        topics=topics,
    )

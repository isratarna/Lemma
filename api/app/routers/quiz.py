"""Quizzes: build one (a job), read it, and answer its items (graded, then the learner model
is updated). Quizzes, attempts and mistake cards belong to the student, so they are allowed
on read-only demo courses too: they never change the course itself."""

import uuid
from collections import defaultdict

from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from sqlalchemy import select

from app import schemas
from app.db import DbSession
from app.deps import (
    CurrentUser,
    ServicesDep,
    check_course_access,
    get_owned_course,
    not_found,
    require_writes_enabled,
)
from app.jobs.queue import dispatch
from app.models import Attempt, Course, Quiz, QuizItem, Topic, utcnow
from app.quiz.build import MAX_SIZE
from app.quiz.grade import (
    CORRECT_FROM,
    ItemInfo,
    course_rubric_system,
    grade_answer,
    record_attempt,
)
from app.quiz.jobs import enqueue_build
from app.rate_limit import limit_ai_requests
from app.study.cards import card_schema

router = APIRouter(tags=["quizzes"])


def _attempt_out(a: Attempt) -> schemas.AttemptOut:
    return schemas.AttemptOut(
        id=a.id,
        quiz_item_id=a.quiz_item_id,
        question_id=a.question_id,
        answer=a.answer,
        credit=a.credit,
        correct=a.credit >= CORRECT_FROM,
        method=a.method,  # type: ignore[arg-type]
        feedback=a.feedback,
        answered_at=a.answered_at,
    )


def _items(db: DbSession, quiz: Quiz) -> list[QuizItem]:
    return list(
        db.scalars(select(QuizItem).where(QuizItem.quiz_id == quiz.id).order_by(QuizItem.position))
    )


def _attempts(db: DbSession, user_id: uuid.UUID, item_ids: list[uuid.UUID]) -> dict:
    out: dict[uuid.UUID, list[Attempt]] = defaultdict(list)
    if item_ids:
        rows = db.scalars(
            select(Attempt)
            .where(Attempt.user_id == user_id, Attempt.quiz_item_id.in_(item_ids))
            .order_by(Attempt.answered_at, Attempt.id)
        )
        for a in rows:
            out[a.quiz_item_id].append(a)
    return out


def _quiz_out(db: DbSession, quiz: Quiz) -> schemas.Quiz:
    items = _items(db, quiz)
    attempts = _attempts(db, quiz.user_id, [i.id for i in items])
    out_items = []
    for item in items:
        tried = attempts.get(item.id, [])
        revealed = bool(tried)
        out_items.append(
            schemas.QuizItem(
                id=item.id,
                position=item.position,
                source=item.source,  # type: ignore[arg-type]
                question_id=item.question_id,
                prompt=item.prompt,
                marks=item.marks,
                topic_ids=[uuid.UUID(t) for t in item.topic_ids],
                answer_kind=item.answer_kind,  # type: ignore[arg-type]
                slide_ids=[uuid.UUID(s) for s in item.slide_ids],
                attempts=[_attempt_out(a) for a in tried],
                best_credit=max((a.credit for a in tried), default=None),
                reference_answer=item.reference_answer if revealed else None,
                final_answer=item.final_answer if revealed else None,
                verdict=item.verdict if revealed else None,  # type: ignore[arg-type]
            )
        )
    return schemas.Quiz(
        id=quiz.id,
        course_id=quiz.course_id,
        mode=quiz.mode,  # type: ignore[arg-type]
        size=quiz.size,
        topic_ids=[uuid.UUID(t) for t in quiz.topic_ids],
        status=quiz.status,  # type: ignore[arg-type]
        error=quiz.error,
        notes=list(quiz.notes or []),
        job_id=quiz.job_id,
        created_at=quiz.created_at,
        items=out_items,
    )


def _owned_quiz(db: DbSession, user: CurrentUser, quiz_id: uuid.UUID) -> Quiz:
    row = db.execute(
        select(Quiz, Course)
        .join(Course, Course.id == Quiz.course_id)
        .where(Quiz.id == quiz_id, Quiz.user_id == user.id)
    ).first()
    if row is None:
        raise not_found("Quiz")
    quiz, course = row
    check_course_access(user, course, write=False, what="Quiz")
    return quiz


@router.post(
    "/courses/{course_id}/quizzes",
    status_code=status.HTTP_202_ACCEPTED,
    dependencies=[Depends(limit_ai_requests)],
)
def create_quiz(
    course_id: uuid.UUID,
    body: schemas.QuizCreate,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
    background: BackgroundTasks,
) -> schemas.Quiz:
    """Start building a quiz. Poll ``GET /quizzes/{id}`` (or the job) until ``ready``."""
    require_writes_enabled(user)
    course = get_owned_course(db, user, course_id, write=False)
    wanted = list(dict.fromkeys(body.topic_ids or []))
    if wanted:
        known = set(
            db.scalars(select(Topic.id).where(Topic.course_id == course.id, Topic.id.in_(wanted)))
        )
        unknown = [str(t) for t in wanted if t not in known]
        if unknown:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown topic(s) for this course: {', '.join(unknown)}",
            )
    quiz = Quiz(
        user_id=user.id,
        course_id=course.id,
        mode=body.mode,
        size=min(body.size, MAX_SIZE),
        topic_ids=[str(t) for t in wanted],
        status="building",
        notes=[],
    )
    db.add(quiz)
    db.commit()
    job = enqueue_build(db, services, quiz)
    dispatch(services, job.id, background)
    return _quiz_out(db, quiz)


@router.get("/courses/{course_id}/quizzes")
def list_quizzes(
    course_id: uuid.UUID, db: DbSession, user: CurrentUser
) -> list[schemas.QuizSummary]:
    course = get_owned_course(db, user, course_id)
    quizzes = list(
        db.scalars(
            select(Quiz)
            .where(Quiz.course_id == course.id, Quiz.user_id == user.id)
            .order_by(Quiz.created_at.desc(), Quiz.id)
        )
    )
    items: dict[uuid.UUID, list[uuid.UUID]] = defaultdict(list)
    if quizzes:
        for quiz_id, item_id in db.execute(
            select(QuizItem.quiz_id, QuizItem.id).where(
                QuizItem.quiz_id.in_([q.id for q in quizzes])
            )
        ):
            items[quiz_id].append(item_id)
    attempts = _attempts(db, user.id, [i for ids in items.values() for i in ids])
    out = []
    for q in quizzes:
        best = [max(a.credit for a in attempts[i]) for i in items[q.id] if attempts.get(i)]
        out.append(
            schemas.QuizSummary(
                id=q.id,
                course_id=q.course_id,
                mode=q.mode,  # type: ignore[arg-type]
                size=q.size,
                status=q.status,  # type: ignore[arg-type]
                created_at=q.created_at,
                item_count=len(items[q.id]),
                answered=len(best),
                mean_credit=round(sum(best) / len(best), 3) if best else None,
            )
        )
    return out


@router.get("/quizzes/{quiz_id}")
def get_quiz(quiz_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Quiz:
    return _quiz_out(db, _owned_quiz(db, user, quiz_id))


@router.post(
    "/quizzes/{quiz_id}/items/{item_id}/attempts",
    dependencies=[Depends(limit_ai_requests)],
)
def answer_item(
    quiz_id: uuid.UUID,
    item_id: uuid.UUID,
    body: schemas.AttemptCreate,
    db: DbSession,
    user: CurrentUser,
    services: ServicesDep,
) -> schemas.AttemptResult:
    """Grade an answer, log it, update topic mastery (BKT) and, if it is wrong, add a
    mistake-bank card. Answering again is allowed; every attempt counts."""
    quiz = _owned_quiz(db, user, quiz_id)
    item = db.scalar(select(QuizItem).where(QuizItem.id == item_id, QuizItem.quiz_id == quiz.id))
    if item is None:
        raise not_found("Quiz item")
    info = ItemInfo(
        item_id=item.id,
        course_id=quiz.course_id,
        prompt=item.prompt,
        reference_answer=item.reference_answer,
        final_answer=item.final_answer,
        answer_kind=item.answer_kind,
        topic_ids=tuple(item.topic_ids),
        slide_ids=tuple(item.slide_ids),
        question_id=item.question_id,
        marks=item.marks,
    )
    system = course_rubric_system(db, quiz.course_id)
    # End the read transaction: no DB transaction stays open during the model call.
    db.commit()
    result = grade_answer(services, info, body.answer, system=system)
    now = utcnow()
    recorded = record_attempt(
        db, user_id=user.id, item=info, answer=body.answer, result=result, now=now
    )
    return schemas.AttemptResult(
        attempt=_attempt_out(recorded.attempt),
        reference_answer=info.reference_answer,
        final_answer=info.final_answer,
        knowledge=[
            schemas.KnowledgeChange(
                topic_id=k.topic_id,
                name=k.name,
                p_known_before=k.p_known_before,
                p_known_after=k.p_known_after,
                attempts=k.attempts,
            )
            for k in recorded.knowledge
        ],
        mistake_card=card_schema(recorded.card, now) if recorded.card else None,
        mistake_card_created=recorded.card_created,
    )

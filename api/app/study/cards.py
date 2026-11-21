"""Spaced-repetition cards in the database: FSRS state as JSON, ``due`` as an indexed column.

``Card.state`` is ``CardState.to_dict()`` and ``Card.due`` mirrors ``state["due"]`` so "what
is due" is an index range scan. Every review appends a ``card_reviews`` row
(``ReviewOutcome.log_dict()``), kept for fitting personal FSRS weights later.

Mistake-bank cards (``app.learning.srs.mistake_to_card``) are keyed by ``MistakeCard.card_id``
(unique per user), so catching the same mistake twice updates one card instead of adding
another.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app import schemas
from app.learning import CardState, FSRSScheduler, Grade, MistakeCard, ReviewOutcome
from app.models import Card, CardReview

SCHEDULER = FSRSScheduler()


def state_of(card: Card) -> CardState:
    return CardState.from_dict(card.state)


def upsert_mistake_card(
    session: Session, *, user_id: uuid.UUID, course_id: uuid.UUID, mistake: MistakeCard
) -> tuple[Card, bool]:
    """Add the mistake-bank card, or refresh the text of the one with the same ``card_id``.

    An existing card keeps its schedule; if it was not due yet it is brought forward to the
    new card's due time (the student just got it wrong again). Returns (card, created).
    Does not commit.
    """
    card = session.scalar(
        select(Card).where(Card.user_id == user_id, Card.card_key == mistake.card_id)
    )
    if card is None:
        card = Card(
            id=uuid.uuid4(),
            user_id=user_id,
            course_id=course_id,
            card_key=mistake.card_id,
            topic_id=_uuid(mistake.topic_id),
            front=mistake.front,
            back=mistake.back,
            source=mistake.source.value,
            document_id=_uuid(mistake.document_id),
            page=mistake.page,
            origin_id=mistake.origin_id,
            tags=list(mistake.tags),
            state=mistake.state.to_dict(),
            due=mistake.state.due,
        )
        session.add(card)
        return card, True
    card.front = mistake.front
    card.back = mistake.back
    card.origin_id = mistake.origin_id
    if mistake.state.due < card.due:
        state = state_of(card)
        moved = CardState(
            due=mistake.state.due,
            phase=state.phase,
            step=state.step,
            stability=state.stability,
            difficulty=state.difficulty,
            last_review=state.last_review,
            reps=state.reps,
            lapses=state.lapses,
        )
        card.state = moved.to_dict()
        card.due = moved.due
    return card, False


def _uuid(value: str | None) -> uuid.UUID | None:
    if not value:
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def review_card(
    session: Session, card: Card, grade: Grade, now: datetime, *, not_after: datetime | None
) -> ReviewOutcome:
    """Grade the card, store its new state and log the review. Does not commit."""
    outcome = SCHEDULER.review(state_of(card), grade, now, not_after=not_after)
    card.state = outcome.state.to_dict()
    card.due = outcome.state.due
    log = outcome.log_dict()
    session.add(
        CardReview(
            card_id=card.id,
            grade=log["grade"],
            reviewed_at=outcome.reviewed_at,
            retrievability_before=log["retrievability_before"],
            interval_seconds=log["interval_seconds"],
            due=outcome.state.due,
        )
    )
    return outcome


def intervals(card: Card, now: datetime) -> dict[str, int]:
    """Seconds until the card would be due again after each button (for "Good: 3d")."""
    preview = SCHEDULER.preview(state_of(card), now)
    return {g.name.lower(): int(o.interval.total_seconds()) for g, o in preview.items()}


def due_cards(
    session: Session, user_id: uuid.UUID, course_id: uuid.UUID, now: datetime, limit: int
) -> list[Card]:
    return list(
        session.scalars(
            select(Card)
            .where(Card.user_id == user_id, Card.course_id == course_id, Card.due <= now)
            .order_by(Card.due, Card.id)
            .limit(limit)
        )
    )


def counts(
    session: Session, user_id: uuid.UUID, course_id: uuid.UUID, now: datetime
) -> tuple[int, int, datetime | None]:
    """(cards due now, all cards, the next due time after now)."""
    where = (Card.user_id == user_id, Card.course_id == course_id)
    due = session.scalar(select(func.count(Card.id)).where(*where, Card.due <= now)) or 0
    total = session.scalar(select(func.count(Card.id)).where(*where)) or 0
    upcoming = session.scalar(select(func.min(Card.due)).where(*where, Card.due > now))
    return int(due), int(total), upcoming


def course_states(session: Session, user_id: uuid.UUID, course_id: uuid.UUID) -> list[CardState]:
    cards = session.scalars(
        select(Card).where(Card.user_id == user_id, Card.course_id == course_id)
    )
    return [state_of(c) for c in cards]


def card_schema(card: Card, now: datetime) -> schemas.Card:
    state = state_of(card)
    return schemas.Card(
        id=card.id,
        course_id=card.course_id,
        topic_id=card.topic_id,
        front=card.front,
        back=card.back,
        source=card.source,
        document_id=card.document_id,
        page=card.page,
        tags=list(card.tags or []),
        due=card.due,
        is_due=card.due <= now,
        state=schemas.CardState(
            phase=state.phase.value,
            step=state.step,
            stability=state.stability,
            difficulty=state.difficulty,
            last_review=state.last_review,
            reps=state.reps,
            lapses=state.lapses,
        ),
        intervals=intervals(card, now),  # type: ignore[arg-type]
        created_at=card.created_at,
    )

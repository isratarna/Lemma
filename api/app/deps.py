"""Shared dependencies: current user, storage, and ownership-scoped lookups."""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.config import Settings
from app.db import DbSession
from app.models import Course, Document, User
from app.services import Services
from app.storage import Storage


def ensure_dev_user(session: Session, email: str) -> User:
    user = session.scalar(select(User).where(User.email == email))
    if user is not None:
        return user
    user = User(email=email)
    session.add(user)
    try:
        session.commit()
    except IntegrityError:  # created concurrently
        session.rollback()
        user = session.scalars(select(User).where(User.email == email)).one()
    return user


def get_current_user(request: Request, db: DbSession) -> User:
    """Placeholder auth: always the single dev user.

    Replace with Supabase JWT verification later; every query below is already scoped
    by the returned user's id.
    """
    settings: Settings = request.app.state.settings
    return ensure_dev_user(db, settings.dev_user_email)


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


StorageDep = Annotated[Storage, Depends(get_storage)]


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def get_owned_course(db: Session, user: User, course_id: uuid.UUID) -> Course:
    course = db.scalar(select(Course).where(Course.id == course_id, Course.user_id == user.id))
    if course is None:
        raise not_found("Course")
    return course


def get_owned_document(db: Session, user: User, document_id: uuid.UUID) -> Document:
    document = db.scalar(
        select(Document)
        .join(Course, Document.course_id == Course.id)
        .where(Document.id == document_id, Course.user_id == user.id)
    )
    if document is None:
        raise not_found("Document")
    return document


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]

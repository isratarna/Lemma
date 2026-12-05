import uuid

from fastapi import APIRouter, status
from sqlalchemy import select

from app import schemas
from app.db import DbSession
from app.deps import CurrentUser, get_owned_course, require_writes_enabled
from app.models import Course

router = APIRouter(prefix="/courses", tags=["courses"])


@router.post("", status_code=status.HTTP_201_CREATED)
def create_course(body: schemas.CourseCreate, db: DbSession, user: CurrentUser) -> schemas.Course:
    require_writes_enabled(user)
    course = Course(user_id=user.id, title=body.title, description=body.description or None)
    db.add(course)
    db.commit()
    return schemas.Course.model_validate(course)


@router.get("")
def list_courses(db: DbSession, user: CurrentUser) -> list[schemas.Course]:
    courses = db.scalars(
        select(Course).where(Course.user_id == user.id).order_by(Course.created_at, Course.id)
    )
    return [schemas.Course.model_validate(c) for c in courses]


@router.get("/{course_id}")
def get_course(course_id: uuid.UUID, db: DbSession, user: CurrentUser) -> schemas.Course:
    return schemas.Course.model_validate(get_owned_course(db, user, course_id))


@router.patch("/{course_id}")
def update_course(
    course_id: uuid.UUID, body: schemas.CourseUpdate, db: DbSession, user: CurrentUser
) -> schemas.Course:
    course = get_owned_course(db, user, course_id, write=True)
    if body.title is not None:
        course.title = body.title
    if "description" in body.model_fields_set:
        course.description = body.description or None
    db.commit()
    return schemas.Course.model_validate(course)

"""``GET /me``: who the API thinks is signed in, plus what the frontend needs for the demo."""

import uuid
from typing import Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel

from app.auth.access import access_of
from app.config import Settings
from app.deps import CurrentUser

router = APIRouter(tags=["auth"])


class Me(BaseModel):
    #: None for an anonymous demo visitor.
    id: uuid.UUID | None
    email: str | None
    anonymous: bool
    auth_mode: Literal["dev", "supabase"]
    demo_course_ids: list[uuid.UUID]


@router.get("/me")
def me(request: Request, user: CurrentUser) -> Me:
    """The current user. Anonymous visitors get ``anonymous: true`` (only when a demo is
    configured; otherwise an anonymous call is 401)."""
    settings: Settings = request.app.state.settings
    access = access_of(user)
    anonymous = access is not None and access.anonymous
    return Me(
        id=None if anonymous else user.id,
        email=None if anonymous else user.email,
        anonymous=anonymous,
        auth_mode=settings.auth_mode,
        demo_course_ids=list(settings.demo_course_ids),
    )

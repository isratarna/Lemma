"""Shared dependencies: current user, storage, services, and access-checked lookups.

Auth (``AUTH_MODE``):

- ``dev`` (default): every request is the single dev user (``DEV_USER_EMAIL``).
- ``supabase``: ``Authorization: Bearer <Supabase access token>`` is required. The token is
  verified (``app.auth.tokens``) and the user row is created on first sight with the
  token's ``sub`` as ``users.id`` (``app.auth.users``). Errors are 401 with a JSON
  ``detail`` and a ``WWW-Authenticate: Bearer ...`` header; 503 if the signing keys can't be
  fetched.

Public demo (``DEMO_COURSE_IDS``): an anonymous GET/HEAD gets a transient user that owns
nothing, and the lookups below let any GET/HEAD read a demo course and everything in it.
Every non-read request touching a demo course is 403, whoever sends it, so the demo stays
as published.

How routers use this (all access rules live here, so new routers inherit them):

- Take ``user: CurrentUser`` and fetch the course or document through
  ``get_owned_course`` / ``get_owned_document``. Reads (GET/HEAD) on demo courses pass;
  writes on them raise 403. Not found / not yours is 404 (401 for an anonymous visitor).
- The read/write decision comes from the HTTP method. Pass ``write=False`` for a POST that
  stores nothing about the course (e.g. grading a quiz answer without saving it), or
  ``write=True`` for a GET with side effects.
- Loading some other row by id (a quiz, a question, a paper)? Join it to ``Course`` and
  filter with ``course_filter(user)``, then call ``check_course_access(user, course)``; or
  just look up its course with ``get_owned_course``.
- Never filter on ``Course.user_id == user.id`` by hand for single-resource reads: that
  skips the demo rule. Lists of "my courses" can keep doing that (anonymous users own
  nothing, so they see an empty list).
"""

import uuid
from typing import Annotated

from fastapi import Depends, HTTPException, Request, status
from sqlalchemy import ColumnElement, false, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.access import (
    SAFE_METHODS,
    Access,
    access_of,
    anonymous_user,
    attach,
)
from app.auth.tokens import AuthError, AuthUnavailable, TokenVerifier
from app.auth.users import upsert_user
from app.config import Settings
from app.db import DbSession
from app.models import Course, Document, User
from app.services import Services
from app.storage import Storage

REALM = "lemma"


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


# -- authentication ------------------------------------------------------------------------


def unauthorized(detail: str, *, error: str | None = "invalid_token") -> HTTPException:
    """401 with an RFC 6750 challenge. Raised from a dependency, so it passes through
    CORSMiddleware like any other response and keeps its CORS headers."""
    challenge = f'Bearer realm="{REALM}"'
    if error:
        challenge += f', error="{error}", error_description="{detail}"'
    return HTTPException(
        status_code=status.HTTP_401_UNAUTHORIZED,
        detail=detail,
        headers={"WWW-Authenticate": challenge},
    )


def get_token_verifier(request: Request) -> TokenVerifier:
    """One verifier (and JWKS cache) per app. Tests may set ``app.state.token_verifier``."""
    verifier = getattr(request.app.state, "token_verifier", None)
    if verifier is None:
        verifier = TokenVerifier(request.app.state.settings)
        request.app.state.token_verifier = verifier
    return verifier


def _bearer_token(request: Request) -> str | None:
    header = request.headers.get("authorization")
    if header is None:
        return None
    scheme, _, token = header.strip().partition(" ")
    token = token.strip()
    if scheme.lower() != "bearer" or not token:
        raise unauthorized("Authorization header must be 'Bearer <token>'", error="invalid_request")
    return token


def _targets_demo_course(request: Request, db: Session, demo: frozenset[uuid.UUID]) -> bool:
    """Whether an anonymous write's path names a demo course (``course_id``) or a document
    in one (``document_id``). Only used to pick 403 over 401; never grants anything."""
    params = request.path_params
    try:
        if "course_id" in params:
            return uuid.UUID(str(params["course_id"])) in demo
        if "document_id" in params:
            course_id = db.scalar(
                select(Document.course_id).where(
                    Document.id == uuid.UUID(str(params["document_id"]))
                )
            )
            return course_id in demo
    except ValueError:
        return False
    return False


_ANON_DEMO_STATELESS_POST_ROUTES = frozenset(
    {
        "/courses/{course_id}/verify-answer",
        "/documents/{document_id}/note-check/preview",
    }
)


def _is_anon_demo_stateless_post(request: Request) -> bool:
    if request.method.upper() != "POST":
        return False
    route = request.scope.get("route")
    return getattr(route, "path", None) in _ANON_DEMO_STATELESS_POST_ROUTES


def get_current_user(request: Request, db: DbSession) -> User:
    """The user making the request, with its :class:`Access` attached (see module doc)."""
    settings: Settings = request.app.state.settings
    read = request.method.upper() in SAFE_METHODS
    demo = frozenset(settings.demo_course_ids)

    if settings.auth_mode == "dev":
        user = ensure_dev_user(db, settings.dev_user_email)
        return attach(
            user,
            Access(
                anonymous=False,
                read_request=read,
                demo_course_ids=demo,
                demo_only=settings.demo_only,
            ),
        )

    token = _bearer_token(request)
    if token is None:
        if read and demo:
            return attach(
                anonymous_user(),
                Access(
                    anonymous=True,
                    read_request=True,
                    demo_course_ids=demo,
                    demo_only=settings.demo_only,
                ),
            )
        if demo and _targets_demo_course(request, db, demo):
            if _is_anon_demo_stateless_post(request):
                return attach(
                    anonymous_user(),
                    Access(
                        anonymous=True,
                        read_request=False,
                        demo_course_ids=demo,
                        demo_only=settings.demo_only,
                    ),
                )
            # The demo is read-only for everyone; say so rather than "sign in".
            raise demo_read_only()
        raise unauthorized("Not authenticated", error=None)
    try:
        claims = get_token_verifier(request).verify(token)
    except AuthError as exc:
        raise unauthorized(exc.detail, error=exc.error) from exc
    except AuthUnavailable as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Sign-in is temporarily unavailable; try again shortly.",
        ) from exc
    user = upsert_user(db, claims)
    return attach(
        user,
        Access(
            anonymous=False,
            read_request=read,
            demo_course_ids=demo,
            demo_only=settings.demo_only,
        ),
    )


CurrentUser = Annotated[User, Depends(get_current_user)]


def get_storage(request: Request) -> Storage:
    return request.app.state.storage


StorageDep = Annotated[Storage, Depends(get_storage)]


# -- access-checked lookups ----------------------------------------------------------------


def not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


def demo_read_only() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="This is a read-only demo course. Sign in and create your own course "
        "to make changes.",
    )


def _is_write(access: Access | None, write: bool | None) -> bool:
    if write is not None:
        return write
    return access is None or not access.read_request


def _missing(user: User, what: str) -> HTTPException:
    access = access_of(user)
    if access is not None and access.anonymous:
        # Same answer whether or not the id exists, so nothing leaks.
        return unauthorized("Not authenticated", error=None)
    return not_found(what)


def is_demo_course(user: User, course_id: uuid.UUID) -> bool:
    access = access_of(user)
    return access is not None and course_id in access.demo_course_ids


def demo_mode_locked() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_403_FORBIDDEN,
        detail="This deployment is in demo-only mode; uploads and edits are disabled.",
    )


def require_writes_enabled(user: User) -> None:
    access = access_of(user)
    if access is not None and access.demo_only:
        raise demo_mode_locked()


def check_course_access(
    user: User, course: Course, *, write: bool | None = None, what: str = "Course"
) -> Course:
    """Return ``course`` if this request may use it; raise 403/404 (401 anonymous) if not."""
    access = access_of(user)
    if access is not None and access.demo_only and _is_write(access, write):
        raise demo_mode_locked()
    if access is not None and course.id in access.demo_course_ids:
        if _is_write(access, write):
            raise demo_read_only()
        return course
    if course.user_id == user.id and not (access is not None and access.anonymous):
        return course
    raise _missing(user, what)


def course_filter(user: User, *, write: bool | None = None) -> ColumnElement[bool]:
    """SQL condition on ``Course`` for the courses this request may read.

    For writes it is just ownership; run ``check_course_access`` on the loaded course
    as well, so demo courses get a 403 rather than a 404.
    """
    access = access_of(user)
    owned: ColumnElement[bool] = (
        false() if access is not None and access.anonymous else (Course.user_id == user.id)
    )
    if access is not None and access.demo_course_ids and not _is_write(access, write):
        return or_(owned, Course.id.in_(access.demo_course_ids))
    return owned


def get_owned_course(
    db: Session, user: User, course_id: uuid.UUID, *, write: bool | None = None
) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise _missing(user, "Course")
    return check_course_access(user, course, write=write)


def get_owned_document(
    db: Session, user: User, document_id: uuid.UUID, *, write: bool | None = None
) -> Document:
    row = db.execute(
        select(Document, Course)
        .join(Course, Document.course_id == Course.id)
        .where(Document.id == document_id)
    ).first()
    if row is None:
        raise _missing(user, "Document")
    document, course = row
    check_course_access(user, course, write=write, what="Document")
    return document


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]

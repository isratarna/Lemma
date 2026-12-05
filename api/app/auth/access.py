"""Per-request access context: who is asking, whether the request is a read, and which
courses are public demo courses.

``deps.get_current_user`` attaches an :class:`Access` to the ``User`` it returns, and the
lookup helpers in ``app.deps`` read it. That is how every router (including ones written
later) gets demo access and the demo write ban without passing the request around.
"""

import uuid
from dataclasses import dataclass

from app.models import User

#: HTTP methods treated as reads. Anything else is a write.
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})

#: The id of the transient user for anonymous demo reads. Never stored in the database.
ANONYMOUS_USER_ID = uuid.UUID(int=0)

_ATTR = "_lemma_access"


@dataclass(frozen=True)
class Access:
    #: No credentials: a visitor reading the public demo.
    anonymous: bool
    #: The request method is a read (GET/HEAD/OPTIONS).
    read_request: bool
    demo_course_ids: frozenset[uuid.UUID]
    #: Whole deployment is locked to demo-only reads + stateless demo checks (blocks uploads).
    demo_only: bool = False


def attach(user: User, access: Access) -> User:
    # A plain (unmapped) attribute on this request's instance; SQLAlchemy ignores it.
    setattr(user, _ATTR, access)
    return user


def access_of(user: User) -> Access | None:
    """The access context, or None for a user that didn't come from get_current_user
    (then only ownership counts: no demo access, no anonymous handling)."""
    return getattr(user, _ATTR, None)


def anonymous_user() -> User:
    """A transient user for anonymous reads. It owns nothing and is never added to a session."""
    return User(id=ANONYMOUS_USER_ID, email="anonymous@demo.invalid")


def is_anonymous(user: User) -> bool:
    access = access_of(user)
    return access is not None and access.anonymous

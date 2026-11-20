"""Create or update the ``users`` row for a verified Supabase identity.

``users.id`` is the token's ``sub`` (the Supabase auth user id), so no mapping table or
migration is needed. ``users.email`` is unique and NOT NULL, which leads to two fallbacks:

- No email in the token (phone or anonymous sign-ins): a placeholder
  ``<sub>@users.marginalia.invalid`` is stored.
- The email already belongs to another row (the dev user, or a Supabase account that was
  deleted and signed up again, which gets a new ``sub``): the new identity also gets the
  placeholder, so it starts empty. It is never merged into the old row, since that would
  hand someone else's courses to whoever controls the new identity.
"""

import logging

from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.auth.tokens import Claims
from app.models import User

log = logging.getLogger(__name__)

PLACEHOLDER_DOMAIN = "users.marginalia.invalid"


def placeholder_email(claims: Claims) -> str:
    return f"{claims.sub}@{PLACEHOLDER_DOMAIN}"


def upsert_user(session: Session, claims: Claims) -> User:
    user = session.get(User, claims.sub)
    if user is not None:
        if claims.email and user.email != claims.email:
            _try_update_email(session, user, claims)
            user = session.get(User, claims.sub) or user
        return user

    candidates = [claims.email or placeholder_email(claims), placeholder_email(claims)]
    for email in dict.fromkeys(candidates):
        session.add(User(id=claims.sub, email=email))
        try:
            session.commit()
        except IntegrityError:
            session.rollback()
            existing = session.get(User, claims.sub)
            if existing is not None:  # a concurrent first request created it
                return existing
            log.warning(
                "Email of auth user %s is already used by another account; "
                "storing a placeholder email",
                claims.sub,
            )
            continue
        user = session.get(User, claims.sub)
        if user is not None:
            return user
    raise RuntimeError(f"could not create user {claims.sub}")


def _try_update_email(session: Session, user: User, claims: Claims) -> None:
    """Follow an email change made in Supabase, unless another row has that email."""
    user.email = claims.email or user.email
    try:
        session.commit()
    except IntegrityError:
        session.rollback()
        log.warning("Not updating the email of user %s: it belongs to another account", user.id)

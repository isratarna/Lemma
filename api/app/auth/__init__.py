"""Authentication (Supabase access tokens) and the public-demo access rules.

The FastAPI dependencies live in ``app.deps``; ``app.auth.router`` has ``GET /me``.
"""

from app.auth.access import ANONYMOUS_USER_ID, Access, access_of, is_anonymous
from app.auth.tokens import AuthError, AuthUnavailable, Claims, JwksCache, TokenVerifier

__all__ = [
    "ANONYMOUS_USER_ID",
    "Access",
    "AuthError",
    "AuthUnavailable",
    "Claims",
    "JwksCache",
    "TokenVerifier",
    "access_of",
    "is_anonymous",
]

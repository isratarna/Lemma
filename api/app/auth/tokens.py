"""Verify Supabase access tokens (JWTs).

Supabase signs access tokens with the project's asymmetric signing keys (ES256 or RS256,
EdDSA later), published at ``{SUPABASE_URL}/auth/v1/.well-known/jwks.json``. Older projects
sign with a shared HS256 secret; that is accepted only when ``SUPABASE_JWT_SECRET`` is set.

Checks: signature, ``aud`` (``authenticated`` by default), ``iss``
(``{SUPABASE_URL}/auth/v1``), ``exp`` with a small leeway, and a UUID ``sub``. The algorithm
is never taken from the token alone: HS256 needs the configured secret, and an asymmetric
token must use the algorithm of the JWKS key its ``kid`` names.
"""

import logging
import threading
import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

import httpx2 as httpx
import jwt

from app.config import Settings

log = logging.getLogger(__name__)

ASYMMETRIC_ALGORITHMS = frozenset({"RS256", "ES256", "EdDSA"})

#: ``fetch(url, timeout_seconds) -> parsed JSON``. Injected by tests (no network).
Fetcher = Callable[[str, float], Any]


class AuthError(Exception):
    """The request's credentials are missing or invalid (HTTP 401)."""

    def __init__(self, detail: str, *, error: str | None = "invalid_token") -> None:
        super().__init__(detail)
        self.detail = detail
        #: RFC 6750 error code for the WWW-Authenticate header (None: no credentials sent).
        self.error = error


class AuthUnavailable(Exception):
    """The signing keys could not be fetched and none are cached (HTTP 503)."""


def http_fetch(url: str, timeout: float) -> Any:
    response = httpx.get(url, timeout=timeout, headers={"Accept": "application/json"})
    response.raise_for_status()
    return response.json()


class JwksCache:
    """The project's public signing keys by ``kid``.

    Refreshed after ``ttl`` seconds, and when a token names an unknown ``kid`` (key
    rotation), at most once per ``min_refresh`` seconds. A failed refresh keeps the keys
    already cached.
    """

    def __init__(
        self,
        url: str,
        *,
        fetch: Fetcher = http_fetch,
        ttl: float = 600.0,
        min_refresh: float = 30.0,
        timeout: float = 5.0,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.url = url
        self._fetch = fetch
        self.ttl = ttl
        self.min_refresh = min_refresh
        self.timeout = timeout
        self._clock = clock
        self._keys: dict[str, jwt.PyJWK] = {}
        self._fetched_at: float | None = None
        self._attempted_at: float | None = None
        self._lock = threading.Lock()
        #: Number of fetch attempts (tests read it).
        self.fetches = 0

    def get(self, kid: str) -> jwt.PyJWK:
        with self._lock:
            now = self._clock()
            stale = self._fetched_at is None or now - self._fetched_at >= self.ttl
            if stale and self._may_fetch(now):
                self._refresh(now)
            key = self._keys.get(kid)
            if key is None and self._may_fetch(now):  # maybe the keys were rotated
                self._refresh(now)
                key = self._keys.get(kid)
            if key is None:
                if self._fetched_at is None:
                    raise AuthUnavailable("Could not fetch the auth signing keys")
                raise AuthError("Token is signed with an unknown key")
            return key

    def _may_fetch(self, now: float) -> bool:
        # Every attempt (failed or not) counts, so neither unknown kids nor an outage
        # turn into one JWKS request per API request.
        return self._attempted_at is None or now - self._attempted_at >= self.min_refresh

    def _refresh(self, now: float) -> None:
        self._attempted_at = now
        self.fetches += 1
        try:
            data = self._fetch(self.url, self.timeout)
        except Exception as exc:
            log.warning("JWKS fetch from %s failed: %s", self.url, exc)
            return
        keys = _parse_jwks(data)
        if not keys:
            log.warning("JWKS at %s has no usable signing keys", self.url)
            return
        self._keys = keys
        self._fetched_at = now


def _parse_jwks(data: Any) -> dict[str, jwt.PyJWK]:
    keys: dict[str, jwt.PyJWK] = {}
    entries = data.get("keys") if isinstance(data, dict) else None
    for entry in entries if isinstance(entries, list) else []:
        if not isinstance(entry, dict):
            continue
        kid = entry.get("kid")
        if not isinstance(kid, str) or entry.get("use", "sig") != "sig":
            continue
        try:
            key = jwt.PyJWK(entry)
        except jwt.PyJWTError as exc:
            log.warning("Skipping JWKS key %s: %s", kid, exc)
            continue
        if key.algorithm_name in ASYMMETRIC_ALGORITHMS:
            keys[kid] = key
    return keys


@dataclass(frozen=True)
class Claims:
    sub: uuid.UUID
    email: str | None
    payload: dict[str, Any] = field(repr=False)


class TokenVerifier:
    def __init__(
        self,
        settings: Settings,
        *,
        fetch: Fetcher = http_fetch,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        if not settings.supabase_url:
            raise ValueError("SUPABASE_URL is required to verify Supabase tokens")
        base = settings.supabase_url.rstrip("/")
        self.issuer = settings.supabase_jwt_issuer or f"{base}/auth/v1"
        self.audience = settings.supabase_jwt_audience
        self.leeway = settings.auth_leeway_seconds
        self.secret = settings.supabase_jwt_secret or None
        self.jwks = JwksCache(
            f"{base}/auth/v1/.well-known/jwks.json",
            fetch=fetch,
            ttl=settings.auth_jwks_cache_seconds,
            min_refresh=settings.auth_jwks_min_refresh_seconds,
            timeout=settings.auth_jwks_timeout_seconds,
            clock=clock,
        )

    def verify(self, token: str) -> Claims:
        try:
            header = jwt.get_unverified_header(token)
        except jwt.PyJWTError as exc:
            raise AuthError("Malformed token") from exc
        alg = header.get("alg")
        key: Any
        if alg == "HS256":
            if not self.secret:
                raise AuthError("Token algorithm is not accepted")
            key = self.secret
        elif alg in ASYMMETRIC_ALGORITHMS:
            kid = header.get("kid")
            if not isinstance(kid, str) or not kid:
                raise AuthError("Token has no key id")
            jwk = self.jwks.get(kid)
            if jwk.algorithm_name != alg:
                raise AuthError("Token algorithm does not match its signing key")
            key = jwk.key
        else:
            raise AuthError("Token algorithm is not accepted")

        try:
            payload = jwt.decode(
                token,
                key,
                algorithms=[alg],
                audience=self.audience,
                issuer=self.issuer,
                leeway=self.leeway,
                options={"require": ["exp", "sub", "aud", "iss"]},
            )
        except jwt.ExpiredSignatureError as exc:
            raise AuthError("Token has expired") from exc
        except jwt.InvalidAudienceError as exc:
            raise AuthError("Token audience is not accepted") from exc
        except jwt.InvalidIssuerError as exc:
            raise AuthError("Token issuer is not accepted") from exc
        except jwt.PyJWTError as exc:
            raise AuthError("Invalid token") from exc

        try:
            sub = uuid.UUID(str(payload["sub"]))
        except ValueError as exc:
            raise AuthError("Token subject is not a user id") from exc
        email = payload.get("email")
        email = email.strip().lower() if isinstance(email, str) and email.strip() else None
        return Claims(sub=sub, email=email, payload=payload)

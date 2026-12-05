"""Lightweight per-IP sliding-window rate limiter for AI/token-spending endpoints."""

import threading
import time
from collections import defaultdict, deque

from fastapi import HTTPException, Request, status

from app.config import Settings

_MINUTE = 60.0
_HOUR = 3600.0


class IPRateLimiter:
    """Thread-safe in-process sliding-window rate limiter keyed by client IP."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._hits: dict[str, deque[float]] = defaultdict(deque)

    def check(self, key: str, *, per_minute: int, per_hour: int, now: float | None = None) -> None:
        if per_minute <= 0 and per_hour <= 0:
            return
        t = time.monotonic() if now is None else now
        with self._lock:
            q = self._hits[key]
            hour_cutoff = t - _HOUR
            while q and q[0] <= hour_cutoff:
                q.popleft()
            if per_hour > 0 and len(q) >= per_hour:
                wait = max(1, int(_HOUR - (t - q[0])) + 1)
                self._deny(wait, "hourly")
            if per_minute > 0:
                min_cutoff = t - _MINUTE
                recent = [ts for ts in q if ts > min_cutoff]
                if len(recent) >= per_minute:
                    wait = max(1, int(_MINUTE - (t - recent[0])) + 1)
                    self._deny(wait, "per-minute")
            q.append(t)

    @staticmethod
    def _deny(retry_after: int, window: str) -> None:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail=f"Rate limit exceeded ({window} limit on AI requests). Try again shortly.",
            headers={"Retry-After": str(retry_after)},
        )


def client_ip(request: Request) -> str:
    """Resolve client IP from socket peer (honouring uvicorn --proxy-headers)."""
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def get_ai_limiter(request: Request) -> IPRateLimiter:
    limiter = getattr(request.app.state, "ai_rate_limiter", None)
    if limiter is None:
        limiter = IPRateLimiter()
        request.app.state.ai_rate_limiter = limiter
    return limiter


def limit_ai_requests(request: Request) -> None:
    """FastAPI dependency enforcing per-IP rate limits on token-spending endpoints."""
    settings: Settings = request.app.state.settings
    get_ai_limiter(request).check(
        client_ip(request),
        per_minute=settings.ai_rate_limit_per_minute,
        per_hour=settings.ai_rate_limit_per_hour,
    )

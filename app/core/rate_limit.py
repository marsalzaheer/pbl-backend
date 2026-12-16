"""Tiny in-memory sliding-window rate limiter used on auth endpoints."""
import time
from collections import defaultdict, deque

from fastapi import Request

from app.config import settings
from app.core.errors import AppError

_hits: dict[str, deque] = defaultdict(deque)


def reset() -> None:
    _hits.clear()


def rate_limit(limit: int = 10, window: int = 60):
    async def dep(request: Request):
        if not settings.RATE_LIMIT_ENABLED:
            return
        key = f"{request.url.path}:{request.client.host if request.client else 'x'}"
        now = time.monotonic()
        q = _hits[key]
        while q and now - q[0] > window:
            q.popleft()
        if len(q) >= limit:
            raise AppError(429, "RATE_LIMITED", "Too many requests, please slow down", {"retry_after": window})
        q.append(now)

    return dep

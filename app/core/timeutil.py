"""Time helpers. Everything is stored as naive UTC; display zone is Asia/Karachi (UTC+5, no DST).

Always call ``timeutil.utcnow()`` through the module (not ``from ... import``) so tests can freeze the clock.
"""
from datetime import datetime, timedelta, timezone

PKT_OFFSET = timedelta(hours=5)


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def to_naive_utc(dt: datetime) -> datetime:
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def to_local(dt: datetime) -> datetime:
    return dt + PKT_OFFSET


def from_local(dt: datetime) -> datetime:
    return dt - PKT_OFFSET


def iso(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    return dt.replace(microsecond=0).isoformat() + "Z"


def fmt_local(dt: datetime | None, fmt: str = "%d %b %Y, %I:%M %p") -> str:
    return to_local(dt).strftime(fmt) if dt else "-"


def parse_hhmm(value: str) -> int:
    """'08:30' -> minutes since midnight."""
    h, m = value.split(":")
    return int(h) * 60 + int(m)

import re
from datetime import datetime
from typing import Annotated

from pydantic import AfterValidator

from app.core import timeutil as tu


def _utc(dt: datetime) -> datetime:
    return tu.to_naive_utc(dt)


UTCDateTime = Annotated[datetime, AfterValidator(_utc)]  # accepts ISO strings with/without zone -> naive UTC


def normalize_plate(v: str) -> str:
    v = re.sub(r"\s+", "", v.strip().upper())
    if not re.fullmatch(r"[A-Z0-9-]{3,12}", v):
        raise ValueError("Plate number must be 3-12 letters, digits or hyphens")
    return v

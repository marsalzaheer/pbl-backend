"""Turn Beanie documents / dicts into JSON-safe structures (ids -> str, datetimes -> ISO 'Z')."""
from datetime import datetime
from decimal import Decimal
from enum import Enum

from beanie import Document
from bson import ObjectId
from pydantic import BaseModel

from app.core import timeutil as tu

HIDDEN = {"password_hash", "reset_token", "reset_expiry", "revision_id", "location"}


def serialize(obj):
    if isinstance(obj, Document):
        data = {"id": str(obj.id) if obj.id else None}
        for k, v in obj.model_dump(exclude={"id", "revision_id"}).items():
            if k in HIDDEN:
                continue
            data[k] = serialize(v)
        return data
    if isinstance(obj, BaseModel):
        return serialize(obj.model_dump())
    if isinstance(obj, dict):
        return {k: serialize(v) for k, v in obj.items() if k not in HIDDEN}
    if isinstance(obj, (list, tuple, set)):
        return [serialize(v) for v in obj]
    if isinstance(obj, ObjectId):
        return str(obj)
    if isinstance(obj, datetime):
        return tu.iso(obj)
    if isinstance(obj, Enum):
        return obj.value
    if isinstance(obj, Decimal):
        return float(obj)
    return obj


def page(items, total: int, page_no: int, size: int) -> dict:
    return {"items": serialize(items), "total": total, "page": page_no, "page_size": size}

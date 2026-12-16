from datetime import datetime
from typing import Optional

from beanie import PydanticObjectId
from pymongo import IndexModel

from app.core import timeutil as tu
from app.models.base import BaseDoc
from pydantic import Field


class Receipt(BaseDoc):
    payment_id: Optional[PydanticObjectId] = None
    booking_id: PydanticObjectId
    receipt_no: str
    breakdown: dict
    issued_at: datetime = Field(default_factory=lambda: tu.utcnow())

    class Settings:
        name = "receipts"
        indexes = [IndexModel([("receipt_no", 1)], unique=True), IndexModel([("booking_id", 1)])]

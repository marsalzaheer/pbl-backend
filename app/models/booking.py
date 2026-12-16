from datetime import datetime
from typing import Optional

from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc
from app.models.enums import BookingStatus, SlotType


class Booking(BaseDoc):
    driver_id: Optional[PydanticObjectId] = None
    vehicle_id: Optional[PydanticObjectId] = None
    plate_number: str = ""
    lot_id: PydanticObjectId
    slot_id: PydanticObjectId
    slot_type: SlotType = SlotType.STANDARD
    start_time: datetime
    end_time: datetime
    status: BookingStatus = BookingStatus.CONFIRMED
    qr_token: str
    estimated_fee: float = 0.0
    final_fee: Optional[float] = None
    amount_due: float = 0.0
    entry_time: Optional[datetime] = None
    exit_time: Optional[datetime] = None
    closed_at: Optional[datetime] = None
    is_walk_in: bool = False
    reminder_sent: bool = False
    overstay_alert_sent: bool = False

    class Settings:
        name = "bookings"
        indexes = [
            IndexModel([("slot_id", 1), ("start_time", 1), ("end_time", 1)]),
            IndexModel([("qr_token", 1)], unique=True),
            IndexModel([("driver_id", 1), ("status", 1)]),
        ]

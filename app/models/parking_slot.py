from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc
from app.models.enums import SlotStatus, SlotType


class ParkingSlot(BaseDoc):
    lot_id: PydanticObjectId
    slot_number: str
    slot_type: SlotType = SlotType.STANDARD
    status: SlotStatus = SlotStatus.FREE

    class Settings:
        name = "parking_slots"
        indexes = [IndexModel([("lot_id", 1), ("slot_number", 1)], unique=True)]

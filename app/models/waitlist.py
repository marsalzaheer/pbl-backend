from beanie import PydanticObjectId

from app.models.base import BaseDoc
from app.models.enums import SlotType


class WaitlistEntry(BaseDoc):
    lot_id: PydanticObjectId
    driver_id: PydanticObjectId
    slot_type: SlotType = SlotType.STANDARD
    notified: bool = False

    class Settings:
        name = "waitlist"

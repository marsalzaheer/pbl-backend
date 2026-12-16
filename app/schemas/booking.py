from pydantic import BaseModel, Field

from app.models.enums import SlotType
from app.schemas.common import UTCDateTime


class EstimateIn(BaseModel):
    lot_id: str
    slot_type: SlotType = SlotType.STANDARD
    start: UTCDateTime
    end: UTCDateTime


class BookingIn(BaseModel):
    lot_id: str
    vehicle_id: str
    slot_type: SlotType = SlotType.STANDARD
    start: UTCDateTime
    end: UTCDateTime


class ExtendIn(BaseModel):
    new_end: UTCDateTime


class TopupIn(BaseModel):
    amount: float = Field(gt=0)
    card_last4: str = Field(pattern=r"^\d{4}$")


class ReviewIn(BaseModel):
    rating: int = Field(ge=1, le=5)
    comment: str = Field("", max_length=500)


class WaitlistIn(BaseModel):
    slot_type: SlotType = SlotType.STANDARD

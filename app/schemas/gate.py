from pydantic import BaseModel, Field, field_validator

from app.models.enums import SlotType, VehicleType
from app.schemas.common import normalize_plate


class VerifyIn(BaseModel):
    qr_token: str | None = None
    plate: str | None = None
    lot_id: str | None = None


class GateActionIn(BaseModel):
    booking_id: str | None = None
    qr_token: str | None = None
    plate: str | None = None
    lot_id: str | None = None


class WalkInIn(BaseModel):
    plate: str
    type: VehicleType = VehicleType.CAR
    slot_type: SlotType = SlotType.STANDARD
    hours: float = Field(1, ge=0.5, le=24)
    lot_id: str | None = None
    _plate = field_validator("plate")(normalize_plate)

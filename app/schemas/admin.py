from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import Role, SlotStatus, SlotType
from app.models.pricing_rule import PeakWindow
from app.schemas.auth import _strong


class LotIn(BaseModel):
    name: str = Field(min_length=2, max_length=80)
    address: str = ""
    area: str = ""
    lat: float = Field(ge=-90, le=90)
    lng: float = Field(ge=-180, le=180)
    has_cover: bool = False
    has_ev: bool = False
    is_active: bool = True
    image_url: str | None = None
    opening_hours: str = "24/7"
    description: str = ""


class SlotGenIn(BaseModel):
    count: int = Field(ge=1, le=200)
    slot_type: SlotType = SlotType.STANDARD
    prefix: str = Field("A", max_length=4)


class SlotUpdateIn(BaseModel):
    status: SlotStatus | None = None
    slot_type: SlotType | None = None


class PricingIn(BaseModel):
    base_rate_per_hour: float = Field(gt=0, le=10000)
    peak_windows: list[PeakWindow] = []
    peak_multiplier: float = Field(1.5, ge=1, le=5)
    overstay_penalty_per_hour: float = Field(100, ge=0, le=10000)
    grace_minutes: int = Field(10, ge=0, le=120)
    ev_surcharge_per_hour: float = Field(0, ge=0, le=10000)

    @field_validator("peak_windows")
    @classmethod
    def _windows(cls, v):
        import re
        for w in v:
            if not (re.fullmatch(r"\d{2}:\d{2}", w.start) and re.fullmatch(r"\d{2}:\d{2}", w.end)):
                raise ValueError("Peak windows must use HH:MM")
        return v


class UserCreateIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    email: EmailStr
    phone: str = ""
    password: str
    role: Role = Role.attendant
    assigned_lot_id: str | None = None
    _pw = field_validator("password")(_strong)


class UserUpdateIn(BaseModel):
    role: Role | None = None
    is_active: bool | None = None
    assigned_lot_id: str | None = None
    name: str | None = None

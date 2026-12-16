from pydantic import BaseModel, Field, field_validator

from app.models.enums import VehicleType
from app.schemas.common import normalize_plate


class VehicleCreate(BaseModel):
    plate_number: str
    type: VehicleType = VehicleType.CAR
    make_model: str = Field("", max_length=60)
    _plate = field_validator("plate_number")(normalize_plate)


class VehicleUpdate(BaseModel):
    plate_number: str | None = None
    type: VehicleType | None = None
    make_model: str | None = Field(None, max_length=60)

    @field_validator("plate_number")
    @classmethod
    def _p(cls, v):
        return normalize_plate(v) if v else v

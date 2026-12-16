import re

from pydantic import BaseModel, EmailStr, Field, field_validator

from app.models.enums import VehicleType
from app.schemas.common import normalize_plate


def _strong(v: str) -> str:
    if len(v) < 8 or not re.search(r"[A-Za-z]", v) or not re.search(r"\d", v):
        raise ValueError("Password must be at least 8 characters and contain a letter and a digit")
    return v


class VehicleIn(BaseModel):
    plate_number: str
    type: VehicleType = VehicleType.CAR
    make_model: str = Field("", max_length=60)
    _plate = field_validator("plate_number")(normalize_plate)


class RegisterIn(BaseModel):
    name: str = Field(min_length=2, max_length=60)
    email: EmailStr
    phone: str = Field("", max_length=20)
    password: str
    vehicle: VehicleIn | None = None
    _pw = field_validator("password")(_strong)


class LoginIn(BaseModel):
    email: EmailStr
    password: str


class RefreshIn(BaseModel):
    refresh_token: str


class ProfileIn(BaseModel):
    name: str | None = Field(None, min_length=2, max_length=60)
    phone: str | None = Field(None, max_length=20)


class ChangePasswordIn(BaseModel):
    current_password: str
    new_password: str
    _pw = field_validator("new_password")(_strong)


class ForgotIn(BaseModel):
    email: EmailStr


class ResetIn(BaseModel):
    token: str
    new_password: str
    _pw = field_validator("new_password")(_strong)

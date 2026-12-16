from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc
from app.models.enums import VehicleType


class Vehicle(BaseDoc):
    owner_id: PydanticObjectId
    plate_number: str
    type: VehicleType = VehicleType.CAR
    make_model: str = ""

    class Settings:
        name = "vehicles"
        indexes = [IndexModel([("plate_number", 1)], unique=True)]

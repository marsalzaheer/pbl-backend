from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc


class Review(BaseDoc):
    lot_id: PydanticObjectId
    driver_id: PydanticObjectId
    driver_name: str = ""
    rating: int
    comment: str = ""

    class Settings:
        name = "reviews"
        indexes = [IndexModel([("lot_id", 1), ("driver_id", 1)], unique=True)]

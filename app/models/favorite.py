from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc


class Favorite(BaseDoc):
    driver_id: PydanticObjectId
    lot_id: PydanticObjectId

    class Settings:
        name = "favorites"
        indexes = [IndexModel([("driver_id", 1), ("lot_id", 1)], unique=True)]

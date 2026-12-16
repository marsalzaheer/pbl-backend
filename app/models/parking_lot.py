from datetime import datetime
from typing import Optional

from pymongo import GEOSPHERE, IndexModel

from app.config import settings
from app.models.base import BaseDoc


class ParkingLot(BaseDoc):
    name: str
    address: str = ""
    area: str = ""
    lat: float
    lng: float
    location: dict = {}
    has_cover: bool = False
    has_ev: bool = False
    rating_avg: float = 0.0
    rating_count: int = 0
    is_active: bool = True
    image_url: Optional[str] = None
    opening_hours: str = "24/7"
    description: str = ""
    last_full_alert_at: Optional[datetime] = None

    def sync_location(self) -> None:
        self.location = {"type": "Point", "coordinates": [self.lng, self.lat]}

    class Settings:
        name = "parking_lots"
        indexes = [] if settings.use_mock_db or settings.APP_ENV == "test" else [IndexModel([("location", GEOSPHERE)])]

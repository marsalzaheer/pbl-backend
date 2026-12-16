from beanie import PydanticObjectId
from pydantic import BaseModel
from pymongo import IndexModel

from app.models.base import BaseDoc


class PeakWindow(BaseModel):
    start: str = "08:00"
    end: str = "11:00"


def default_windows() -> list[PeakWindow]:
    return [PeakWindow(start="08:00", end="11:00"), PeakWindow(start="17:00", end="20:00")]


class PricingRule(BaseDoc):
    lot_id: PydanticObjectId
    base_rate_per_hour: float = 100.0
    peak_windows: list[PeakWindow] = []
    peak_multiplier: float = 1.5
    overstay_penalty_per_hour: float = 100.0
    grace_minutes: int = 10
    ev_surcharge_per_hour: float = 0.0

    class Settings:
        name = "pricing_rules"
        indexes = [IndexModel([("lot_id", 1)], unique=True)]

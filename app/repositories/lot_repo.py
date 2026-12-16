from beanie import PydanticObjectId

from app.models.parking_lot import ParkingLot
from app.models.parking_slot import ParkingSlot
from app.models.pricing_rule import PricingRule


class LotRepository:
    @staticmethod
    async def get(lot_id) -> ParkingLot | None:
        try:
            return await ParkingLot.get(PydanticObjectId(str(lot_id)))
        except Exception:
            return None

    @staticmethod
    async def all(active_only: bool = True) -> list[ParkingLot]:
        return await ParkingLot.find({"is_active": True} if active_only else {}).to_list()

    @staticmethod
    async def many(ids) -> list[ParkingLot]:
        return await ParkingLot.find({"_id": {"$in": list(ids)}}).to_list()


class SlotRepository:
    @staticmethod
    async def get(slot_id) -> ParkingSlot | None:
        try:
            return await ParkingSlot.get(PydanticObjectId(str(slot_id)))
        except Exception:
            return None

    @staticmethod
    async def by_lot(lot_id, slot_type: str | None = None) -> list[ParkingSlot]:
        q = {"lot_id": lot_id}
        if slot_type:
            q["slot_type"] = slot_type
        slots = await ParkingSlot.find(q).to_list()
        return sorted(slots, key=lambda s: _natural(s.slot_number))

    @staticmethod
    async def all() -> list[ParkingSlot]:
        return await ParkingSlot.find({}).to_list()

    @staticmethod
    async def count_by_lot(lot_id) -> int:
        return await ParkingSlot.find({"lot_id": lot_id}).count()


class PricingRuleRepository:
    @staticmethod
    async def by_lot(lot_id) -> PricingRule | None:
        return await PricingRule.find_one({"lot_id": lot_id})


def _natural(s: str):
    import re
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]

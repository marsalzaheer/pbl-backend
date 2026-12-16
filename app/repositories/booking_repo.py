from datetime import datetime

from beanie import PydanticObjectId

from app.models.booking import Booking
from app.models.enums import ACTIVE_STATUSES


class BookingRepository:
    @staticmethod
    async def get(bid) -> Booking | None:
        try:
            return await Booking.get(PydanticObjectId(str(bid)))
        except Exception:
            return None

    @staticmethod
    async def by_token(token: str) -> Booking | None:
        return await Booking.find_one({"qr_token": token})

    @staticmethod
    async def conflicts_on_slot(slot_id, start: datetime, end: datetime, exclude_id=None) -> list[Booking]:
        q = {"slot_id": slot_id, "status": {"$in": ACTIVE_STATUSES}, "start_time": {"$lt": end}, "end_time": {"$gt": start}}
        if exclude_id is not None:
            q["_id"] = {"$ne": exclude_id}
        return await Booking.find(q).to_list()

    @staticmethod
    async def conflicts_in_lot(lot_id, start: datetime, end: datetime) -> list[Booking]:
        q = {"lot_id": lot_id, "status": {"$in": ACTIVE_STATUSES}, "start_time": {"$lt": end}, "end_time": {"$gt": start}}
        return await Booking.find(q).to_list()

    @staticmethod
    async def vehicle_overlap(vehicle_id, start: datetime, end: datetime, exclude_id=None) -> Booking | None:
        q = {"vehicle_id": vehicle_id, "status": {"$in": ACTIVE_STATUSES}, "start_time": {"$lt": end}, "end_time": {"$gt": start}}
        if exclude_id is not None:
            q["_id"] = {"$ne": exclude_id}
        return await Booking.find_one(q)

    @staticmethod
    async def active_for_slot(slot_id) -> list[Booking]:
        return await Booking.find({"slot_id": slot_id, "status": {"$in": ACTIVE_STATUSES}}).sort("start_time").to_list()

    @staticmethod
    async def active_for_vehicle(vehicle_id) -> Booking | None:
        return await Booking.find_one({"vehicle_id": vehicle_id, "status": {"$in": ACTIVE_STATUSES}})

    @staticmethod
    async def list_for_driver(driver_id, statuses=None, start_from=None, start_to=None, page=1, size=50):
        q: dict = {"driver_id": driver_id}
        if statuses:
            q["status"] = {"$in": statuses}
        if start_from or start_to:
            q["start_time"] = {}
            if start_from:
                q["start_time"]["$gte"] = start_from
            if start_to:
                q["start_time"]["$lte"] = start_to
        cur = Booking.find(q)
        total = await cur.count()
        items = await cur.sort("-start_time").skip((page - 1) * size).limit(size).to_list()
        return items, total

    @staticmethod
    async def find(query: dict, sort: str = "-start_time", limit: int = 0) -> list[Booking]:
        cur = Booking.find(query).sort(sort)
        if limit:
            cur = cur.limit(limit)
        return await cur.to_list()

    @staticmethod
    async def count(query: dict) -> int:
        return await Booking.find(query).count()

    @staticmethod
    async def paginate(query: dict, page: int, size: int):
        cur = Booking.find(query)
        total = await cur.count()
        items = await cur.sort("-start_time").skip((page - 1) * size).limit(size).to_list()
        return items, total

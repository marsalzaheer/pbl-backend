"""Overlap detection and slot picking (rule: start < other.end AND end > other.start)."""
from datetime import timedelta

from app.core import timeutil as tu
from app.models.enums import SlotStatus
from app.models.parking_slot import ParkingSlot
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import SlotRepository


class ConflictChecker:
    @staticmethod
    async def has_conflict(slot_id, start, end, exclude_id=None) -> bool:
        return bool(await BookingRepository.conflicts_on_slot(slot_id, start, end, exclude_id))

    @staticmethod
    async def pick_slot(lot_id, slot_type: str, start, end) -> ParkingSlot | None:
        """Best non-maintenance slot of the type with no overlapping booking, else None.

        Preference: empty slots first, then slots whose current car is due out on time, and only as a last
        resort a slot where an overstaying car is still parked (it may not have left by ``start``).
        Within a tier the lowest slot number wins. Bookings starting within 30 minutes never get an occupied slot.
        """
        slot_type = getattr(slot_type, "value", slot_type)
        slots = await SlotRepository.by_lot(lot_id, slot_type)
        busy = {b.slot_id for b in await BookingRepository.conflicts_in_lot(lot_id, start, end)}
        now = tu.utcnow()
        immediate = start <= now + timedelta(minutes=30)
        overstaying = {b.slot_id for b in await BookingRepository.find(
            {"lot_id": lot_id, "status": "CHECKED_IN", "end_time": {"$lte": now}})}
        best, best_tier = None, 3
        for s in slots:
            status = getattr(s.status, "value", s.status)
            if status == SlotStatus.MAINTENANCE.value or s.id in busy:
                continue
            occupied = status == SlotStatus.OCCUPIED.value
            if immediate and occupied:  # e.g. an overstaying vehicle is still there
                continue
            tier = 2 if s.id in overstaying else 1 if occupied else 0
            if tier < best_tier:
                best, best_tier = s, tier
                if tier == 0:
                    break
        return best

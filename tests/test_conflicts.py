import asyncio
from datetime import timedelta

import pytest

from app.models.enums import SlotStatus
from app.services.conflict_checker import ConflictChecker
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window


@pytest.mark.parametrize("a,b,conflict", [
    ((10, 12), (11, 13), True),   # partial overlap
    ((10, 12), (9, 11), True),
    ((10, 14), (11, 12), True),   # contained
    ((10, 11), (11, 12), False),  # adjacent [10,11) / [11,12) allowed
    ((10, 11), (12, 13), False),
    ((10, 12), (10, 12), True),   # identical
])
async def test_overlap_matrix(a, b, conflict):
    from datetime import datetime
    from app.models.booking import Booking
    d, v, lot, slots = await setup_driver_lot(slots=1)
    base = datetime(2031, 5, 5, 0, 0)
    mk = lambda h: base + timedelta(hours=h)
    await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slots[0].id, start_time=mk(a[0]), end_time=mk(a[1]),
                  qr_token="t1", estimated_fee=1).insert()
    assert await ConflictChecker.has_conflict(slots[0].id, mk(b[0]), mk(b[1])) is conflict


async def test_cancelled_booking_does_not_block_slot():
    from datetime import datetime
    from app.models.booking import Booking
    d, v, lot, slots = await setup_driver_lot(slots=1)
    s = datetime(2031, 5, 5, 10)
    await Booking(driver_id=d.id, vehicle_id=v.id, lot_id=lot.id, slot_id=slots[0].id, start_time=s, end_time=s + timedelta(hours=2), status="CANCELLED", qr_token="t2",
                  estimated_fee=1).insert()
    assert await ConflictChecker.has_conflict(slots[0].id, s, s + timedelta(hours=1)) is False


async def test_pick_slot_skips_maintenance_and_returns_lowest_number():
    d, v, lot, slots = await setup_driver_lot(slots=3)
    slots[0].status = SlotStatus.MAINTENANCE
    await slots[0].save()
    s, e = window(120, 1)
    picked = await ConflictChecker.pick_slot(lot.id, "STANDARD", s, e)
    assert picked.slot_number == "A02"


async def test_no_slot_returns_409_with_waitlist_hint(client):
    d1, v1, lot, _ = await setup_driver_lot(slots=1)
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    s, e = window(120, 2)
    assert (await book(client, d1, lot, v1, s, e)).status_code == 201
    r = await book(client, d2, lot, v2, s + timedelta(minutes=30), e)
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "NO_SLOT_AVAILABLE" and err["details"]["can_join_waitlist"] is True


async def test_adjacent_bookings_on_same_slot_allowed(client):
    d1, v1, lot, _ = await setup_driver_lot(slots=1)
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    s, e = window(120, 1)
    assert (await book(client, d1, lot, v1, s, e)).status_code == 201
    assert (await book(client, d2, lot, v2, e, e + timedelta(hours=1))).status_code == 201


async def test_concurrent_bookings_for_last_slot_only_one_wins(client):
    lot, _ = await make_lot(slots=1)
    drivers = [await make_user() for _ in range(6)]
    vehicles = [await make_vehicle(d) for d in drivers]
    s, e = window(90, 2)
    results = await asyncio.gather(*[book(client, d, lot, v, s, e) for d, v in zip(drivers, vehicles)])
    codes = sorted(r.status_code for r in results)
    assert codes.count(201) == 1 and codes.count(409) == 5
    # only the winner was charged
    from app.models.user import User
    charged = [u for u in await User.find({"role": "driver"}).to_list() if u.wallet_balance < 5000]
    assert len(charged) == 1


async def _occupy(d, v, lot, slot, ends_in_min, n):
    """Mark ``slot`` occupied by a checked-in car whose booking ends ``ends_in_min`` from now (negative = overstaying)."""
    from app.core import timeutil as tu
    from app.models.booking import Booking
    now = tu.utcnow().replace(microsecond=0)
    await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slot.id, start_time=now - timedelta(hours=2),
                  end_time=now + timedelta(minutes=ends_in_min), status="CHECKED_IN", qr_token=f"occ{n}", estimated_fee=1).insert()
    slot.status = SlotStatus.OCCUPIED
    await slot.save()


async def test_pick_slot_avoids_slot_with_overstaying_car_for_later_booking():
    d, v, lot, slots = await setup_driver_lot(slots=3)
    await _occupy(d, v, lot, slots[0], -25, 1)  # A01: car overstaying by 25 min
    await _occupy(d, v, lot, slots[1], 30, 2)   # A02: car due out in 30 min
    s, e = window(120, 1)
    assert (await ConflictChecker.pick_slot(lot.id, "STANDARD", s, e)).slot_number == "A03"  # empty slot first


async def test_pick_slot_prefers_on_time_car_over_overstaying_car():
    d, v, lot, slots = await setup_driver_lot(slots=2)
    await _occupy(d, v, lot, slots[0], -25, 1)
    await _occupy(d, v, lot, slots[1], 30, 2)
    s, e = window(120, 1)
    assert (await ConflictChecker.pick_slot(lot.id, "STANDARD", s, e)).slot_number == "A02"


async def test_pick_slot_overstaying_slot_is_last_resort_and_never_immediate():
    d, v, lot, slots = await setup_driver_lot(slots=1)
    await _occupy(d, v, lot, slots[0], -25, 1)
    s, e = window(120, 1)
    assert (await ConflictChecker.pick_slot(lot.id, "STANDARD", s, e)).slot_number == "A01"
    s, e = window(10, 1)
    assert await ConflictChecker.pick_slot(lot.id, "STANDARD", s, e) is None


async def test_availability_matches_pick_slot_for_occupied_bays():
    """The lot page must not advertise a bay the booking engine will refuse (car still parked, stay starts soon)."""
    from app.services.lot_service import LotService
    d, v, lot, slots = await setup_driver_lot(slots=1)
    await _occupy(d, v, lot, slots[0], -25, 1)
    s, e = window(10, 1)
    assert (await LotService.availability(lot.id, s, e))["available_by_type"].get("STANDARD", 0) == 0
    s, e = window(120, 1)
    assert (await LotService.availability(lot.id, s, e))["available_by_type"]["STANDARD"] == 1

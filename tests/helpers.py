from datetime import timedelta

from app.core import timeutil as tu
from app.core.security import create_access_token, hash_password
from app.models.enums import BookingStatus, Role, SlotType
from app.models.parking_lot import ParkingLot
from app.models.parking_slot import ParkingSlot
from app.models.pricing_rule import PeakWindow, PricingRule
from app.models.user import User
from app.models.vehicle import Vehicle

_n = {"u": 0, "p": 0}


async def make_user(role="driver", balance=5000.0, email=None, lot=None, password="Pass@1234", name=None) -> User:
    _n["u"] += 1
    u = User(name=name or f"User {_n['u']}", email=email or f"user{_n['u']}@test.pk", phone="0300", password_hash=hash_password(password),
             role=Role(role), wallet_balance=balance, assigned_lot_id=lot.id if lot else None)
    await u.insert()
    return u


async def make_lot(name="Test Lot", slots=3, rate=100.0, windows=None, slot_type=SlotType.STANDARD, area="Rawalpindi", lat=33.60, lng=73.05,
                   covered=False, ev=False, grace=10, penalty=100.0, multiplier=1.5, ev_surcharge=0.0, rating=0.0):
    lot = ParkingLot(name=name, address="Test Road", area=area, lat=lat, lng=lng, has_cover=covered, has_ev=ev, rating_avg=rating)
    lot.sync_location()
    await lot.insert()
    sl = [ParkingSlot(lot_id=lot.id, slot_number=f"A{i:02d}", slot_type=slot_type) for i in range(1, slots + 1)]
    await ParkingSlot.insert_many(sl)
    await PricingRule(lot_id=lot.id, base_rate_per_hour=rate, peak_windows=[PeakWindow(**w) for w in (windows or [])], peak_multiplier=multiplier,
                      overstay_penalty_per_hour=penalty, grace_minutes=grace, ev_surcharge_per_hour=ev_surcharge).insert()
    return lot, await ParkingSlot.find({"lot_id": lot.id}).to_list()


async def make_vehicle(user, plate=None, vtype="CAR") -> Vehicle:
    _n["p"] += 1
    v = Vehicle(owner_id=user.id, plate_number=plate or f"TST-{1000 + _n['p']}", type=vtype, make_model="Test Car")
    await v.insert()
    return v


def auth(user) -> dict:
    """Bearer header signed with the REAL clock (tests freeze tu.utcnow, but JWT validation uses wall time)."""
    import jwt
    from datetime import datetime, timezone
    from app.config import settings
    now = datetime.now(timezone.utc)
    tok = jwt.encode({"sub": str(user.id), "type": "access", "iat": now, "exp": now + timedelta(hours=1)}, settings.JWT_SECRET, algorithm="HS256")
    return {"Authorization": f"Bearer {tok}"}


def iso(dt) -> str:
    return dt.replace(microsecond=0).isoformat() + "Z"


def window(start_in_min: int, hours: float = 2, base=None):
    s = (base or tu.utcnow()).replace(microsecond=0) + timedelta(minutes=start_in_min)
    return s, s + timedelta(hours=hours)


async def book(client, user, lot, vehicle, start, end, slot_type="STANDARD"):
    return await client.post("/api/v1/bookings", headers=auth(user), json={
        "lot_id": str(lot.id), "vehicle_id": str(vehicle.id), "slot_type": slot_type, "start": iso(start), "end": iso(end)})


async def setup_driver_lot(**lot_kw):
    """Convenience: (driver, vehicle, lot, slots)."""
    d = await make_user(balance=lot_kw.pop("balance", 5000.0))
    v = await make_vehicle(d)
    lot, slots = await make_lot(**lot_kw)
    return d, v, lot, slots

from datetime import timedelta

from app.models.booking import Booking
from app.models.enums import SlotStatus
from app.models.parking_slot import ParkingSlot
from app.models.user import User
from app.services.email_service import EmailService
from app.services.scheduler import Scheduler
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"


async def test_create_booking_prepays_estimate_and_issues_qr(client):
    d, v, lot, slots = await setup_driver_lot(rate=100)
    s, e = window(120, 2)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 201
    b = r.json()
    assert b["estimated_fee"] == 200 and b["status"] == "CONFIRMED" and b["lot_name"] == "Test Lot" and "." in b["qr_token"]
    assert (await User.get(d.id)).wallet_balance == 4800
    qr = await client.get(f"{API}/bookings/{b['id']}/qr", headers=auth(d))
    assert qr.status_code == 200 and qr.headers["content-type"] == "image/png" and qr.content[:4] == b"\x89PNG"


async def test_confirmation_email_embeds_qr(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    mail = next(m for m in EmailService.sent if m["template"] == "booking_confirmed")
    assert mail["has_qr"] and "data:image/png;base64," in mail["html"] and "Test Lot" in mail["html"]


async def test_insufficient_funds_returns_402_and_no_booking(client):
    d, v, lot, _ = await setup_driver_lot(balance=50)
    s, e = window(120, 2)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 402
    err = r.json()["error"]
    assert err["code"] == "INSUFFICIENT_FUNDS" and err["details"]["required"] == 200 and err["details"]["balance"] == 50
    assert await Booking.find({}).count() == 0


async def test_validation_rules(client):
    d, v, lot, _ = await setup_driver_lot()
    now = window(0, 1)[0]
    assert (await book(client, d, lot, v, now - timedelta(hours=2), now - timedelta(hours=1))).json()["error"]["code"] == "INVALID_TIME"
    assert (await book(client, d, lot, v, now + timedelta(hours=1), now + timedelta(hours=1))).status_code == 400   # end == start
    assert (await book(client, d, lot, v, now + timedelta(hours=1), now + timedelta(hours=1, minutes=10))).json()["error"]["code"] == "INVALID_DURATION"
    assert (await book(client, d, lot, v, now + timedelta(hours=1), now + timedelta(hours=30))).json()["error"]["code"] == "INVALID_DURATION"


async def test_cannot_book_with_someone_elses_vehicle(client):
    d, v, lot, _ = await setup_driver_lot()
    other = await make_user()
    s, e = window(120, 1)
    r = await book(client, other, lot, v, s, e)
    assert r.status_code == 404 and r.json()["error"]["code"] == "VEHICLE_NOT_FOUND"


async def test_same_vehicle_cannot_double_book(client):
    d, v, lot, _ = await setup_driver_lot(slots=3)
    s, e = window(120, 2)
    assert (await book(client, d, lot, v, s, e)).status_code == 201
    r = await book(client, d, lot, v, s + timedelta(minutes=30), e + timedelta(hours=1))
    assert r.status_code == 409 and r.json()["error"]["code"] == "VEHICLE_ALREADY_BOOKED"


async def test_cancel_with_full_refund_when_60_minutes_before_start(client):
    d, v, lot, slots = await setup_driver_lot(rate=100)
    s, e = window(180, 2)
    bid = (await book(client, d, lot, v, s, e)).json()["id"]
    prev = await client.get(f"{API}/bookings/{bid}/cancel-preview", headers=auth(d))
    assert prev.json()["refund_percent"] == 100 and prev.json()["refund_amount"] == 200
    r = await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(d))
    assert r.status_code == 200 and r.json()["refund_amount"] == 200 and r.json()["booking"]["status"] == "CANCELLED"
    assert (await User.get(d.id)).wallet_balance == 5000
    assert any(m["template"] == "booking_cancelled" for m in EmailService.sent)


async def test_cancel_inside_60_minutes_refunds_80_percent(client):
    d, v, lot, slots = await setup_driver_lot(rate=100)
    s, e = window(30, 2)
    bid = (await book(client, d, lot, v, s, e)).json()["id"]
    r = await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(d))
    assert r.json()["refund_percent"] == 80 and r.json()["refund_amount"] == 160
    assert (await User.get(d.id)).wallet_balance == 4960
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.FREE


async def test_cannot_cancel_twice_or_someone_elses(client):
    d, v, lot, _ = await setup_driver_lot()
    other = await make_user()
    s, e = window(180, 1)
    bid = (await book(client, d, lot, v, s, e)).json()["id"]
    assert (await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(other))).status_code == 403
    assert (await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(d))).status_code == 200
    assert (await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(d))).status_code == 409


async def test_extend_booking_charges_difference(client):
    d, v, lot, _ = await setup_driver_lot(rate=100)
    s, e = window(180, 2)
    b = (await book(client, d, lot, v, s, e)).json()
    new_end = e + timedelta(hours=1)
    prev = await client.post(f"{API}/bookings/{b['id']}/extend-preview", headers=auth(d), json={"new_end": iso(new_end)})
    assert prev.json()["extra"] == 100
    r = await client.post(f"{API}/bookings/{b['id']}/extend", headers=auth(d), json={"new_end": iso(new_end)})
    assert r.status_code == 200 and r.json()["estimated_fee"] == 300
    assert (await User.get(d.id)).wallet_balance == 4700


async def test_extend_conflicts_with_next_booking(client):
    d1, v1, lot, _ = await setup_driver_lot(slots=1)
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    s, e = window(180, 1)
    b1 = (await book(client, d1, lot, v1, s, e)).json()
    assert (await book(client, d2, lot, v2, e, e + timedelta(hours=1))).status_code == 201
    r = await client.post(f"{API}/bookings/{b1['id']}/extend", headers=auth(d1), json={"new_end": iso(e + timedelta(minutes=30))})
    assert r.status_code == 409 and r.json()["error"]["code"] == "EXTENSION_CONFLICT"
    assert (await User.get(d1.id)).wallet_balance == 4900  # not charged


async def test_extend_over_24_hours_rejected(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(180, 20)
    b = (await book(client, d, lot, v, s, e)).json()
    r = await client.post(f"{API}/bookings/{b['id']}/extend", headers=auth(d), json={"new_end": iso(s + timedelta(hours=25))})
    assert r.status_code == 400


async def test_no_show_expires_booking_keeps_one_hour_and_refunds_rest(client, clock):
    d, v, lot, slots = await setup_driver_lot(rate=100)
    s, e = window(10, 3, clock.now)
    h = auth(d)
    await book(client, d, lot, v, s, e)  # estimate 300
    clock.advance(minutes=26)  # now = start + 16 min
    n = await Scheduler.no_show_sweep()
    assert n == 1
    b = await Booking.find_one({})
    assert b.status == "EXPIRED" and b.final_fee == 100
    assert (await User.get(d.id)).wallet_balance == 4900  # paid 300, refunded 200
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.FREE
    assert any("no-show" in m["subject"].lower() for m in EmailService.sent)
    assert await Scheduler.no_show_sweep() == 0  # idempotent


async def test_booking_lists_by_bucket(client):
    d, v, lot, _ = await setup_driver_lot(slots=3)
    v2 = await make_vehicle(d)
    s, e = window(180, 1)
    b1 = (await book(client, d, lot, v, s, e)).json()
    await book(client, d, lot, v2, s + timedelta(hours=4), e + timedelta(hours=4))
    await client.post(f"{API}/bookings/{b1['id']}/cancel", headers=auth(d))
    up = (await client.get(f"{API}/bookings?bucket=upcoming", headers=auth(d))).json()
    hist = (await client.get(f"{API}/bookings?bucket=history", headers=auth(d))).json()
    assert up["total"] == 1 and hist["total"] == 1 and hist["items"][0]["status"] == "CANCELLED"

"""Gate console: verify / check-in / check-out / walk-in / collect (F3 + F4)."""
from datetime import timedelta

from app.models.booking import Booking
from app.models.enums import SlotStatus
from app.models.parking_slot import ParkingSlot
from app.models.payment import Payment
from app.models.user import User
from app.services.email_service import EmailService
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"


async def prepared(clock, rate=100, balance=5000, hours=2, start_in=10, **kw):
    d, v, lot, slots = await setup_driver_lot(rate=rate, balance=balance, **kw)
    att = await make_user("attendant", lot=lot)
    s, e = window(start_in, hours, clock.now)
    b = (await book_(d, lot, v, s, e))
    return d, v, lot, slots, att, b


async def book_(d, lot, v, s, e):
    import httpx
    from app.main import app
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as c:
        r = await book(c, d, lot, v, s, e)
    assert r.status_code == 201, r.text
    return r.json()


async def test_verify_rejects_tampered_qr(client, clock):
    d, v, lot, slots, att, b = await prepared(clock)
    token = b["qr_token"][:-1] + ("0" if b["qr_token"][-1] != "0" else "1")
    r = await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": token})
    assert r.status_code == 422 and r.json()["error"]["code"] == "INVALID_QR"
    assert (await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": "garbage"})).status_code == 422


async def test_verify_rejects_ticket_from_another_lot(client, clock):
    d, v, lot, slots, att, b = await prepared(clock)
    other_lot, _ = await make_lot(name="Other")
    other_att = await make_user("attendant", lot=other_lot)
    r = await client.post(f"{API}/gate/verify", headers=auth(other_att), json={"qr_token": b["qr_token"]})
    assert r.status_code == 400 and r.json()["error"]["code"] == "WRONG_LOT"


async def test_verify_too_early(client, clock):
    d, v, lot, slots, att, b = await prepared(clock, start_in=90)
    r = await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "TOO_EARLY"


async def test_verify_and_check_in_marks_slot_occupied(client, clock):
    d, v, lot, slots, att, b = await prepared(clock)
    ver = await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert ver.status_code == 200 and ver.json()["can_check_in"] and ver.json()["driver"]["name"] == d.name
    r = await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert r.status_code == 200 and r.json()["booking"]["status"] == "CHECKED_IN"
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.OCCUPIED
    again = await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert again.status_code == 409


async def test_check_out_on_time_no_extra_charge_and_receipt(client, clock):
    d, v, lot, slots, att, b = await prepared(clock, hours=2, start_in=5)
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.advance(minutes=125)  # exit exactly at booked end
    r = await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert r.status_code == 200
    body = r.json()
    assert body["breakdown"]["total"] == 200 and body["breakdown"]["settlement"] == 0 and body["amount_due"] == 0
    assert body["receipt_no"].startswith("SP-")
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.FREE
    mail = next(m for m in EmailService.sent if m["template"] == "receipt")
    assert mail["attachments"] == [f"{body['receipt_no']}.pdf"]


async def test_overstay_settlement_charged_to_wallet(client, clock):
    """Booked 2h (Rs 200) but leaves 30 min late: base 250 + penalty 100 = 350 -> settlement +150."""
    d, v, lot, slots, att, b = await prepared(clock, rate=100, hours=2, start_in=10)
    h_att, h_driver = auth(att), auth(d)
    await client.post(f"{API}/gate/check-in", headers=h_att, json={"qr_token": b["qr_token"]})
    clock.advance(minutes=10 + 120 + 30)
    r = await client.post(f"{API}/gate/check-out", headers=h_att, json={"qr_token": b["qr_token"]})
    bd = r.json()["breakdown"]
    assert bd["minutes_billed"] == 150 and bd["overstay_penalty"] == 100 and bd["total"] == 350 and bd["settlement"] == 150
    assert (await User.get(d.id)).wallet_balance == 5000 - 200 - 150
    assert (await Payment.find_one({"type": "SETTLEMENT"})).amount == 150
    pdf = await client.get(f"{API}/bookings/{b['id']}/receipt.pdf", headers=h_driver)
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")


async def test_worked_example_end_to_end_300_475_175(client, clock):
    """Rate 100/h, peak 17:00-20:00 x1.5, penalty 100/h, grace 10 -> 300 / 475 / +175 (spec section 6.2)."""
    from datetime import datetime
    clock.now = datetime(2026, 12, 10, 11, 55)  # 16:55 PKT
    d, v, lot, slots = await setup_driver_lot(rate=100, balance=1000, windows=[{"start": "17:00", "end": "20:00"}], penalty=100, grace=10)
    att = await make_user("attendant", lot=lot)
    s = datetime(2026, 12, 10, 12, 0)  # 17:00 PKT
    b = await book_(d, lot, v, s, s + timedelta(hours=2))
    assert b["estimated_fee"] == 300
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.now = datetime(2026, 12, 10, 14, 30)  # 19:30 PKT
    r = await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
    bd = r.json()["breakdown"]
    assert bd["total"] == 475 and bd["settlement"] == 175
    assert (await User.get(d.id)).wallet_balance == 1000 - 300 - 175


async def test_collect_at_gate_when_wallet_cannot_cover_settlement(client, clock):
    d, v, lot, slots, att, b = await prepared(clock, rate=100, balance=200, hours=2, start_in=10)  # wallet is exactly the prepaid amount
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.advance(minutes=10 + 120 + 30)
    r = await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert r.json()["collect_at_gate"] is True and r.json()["amount_due"] == 150
    assert (await User.get(d.id)).wallet_balance == 0  # never negative
    c = await client.post(f"{API}/gate/{b['id']}/collect", headers=auth(att))
    assert c.status_code == 200 and c.json()["collected"] == 150
    assert (await client.post(f"{API}/gate/{b['id']}/collect", headers=auth(att))).status_code == 409
    assert (await Booking.get(b["id"])).amount_due == 0


async def test_used_ticket_cannot_be_reused(client, clock):
    d, v, lot, slots, att, b = await prepared(clock, start_in=5)
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
    r = await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": b["qr_token"]})
    assert r.status_code == 409 and r.json()["error"]["code"] == "ALREADY_USED"


async def test_walk_in_creates_checked_in_booking_and_checkout_by_plate(client, clock):
    lot, slots = await make_lot(slots=2, rate=100)
    att = await make_user("attendant", lot=lot)
    r = await client.post(f"{API}/gate/walk-in", headers=auth(att), json={"plate": "wlk 111", "type": "CAR", "slot_type": "STANDARD", "hours": 1})
    assert r.status_code == 201 and r.json()["fee"] == 100 and r.json()["booking"]["is_walk_in"]
    st = (await client.get(f"{API}/gate/lot-status", headers=auth(att))).json()
    assert st["counts"]["occupied"] == 1 and st["lot"]["name"] == "Test Lot"
    dup = await client.post(f"{API}/gate/walk-in", headers=auth(att), json={"plate": "WLK111", "type": "CAR", "slot_type": "STANDARD", "hours": 1})
    assert dup.status_code == 409
    clock.advance(minutes=60)
    out = await client.post(f"{API}/gate/check-out", headers=auth(att), json={"plate": "WLK111"})
    assert out.status_code == 200 and out.json()["breakdown"]["total"] == 100


async def test_walk_in_lot_full(client):
    lot, _ = await make_lot(slots=1)
    att = await make_user("attendant", lot=lot)
    body = {"type": "CAR", "slot_type": "STANDARD", "hours": 1}
    assert (await client.post(f"{API}/gate/walk-in", headers=auth(att), json={"plate": "AAA111", **body})).status_code == 201
    r = await client.post(f"{API}/gate/walk-in", headers=auth(att), json={"plate": "BBB222", **body})
    assert r.status_code == 409 and r.json()["error"]["code"] == "NO_SLOT_AVAILABLE"


async def test_attendant_without_assigned_lot_forbidden(client):
    att = await make_user("attendant")
    r = await client.get(f"{API}/gate/lot-status", headers=auth(att))
    assert r.status_code == 403 and r.json()["error"]["code"] == "NO_LOT_ASSIGNED"

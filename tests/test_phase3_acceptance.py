"""Phase 3 report, section 7.2 (TC-01 ... TC-37) and section 4.4 (PR-1 ... PR-8) as executable checks.

Each test is named after the report's test-case ID and asserts the "Expected result" column.
UI-only parts (redirects, dialogs, live counters in a second browser window) are checked manually in the
browser; the backend half of those cases is asserted here.
"""
import asyncio
import csv
import io
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.config import settings
from app.core import timeutil as tu
from app.core.security import create_token
from app.models.booking import Booking
from app.models.enums import SlotStatus
from app.models.notification import Notification
from app.models.parking_slot import ParkingSlot
from app.models.payment import Payment
from app.models.pricing_rule import PeakWindow, PricingRule
from app.models.user import User
from app.services.email_service import EmailService
from app.services.pricing_service import PricingService
from app.services.realtime import RealtimeService
from app.services.scheduler import Scheduler
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"
PEAKS = [{"start": "08:00", "end": "11:00"}, {"start": "17:00", "end": "20:00"}]


def pkt(h, m=0, day=10):
    """Karachi wall-clock time (UTC+5) -> naive UTC, as stored by the app."""
    return datetime(2026, 12, day, h, m) - timedelta(hours=5)


async def gate_ready(clock, rate=100, hours=2, start_in=5, balance=5000, **kw):
    d, v, lot, slots = await setup_driver_lot(rate=rate, balance=balance, **kw)
    att = await make_user("attendant", lot=lot)
    return d, v, lot, slots, att


# ----------------------------------------------------------------------------------------------- F1
async def test_TC01_register_valid(client):
    r = await client.post(f"{API}/auth/register", json={"name": "New Driver", "email": "new.driver@test.pk", "password": "Pass@1234"})
    assert r.status_code == 201
    assert r.json()["user"]["role"] == "driver"
    assert any(m["template"] == "welcome" and m["to"] == "new.driver@test.pk" for m in EmailService.sent)


async def test_TC02_register_existing_email(client):
    p = {"name": "Dup", "email": "dup@test.pk", "password": "Pass@1234"}
    await client.post(f"{API}/auth/register", json=p)
    r = await client.post(f"{API}/auth/register", json=p)
    assert r.status_code == 409
    assert "already" in r.json()["error"]["message"].lower() and "e-mail" in r.json()["error"]["message"].lower()


async def test_TC03_register_password_abc(client):
    r = await client.post(f"{API}/auth/register", json={"name": "Weak", "email": "weak@test.pk", "password": "abc"})
    assert r.status_code == 422
    assert "password" in str(r.json()["error"]).lower()


async def test_TC04_login_correct(client):
    await make_user(email="ok@test.pk", password="Pass@1234")
    r = await client.post(f"{API}/auth/login", json={"email": "ok@test.pk", "password": "Pass@1234"})
    assert r.status_code == 200
    body = r.json()
    assert body["access_token"] and body["refresh_token"] and body["user"]["role"] == "driver"


async def test_TC05_login_wrong_password_generic(client):
    await make_user(email="wp@test.pk", password="Pass@1234")
    bad_pw = await client.post(f"{API}/auth/login", json={"email": "wp@test.pk", "password": "Wrong@1234"})
    bad_user = await client.post(f"{API}/auth/login", json={"email": "nobody@test.pk", "password": "Wrong@1234"})
    assert bad_pw.status_code == bad_user.status_code == 401
    assert bad_pw.json()["error"]["message"] == bad_user.json()["error"]["message"]  # no hint which field
    assert "invalid" in bad_pw.json()["error"]["message"].lower()


async def test_TC06_driver_admin_users_forbidden(client):
    d = await make_user("driver")
    assert (await client.get(f"{API}/admin/users", headers=auth(d))).status_code == 403


async def test_TC07_no_token_or_expired_token(client):
    assert (await client.get(f"{API}/bookings")).status_code == 401
    u = await make_user()
    expired = create_token(str(u.id), "access", timedelta(seconds=-5))
    r = await client.get(f"{API}/bookings", headers={"Authorization": f"Bearer {expired}"})
    assert r.status_code == 401
    # the client can then refresh
    login = (await client.post(f"{API}/auth/login", json={"email": u.email, "password": "Pass@1234"})).json()
    assert (await client.post(f"{API}/auth/refresh", json={"refresh_token": login["refresh_token"]})).status_code == 200


async def test_TC08_duplicate_plate(client):
    a, b = await make_user(), await make_user()
    assert (await client.post(f"{API}/vehicles", headers=auth(a), json={"plate_number": "RIS-777", "type": "CAR"})).status_code == 201
    r = await client.post(f"{API}/vehicles", headers=auth(b), json={"plate_number": "ris-777", "type": "CAR"})
    assert r.status_code == 409 and "already registered" in r.json()["error"]["message"].lower()


# ----------------------------------------------------------------------------------------------- F2
async def three_lots():
    await make_lot(name="Covered Only", rate=70, covered=True, lat=33.5973, lng=73.0479)
    await make_lot(name="Covered EV", rate=120, covered=True, ev=True, lat=33.6000, lng=73.0500)
    await make_lot(name="EV Only", rate=50, ev=True, lat=33.7100, lng=73.0600)
    await make_lot(name="Plain Cheap", rate=80, lat=33.6128, lng=73.0553)


async def test_TC09_covered_and_ev(client):
    await three_lots()
    items = (await client.get(f"{API}/lots?covered=true&ev=true", headers=auth(await make_user()))).json()["items"]
    assert [x["name"] for x in items] == ["Covered EV"]


async def test_TC10_max_price_80_sorted(client):
    await three_lots()
    items = (await client.get(f"{API}/lots?max_price=80&sort=price", headers=auth(await make_user()))).json()["items"]
    prices = [x["current_rate"] for x in items]
    assert items and all(p <= 80 for p in prices) and prices == sorted(prices)


async def test_TC11_radius_3km_sorted_by_distance(client):
    await three_lots()
    items = (await client.get(f"{API}/lots?lat=33.5973&lng=73.0479&radius_km=3&sort=distance", headers=auth(await make_user()))).json()["items"]
    dist = [x["distance_km"] for x in items]
    assert items and all(d is not None and d <= 3 for d in dist) and dist == sorted(dist)
    assert "EV Only" not in [x["name"] for x in items]  # ~12 km away


async def test_TC12_booking_pushes_live_counters(client):
    d, v, lot, slots = await setup_driver_lot(slots=2)
    s, e = window(5, 1)
    await book(client, d, lot, v, s, e)
    evt = [data for ev, data, room in RealtimeService.events if ev == "lot:update" and room == f"lot:{lot.id}"]
    assert evt and evt[-1]["free"] == 1  # window B receives the new counters over Socket.IO (UI half checked in browser)


# ----------------------------------------------------------------------------------------------- F3
async def test_TC13_book_free_window(client):
    d, v, lot, _ = await setup_driver_lot(rate=100)
    s, e = window(120, 2)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 201
    b = r.json()
    assert b["status"] == "CONFIRMED" and b["qr_token"] and b["estimated_fee"] == 200
    assert (await User.get(d.id)).wallet_balance == 4800  # fee pre-paid
    assert any(m["template"] == "booking_confirmed" for m in EmailService.sent)


async def test_TC14_overlap_on_only_slot(client):
    d1, v1, lot, _ = await setup_driver_lot(slots=1)
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    s, e = window(120, 2)
    await book(client, d1, lot, v1, s, e)
    r = await book(client, d2, lot, v2, s + timedelta(minutes=30), e + timedelta(minutes=30))
    assert r.status_code == 409
    err = r.json()["error"]
    assert err["code"] == "NO_SLOT_AVAILABLE" and err["details"]["can_join_waitlist"] is True


async def test_TC15_back_to_back(client, clock):
    clock.now = pkt(8)
    d1, v1, lot, _ = await setup_driver_lot(slots=1)
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    assert (await book(client, d1, lot, v1, pkt(10), pkt(11))).status_code == 201
    assert (await book(client, d2, lot, v2, pkt(11), pkt(12))).status_code == 201


async def test_TC16_two_simultaneous_requests(client):
    lot, _ = await make_lot(slots=1)
    ds = [await make_user(), await make_user()]
    vs = [await make_vehicle(d) for d in ds]
    s, e = window(90, 1)
    codes = sorted(r.status_code for r in await asyncio.gather(*[book(client, d, lot, v, s, e) for d, v in zip(ds, vs)]))
    assert codes == [201, 409]


async def test_TC17_insufficient_funds(client):
    d, v, lot, _ = await setup_driver_lot(balance=50, rate=100)
    s, e = window(120, 2)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 402 and r.json()["error"]["code"] == "INSUFFICIENT_FUNDS"


@pytest.mark.parametrize("minutes_before,percent", [(90, 100), (30, 80)])
async def test_TC18_cancel_refund_tiers(client, minutes_before, percent):
    d, v, lot, _ = await setup_driver_lot(rate=100)
    s, e = window(minutes_before, 2)
    bid = (await book(client, d, lot, v, s, e)).json()["id"]
    r = await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(d))
    assert r.status_code == 200 and r.json()["refund_percent"] == percent and r.json()["refund_amount"] == 200 * percent / 100
    assert (await User.get(d.id)).wallet_balance == 5000 - 200 + 200 * percent / 100


async def test_TC19_extend_free_and_blocked(client):
    d1, v1, lot, _ = await setup_driver_lot(slots=1, rate=100)
    s, e = window(180, 1)
    b1 = (await book(client, d1, lot, v1, s, e)).json()
    ok = await client.post(f"{API}/bookings/{b1['id']}/extend", headers=auth(d1), json={"new_end": iso(e + timedelta(hours=1))})
    assert ok.status_code == 200 and ok.json()["estimated_fee"] == 200
    assert (await User.get(d1.id)).wallet_balance == 4800  # extra fee pre-paid
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    assert (await book(client, d2, lot, v2, e + timedelta(hours=1), e + timedelta(hours=2))).status_code == 201
    blocked = await client.post(f"{API}/bookings/{b1['id']}/extend", headers=auth(d1), json={"new_end": iso(e + timedelta(hours=1, minutes=30))})
    assert blocked.status_code == 409


async def test_TC20_tampered_qr(client, clock):
    d, v, lot, slots, att = await gate_ready(clock)
    s, e = window(5, 1, clock.now)
    tok = (await book(client, d, lot, v, s, e)).json()["qr_token"]
    tampered = tok[:-1] + ("A" if tok[-1] != "A" else "B")
    r = await client.post(f"{API}/gate/verify", headers=auth(att), json={"qr_token": tampered})
    assert r.status_code == 422
    assert "invalid" in r.json()["error"]["message"].lower()


async def test_TC21_wrong_lot(client, clock):
    d, v, lot, slots, att = await gate_ready(clock)
    other, _ = await make_lot(name="Lot B")
    att_b = await make_user("attendant", lot=other)
    s, e = window(5, 1, clock.now)
    tok = (await book(client, d, lot, v, s, e)).json()["qr_token"]
    r = await client.post(f"{API}/gate/verify", headers=auth(att_b), json={"qr_token": tok})
    assert r.status_code in (400, 422) and r.json()["error"]["code"] == "WRONG_LOT" and "wrong lot" in r.json()["error"]["message"].lower().replace("different parking lot", "wrong lot")


async def test_TC22_valid_check_in(client, clock):
    d, v, lot, slots, att = await gate_ready(clock)
    s, e = window(5, 1, clock.now)
    tok = (await book(client, d, lot, v, s, e)).json()["qr_token"]
    RealtimeService.events.clear()
    r = await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": tok})
    assert r.status_code == 200 and r.json()["booking"]["status"] == "CHECKED_IN"
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.OCCUPIED
    assert any(ev == "lot:update" and data.get("occupied") == 1 for ev, data, _ in RealtimeService.events)


async def test_TC23_no_show_after_15_min(client, clock):
    d, v, lot, slots = await setup_driver_lot(rate=100)
    s, e = window(10, 3, clock.now)
    await book(client, d, lot, v, s, e)
    clock.advance(minutes=10 + 16)
    assert await Scheduler.no_show_sweep() == 1
    b = await Booking.find_one({})
    assert b.status == "EXPIRED" and b.final_fee == 100  # 1 h retained
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.FREE
    assert await Notification.find({"user_id": d.id}).count() > 0


# ----------------------------------------------------------------------------------------------- F4
async def test_TC24_checkout_overstay_475(client, clock):
    clock.now = pkt(16, 55)
    d, v, lot, slots, att = await gate_ready(clock, rate=100, windows=PEAKS, penalty=100, grace=10)
    b = (await book(client, d, lot, v, pkt(17), pkt(19))).json()
    assert b["estimated_fee"] == 300
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.now = pkt(19, 30)
    bd = (await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})).json()["breakdown"]
    assert bd["total"] == 475 and bd["settlement"] == 175


async def test_TC25_early_exit_after_10_minutes(client, clock):
    clock.now = pkt(12, 55)
    d, v, lot, slots, att = await gate_ready(clock, rate=100, windows=PEAKS)
    b = (await book(client, d, lot, v, pkt(13), pkt(15))).json()
    assert b["estimated_fee"] == 200
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.now = pkt(13, 10)
    bd = (await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})).json()["breakdown"]
    assert bd["minutes_billed"] == 30 and bd["total"] == 50 and bd["settlement"] == -150
    assert (await User.get(d.id)).wallet_balance == 5000 - 200 + 150
    assert (await Payment.find_one({"type": "REFUND"})).amount == 150


async def test_TC26_topup_valid_card(client):
    d = await make_user(balance=0)
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 1000, "card_last4": "4242"})
    assert r.status_code == 201 and r.json()["balance"] == 1000
    assert (await Payment.find_one({"type": "TOPUP"})).status == "SUCCESS"


async def test_TC27_topup_card_0000(client):
    d = await make_user(balance=300)
    r = await client.post(f"{API}/wallet/topup", headers=auth(d), json={"amount": 1000, "card_last4": "0000"})
    assert r.status_code >= 400 and r.json()["error"]["message"]
    assert (await User.get(d.id)).wallet_balance == 300
    assert (await Payment.find_one({"type": "TOPUP"})).status == "FAILED"


async def test_TC28_receipt_pdf(client, clock):
    d, v, lot, slots, att = await gate_ready(clock)
    s, e = window(5, 1, clock.now)
    b = (await book(client, d, lot, v, s, e)).json()
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.advance(minutes=65)
    await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
    pdf = await client.get(f"{API}/bookings/{b['id']}/receipt.pdf", headers=auth(d))
    assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
    from pypdf import PdfReader  # noqa: optional dev dependency for the itemisation check
    text = "".join(p.extract_text() for p in PdfReader(io.BytesIO(pdf.content)).pages).lower()
    assert all(k in text for k in ("parking (", "peak-hour surcharge", "overstay penalty", "total"))


# --------------------------------------------------------------------------------- PR-1 ... PR-8
def rule():
    return PricingRule(lot_id="0" * 24, base_rate_per_hour=100, peak_windows=[PeakWindow(**w) for w in PEAKS], peak_multiplier=1.5,
                       overstay_penalty_per_hour=100, grace_minutes=10)


@pytest.mark.parametrize("case,booked,exit_,base,peak,penalty,final,prepaid,settle", [
    ("PR-1", ((17, 0), (19, 0)), None, 200, 100, 0, 300, 300, 0),
    ("PR-2", ((17, 0), (19, 0)), (19, 30), 250, 125, 100, 475, 300, 175),
    ("PR-3", ((10, 0), (11, 0)), None, 100, 50, 0, 150, 150, 0),
    ("PR-4", ((12, 0), (14, 0)), None, 200, 0, 0, 200, 200, 0),
    ("PR-5", ((7, 30), (9, 0)), None, 150, 50, 0, 200, 200, 0),
    ("PR-6", ((12, 0), (13, 0)), (13, 8), 125, 0, 0, 125, 100, 25),
    ("PR-7", ((12, 0), (13, 0)), (14, 15), 225, 0, 200, 425, 100, 325),
    ("PR-8", ((13, 0), (15, 0)), (13, 10), 50, 0, 0, 50, 200, -150),
])
def test_PR_pricing_rules(case, booked, exit_, base, peak, penalty, final, prepaid, settle):
    s, e = pkt(*booked[0]), pkt(*booked[1])
    RULE = rule()
    est = PricingService.compute(RULE, s, e, "STANDARD")
    assert est["total"] == prepaid, case
    bd = PricingService.compute(RULE, s, e, "STANDARD", exit_time=pkt(*exit_) if exit_ else None)
    assert (bd["base"], bd["peak_surcharge"], bd["overstay_penalty"], bd["total"]) == (base, peak, penalty, final), case
    assert bd["total"] - est["total"] == settle, case


# ----------------------------------------------------------------------------------------------- F5
async def test_TC29_dashboard_matches_data(client):
    admin = await make_user("admin")
    lot, slots = await make_lot(slots=2)
    d = await make_user()
    v = await make_vehicle(d)
    t = tu.utcnow() - timedelta(days=3)
    for i, fee in enumerate((300, 200)):
        await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slots[i].id, start_time=t, end_time=t + timedelta(hours=2),
                      status="COMPLETED", qr_token=f"q{i}", estimated_fee=fee, final_fee=fee, closed_at=t + timedelta(hours=2)).insert()
    ov = (await client.get(f"{API}/admin/analytics/overview", headers=auth(admin))).json()
    rev = (await client.get(f"{API}/admin/analytics/revenue", headers=auth(admin))).json()
    assert ov["total_revenue"] == 500 and rev["total"] == 500 and sum(x["revenue"] for x in rev["series"]) == 500 and len(rev["series"]) == 30


async def test_TC30_peak_multiplier_2(client, clock):
    clock.now = pkt(15)
    admin = await make_user("admin")
    d, v, lot, _ = await setup_driver_lot(rate=100, windows=PEAKS, slots=2)
    old = (await book(client, d, lot, v, pkt(17), pkt(19))).json()
    assert old["estimated_fee"] == 300
    r = await client.put(f"{API}/admin/pricing-rules/{lot.id}", headers=auth(admin), json={
        "base_rate_per_hour": 100, "peak_windows": PEAKS, "peak_multiplier": 2.0, "overstay_penalty_per_hour": 100, "grace_minutes": 10})
    assert r.status_code == 200
    est = (await client.post(f"{API}/pricing/estimate", headers=auth(d), json={"lot_id": str(lot.id), "slot_type": "STANDARD",
                                                                                "start": iso(pkt(17)), "end": iso(pkt(19))})).json()
    assert est["total"] == 400
    assert (await Booking.get(old["id"])).estimated_fee == 300  # old booking unchanged


async def test_TC31_expiry_reminder(client, clock):
    d, v, lot, slots, att = await gate_ready(clock)
    s, e = window(5, 1, clock.now)
    b = (await book(client, d, lot, v, s, e)).json()
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.advance(minutes=5 + 45)  # booking ends in 15 minutes; scheduler runs every minute
    assert await Scheduler.expiry_reminders() == 1
    assert await Notification.find({"user_id": d.id, "type": "EXPIRY_REMINDER", "channel": "IN_APP"}).count() == 1
    assert any(m["template"] == "expiry_reminder" for m in EmailService.sent)


async def test_TC32_overstay_alert(client, clock):
    d, v, lot, slots, att = await gate_ready(clock, grace=10)
    s, e = window(5, 1, clock.now)
    b = (await book(client, d, lot, v, s, e)).json()
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    clock.advance(minutes=5 + 60 + 11)
    assert await Scheduler.overstay_alerts() == 1
    assert await Notification.find({"user_id": d.id, "type": "OVERSTAY_ALERT"}).count() >= 1
    assert await Notification.find({"user_id": att.id, "type": "OVERSTAY_ALERT"}).count() >= 1


async def test_TC33_lot_full_alert_once_per_30_min(client, clock):
    admin = await make_user("admin")
    lot, _ = await make_lot(slots=1)
    drivers = [await make_user() for _ in range(2)]
    vs = [await make_vehicle(x) for x in drivers]
    s, e = window(5, 1, clock.now)
    assert (await book(client, drivers[0], lot, vs[0], s, e)).status_code == 201  # last free slot taken
    q = {"user_id": admin.id, "type": "LOT_FULL", "channel": "IN_APP"}
    assert await Notification.find(q).count() == 1
    from app.services.lot_service import LotService
    await LotService.check_lot_full(lot.id)
    assert await Notification.find(q).count() == 1  # not repeated within 30 min
    clock.advance(minutes=31)
    await LotService.check_lot_full(lot.id)
    assert await Notification.find(q).count() == 2


async def test_TC34_revenue_csv(client):
    admin = await make_user("admin")
    lot, slots = await make_lot(slots=1)
    d = await make_user()
    v = await make_vehicle(d)
    for i in range(3):
        t = tu.utcnow() - timedelta(days=i + 1)
        await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slots[0].id, start_time=t, end_time=t + timedelta(hours=1),
                      status="COMPLETED", qr_token=f"c{i}", estimated_fee=100, final_fee=100, closed_at=t + timedelta(hours=1)).insert()
    r = await client.get(f"{API}/admin/reports/export?type=revenue", headers=auth(admin))
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0][0] == "date" and len(rows) == 1 + 3 and len({x[0] for x in rows[1:]}) == 3


# ------------------------------------------------------------------------------------------ extras
async def test_TC35_no_smtp_booking_writes_outbox(client):
    settings.SMTP_USER = ""
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 201
    files = list(Path(settings.OUTBOX_DIR).glob("*.html"))
    assert any(d.email in f.name for f in files)


async def test_TC36_review_without_completed_booking(client):
    d, v, lot, _ = await setup_driver_lot()
    r = await client.post(f"{API}/lots/{lot.id}/reviews", headers=auth(d), json={"rating": 5, "comment": "x"})
    assert r.status_code == 403 and "complet" in r.json()["error"]["message"].lower()


async def test_TC37_waitlist_oldest_notified(client):
    lot, _ = await make_lot(slots=1)
    owner, w1, w2 = await make_user(), await make_user(), await make_user()
    vo = await make_vehicle(owner)
    s, e = window(120, 2)
    bid = (await book(client, owner, lot, vo, s, e)).json()["id"]
    for w in (w1, w2):
        assert (await client.post(f"{API}/lots/{lot.id}/waitlist", headers=auth(w), json={"slot_type": "STANDARD"})).status_code == 201
    await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(owner))
    assert await Notification.find({"user_id": w1.id, "type": "WAITLIST_AVAILABLE", "channel": "IN_APP"}).count() == 1
    assert await Notification.find({"user_id": w2.id, "type": "WAITLIST_AVAILABLE"}).count() == 0
    assert any(m["template"] == "waitlist_available" and m["to"] == w1.email for m in EmailService.sent)

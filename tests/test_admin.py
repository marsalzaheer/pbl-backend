import csv
import io
from datetime import timedelta

from app.core import timeutil as tu
from app.models.booking import Booking
from app.models.enums import SlotStatus
from app.models.parking_slot import ParkingSlot
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"


async def admin_h():
    return auth(await make_user("admin", email="admin@test.pk"))


async def test_non_admin_forbidden_everywhere(client):
    d = await make_user()
    for path in ("/admin/lots", "/admin/users", "/admin/analytics/overview", "/admin/reports/export?type=revenue", "/admin/email"):
        assert (await client.get(f"{API}{path}", headers=auth(d))).status_code == 403, path


async def test_create_lot_generate_slots_and_default_pricing(client):
    h = await admin_h()
    r = await client.post(f"{API}/admin/lots", headers=h, json={"name": "New Lot", "address": "x", "area": "Islamabad", "lat": 33.7, "lng": 73.0})
    assert r.status_code == 201
    lot_id = r.json()["id"]
    gen = await client.post(f"{API}/admin/lots/{lot_id}/slots/generate", headers=h, json={"count": 5, "slot_type": "EV_CHARGING", "prefix": "E"})
    assert gen.status_code == 201 and [s["slot_number"] for s in gen.json()] == ["E01", "E02", "E03", "E04", "E05"]
    more = await client.post(f"{API}/admin/lots/{lot_id}/slots/generate", headers=h, json={"count": 2, "slot_type": "EV_CHARGING", "prefix": "E"})
    assert [s["slot_number"] for s in more.json()][-2:] == ["E06", "E07"]  # continues numbering, never duplicates
    lots = (await client.get(f"{API}/admin/lots", headers=h)).json()
    assert lots[0]["total"] == 7 and lots[0]["has_ev"] is True
    assert (await client.get(f"{API}/admin/pricing-rules/{lot_id}", headers=h)).json()["peak_multiplier"] == 1.5


async def test_update_and_delete_lot_rules(client):
    h = await admin_h()
    d, v, lot, slots = await setup_driver_lot()
    body = {"name": "Renamed", "address": "y", "area": "Rawalpindi", "lat": 33.6, "lng": 73.0, "is_active": False}
    assert (await client.put(f"{API}/admin/lots/{lot.id}", headers=h, json=body)).json()["name"] == "Renamed"
    s, e = window(120, 1)
    await Booking(driver_id=d.id, vehicle_id=v.id, lot_id=lot.id, slot_id=slots[0].id, start_time=s, end_time=e, qr_token="z", estimated_fee=1).insert()
    r = await client.delete(f"{API}/admin/lots/{lot.id}", headers=h)
    assert r.status_code == 409 and r.json()["error"]["code"] == "LOT_HAS_ACTIVE_BOOKINGS"
    other, _ = await make_lot(name="Empty")
    assert (await client.delete(f"{API}/admin/lots/{other.id}", headers=h)).status_code == 204


async def test_maintenance_blocked_when_future_bookings_exist(client):
    h = await admin_h()
    d, v, lot, slots = await setup_driver_lot(slots=1)
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    r = await client.put(f"{API}/admin/slots/{slots[0].id}", headers=h, json={"status": "MAINTENANCE"})
    assert r.status_code == 409 and r.json()["error"]["code"] == "SLOT_HAS_BOOKINGS"
    free = await make_lot(name="L2", slots=1)
    ok = await client.put(f"{API}/admin/slots/{free[1][0].id}", headers=h, json={"status": "MAINTENANCE"})
    assert ok.status_code == 200 and ok.json()["status"] == "MAINTENANCE"
    back = await client.put(f"{API}/admin/slots/{free[1][0].id}", headers=h, json={"status": "FREE"})
    assert back.json()["status"] == "FREE"


async def test_pricing_rule_update_and_validation(client):
    h = await admin_h()
    lot, _ = await make_lot()
    ok = await client.put(f"{API}/admin/pricing-rules/{lot.id}", headers=h, json={
        "base_rate_per_hour": 120, "peak_windows": [{"start": "07:00", "end": "09:00"}], "peak_multiplier": 2, "overstay_penalty_per_hour": 150, "grace_minutes": 5})
    assert ok.status_code == 200 and ok.json()["peak_multiplier"] == 2
    d = await make_user()
    s, e = window(60, 1)
    est = await client.post(f"{API}/pricing/estimate", headers=auth(d), json={"lot_id": str(lot.id), "slot_type": "STANDARD", "start": iso(s), "end": iso(e)})
    assert est.json()["rate_per_hour"] == 120
    bad = await client.put(f"{API}/admin/pricing-rules/{lot.id}", headers=h, json={"base_rate_per_hour": 100, "peak_windows": [{"start": "7am", "end": "9am"}]})
    assert bad.status_code == 422
    assert (await client.put(f"{API}/admin/pricing-rules/{lot.id}", headers=h, json={"base_rate_per_hour": -5})).status_code == 422


async def test_user_management_rules(client):
    admin = await make_user("admin", email="a@test.pk")
    h = auth(admin)
    lot, _ = await make_lot()
    no_lot = await client.post(f"{API}/admin/users", headers=h, json={"name": "Gate One", "email": "g1@test.pk", "password": "Secret123", "role": "attendant"})
    assert no_lot.status_code == 400 and no_lot.json()["error"]["code"] == "LOT_REQUIRED"
    ok = await client.post(f"{API}/admin/users", headers=h, json={"name": "Gate One", "email": "g1@test.pk", "password": "Secret123", "role": "attendant", "assigned_lot_id": str(lot.id)})
    assert ok.status_code == 201 and ok.json()["assigned_lot_id"] == str(lot.id)
    uid = ok.json()["id"]
    upd = await client.put(f"{API}/admin/users/{uid}", headers=h, json={"is_active": False})
    assert upd.json()["is_active"] is False
    login = await client.post(f"{API}/auth/login", json={"email": "g1@test.pk", "password": "Secret123"})
    assert login.status_code == 403 and login.json()["error"]["code"] == "ACCOUNT_DISABLED"
    assert (await client.put(f"{API}/admin/users/{admin.id}", headers=h, json={"is_active": False})).status_code == 400
    assert (await client.put(f"{API}/admin/users/{admin.id}", headers=h, json={"role": "driver"})).status_code == 400
    found = (await client.get(f"{API}/admin/users?q=gate&role=attendant", headers=h)).json()
    assert found["total"] == 1


async def known_dataset():
    """Two lots, 3 completed bookings with known fees + 1 cancelled with retained fee."""
    lot_a, sa = await make_lot(name="Alpha", slots=2)
    lot_b, sb = await make_lot(name="Beta", slots=2)
    d = await make_user()
    v = await make_vehicle(d)
    today_noon = tu.from_local(tu.to_local(tu.utcnow()).replace(hour=12, minute=0, second=0, microsecond=0))
    rows = [(lot_a, sa[0], today_noon, "COMPLETED", 300), (lot_a, sa[1], today_noon + timedelta(minutes=5), "COMPLETED", 200),
            (lot_b, sb[0], today_noon, "COMPLETED", 500), (lot_b, sb[1], today_noon, "CANCELLED", 20)]
    for i, (lot, slot, t, status, fee) in enumerate(rows):
        await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slot.id, start_time=t, end_time=t + timedelta(hours=2),
                      status=status, qr_token=f"k{i}", estimated_fee=fee, final_fee=fee, closed_at=t + timedelta(hours=2), entry_time=t, exit_time=t + timedelta(hours=2)).insert()
    return lot_a, lot_b


async def test_analytics_numbers_match_known_dataset(client):
    h = await admin_h()
    await known_dataset()
    ov = (await client.get(f"{API}/admin/analytics/overview", headers=h)).json()
    assert ov["total_revenue"] == 1020 and ov["today_revenue"] == 1020 and ov["lots_total"] == 2 and ov["slots"]["total"] == 4
    assert {x["status"]: x["count"] for x in ov["bookings_by_status"]} == {"COMPLETED": 3, "CANCELLED": 1}
    rev = (await client.get(f"{API}/admin/analytics/revenue", headers=h)).json()
    assert rev["total"] == 1020 and rev["series"][-1]["revenue"] == 1020 and len(rev["series"]) == 30
    top = (await client.get(f"{API}/admin/analytics/top-lots", headers=h)).json()["lots"]
    assert [(x["name"], x["revenue"]) for x in top] == [("Beta", 520), ("Alpha", 500)]
    peak = (await client.get(f"{API}/admin/analytics/peak-hours", headers=h)).json()
    assert peak["hours"][12]["bookings"] == 4 and peak["busiest_hour"] == 12 and len(peak["hours"]) == 24
    occ = (await client.get(f"{API}/admin/analytics/occupancy", headers=h)).json()["lots"]
    assert {x["name"] for x in occ} == {"Alpha", "Beta"} and occ[0]["total"] == 2


async def test_analytics_date_range_validation(client):
    h = await admin_h()
    assert (await client.get(f"{API}/admin/analytics/overview?from=2026-12-10&to=2026-12-01", headers=h)).status_code == 400
    assert (await client.get(f"{API}/admin/analytics/overview?from=bad", headers=h)).status_code == 400


async def test_csv_export_headers_and_rows(client):
    h = await admin_h()
    await known_dataset()
    r = await client.get(f"{API}/admin/reports/export?type=revenue", headers=h)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv") and "attachment" in r.headers["content-disposition"]
    rows = list(csv.reader(io.StringIO(r.text)))
    assert rows[0] == ["date", "lot", "bookings", "revenue_pkr"] and sum(float(x[3]) for x in rows[1:]) == 1020
    b = list(csv.reader(io.StringIO((await client.get(f"{API}/admin/reports/export?type=bookings", headers=h)).text)))
    assert b[0][0] == "booking_id" and len(b) == 5
    o = list(csv.reader(io.StringIO((await client.get(f"{API}/admin/reports/export?type=occupancy", headers=h)).text)))
    assert o[0][0] == "lot" and len(o) == 3
    assert (await client.get(f"{API}/admin/reports/export?type=bogus", headers=h)).status_code == 422


async def test_admin_bookings_and_payments_tables(client):
    h = await admin_h()
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    bk = (await client.get(f"{API}/admin/bookings?q={v.plate_number[:4]}", headers=h)).json()
    assert bk["total"] == 1 and bk["items"][0]["lot_name"] == "Test Lot"
    assert (await client.get(f"{API}/admin/payments?type=PREPAID", headers=h)).json()["total"] == 1

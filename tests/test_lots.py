from datetime import timedelta

from app.models.booking import Booking
from app.models.enums import SlotStatus
from tests.helpers import auth, book, iso, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"


async def seed_lots():
    a, _ = await make_lot(name="Saddar Cover", area="Rawalpindi", rate=80, covered=True, lat=33.5973, lng=73.0479, rating=4.0, slots=4)
    b, _ = await make_lot(name="Blue Area EV", area="Islamabad", rate=150, ev=True, lat=33.71, lng=73.06, rating=4.8, slots=2)
    c, _ = await make_lot(name="Raja Bazaar", area="Rawalpindi", rate=60, lat=33.6128, lng=73.0553, rating=3.5, slots=1)
    return a, b, c


async def names(client, user, qs=""):
    r = await client.get(f"{API}/lots{qs}", headers=auth(user))
    assert r.status_code == 200
    return [x["name"] for x in r.json()["items"]]


async def test_search_cards_have_live_counts_and_rate(client):
    await seed_lots()
    d = await make_user()
    body = (await client.get(f"{API}/lots", headers=auth(d))).json()
    card = next(x for x in body["items"] if x["name"] == "Saddar Cover")
    assert card["total"] == 4 and card["free"] == 4 and card["current_rate"] == 80 and card["is_favorite"] is False and body["total"] == 3


async def test_filters_covered_ev_area_price_text(client):
    await seed_lots()
    d = await make_user()
    assert await names(client, d, "?covered=true") == ["Saddar Cover"]
    assert await names(client, d, "?ev=true") == ["Blue Area EV"]
    assert sorted(await names(client, d, "?area=rawalpindi")) == ["Raja Bazaar", "Saddar Cover"]
    assert await names(client, d, "?min_price=100") == ["Blue Area EV"]
    assert await names(client, d, "?max_price=60") == ["Raja Bazaar"]
    assert await names(client, d, "?q=blue") == ["Blue Area EV"]


async def test_sorting_by_price_rating_availability(client):
    await seed_lots()
    d = await make_user()
    assert await names(client, d, "?sort=price") == ["Raja Bazaar", "Saddar Cover", "Blue Area EV"]
    assert (await names(client, d, "?sort=rating"))[0] == "Blue Area EV"
    assert (await names(client, d, "?sort=availability"))[0] == "Saddar Cover"


async def test_distance_sort_and_radius(client):
    await seed_lots()
    d = await make_user()
    r = (await client.get(f"{API}/lots?lat=33.5973&lng=73.0479&sort=distance", headers=auth(d))).json()["items"]
    assert r[0]["name"] == "Saddar Cover" and r[0]["distance_km"] < 0.1
    near = await names(client, d, "?lat=33.5973&lng=73.0479&radius_km=5")
    assert "Blue Area EV" not in near and "Saddar Cover" in near


async def test_only_available_hides_full_lots(client):
    a, b, c = await seed_lots()
    from app.models.parking_slot import ParkingSlot
    slot = await ParkingSlot.find_one({"lot_id": c.id})
    slot.status = SlotStatus.OCCUPIED
    await slot.save()
    d = await make_user()
    assert "Raja Bazaar" not in await names(client, d, "?only_available=true")
    assert "Raja Bazaar" in await names(client, d)


async def test_slot_grid_and_availability_window(client):
    d, v, lot, slots = await setup_driver_lot(slots=3)
    s, e = window(120, 2)
    await book(client, d, lot, v, s, e)
    grid = (await client.get(f"{API}/lots/{lot.id}/slots", headers=auth(d))).json()
    assert [x["slot_number"] for x in grid] == ["A01", "A02", "A03"]
    av = (await client.get(f"{API}/lots/{lot.id}/availability", params={"start": iso(s), "end": iso(e)}, headers=auth(d))).json()
    assert av["available_total"] == 2 and av["slots"][0]["available"] is False
    later = (await client.get(f"{API}/lots/{lot.id}/availability", params={"start": iso(e), "end": iso(e + timedelta(hours=1))}, headers=auth(d))).json()
    assert later["available_total"] == 3


async def test_lot_detail_contains_pricing_and_unknown_lot_404(client):
    lot, _ = await make_lot(windows=[{"start": "08:00", "end": "11:00"}])
    d = await make_user()
    r = (await client.get(f"{API}/lots/{lot.id}", headers=auth(d))).json()
    assert r["pricing"]["peak_windows"] == [{"start": "08:00", "end": "11:00"}] and r["pricing"]["grace_minutes"] == 10
    assert (await client.get(f"{API}/lots/{'0' * 24}", headers=auth(d))).status_code == 404


async def test_favorites_toggle_and_list(client):
    a, b, c = await seed_lots()
    d = await make_user()
    assert (await client.post(f"{API}/lots/{a.id}/favorite", headers=auth(d))).json() == {"is_favorite": True}
    fav = (await client.get(f"{API}/lots/favorites", headers=auth(d))).json()
    assert [x["name"] for x in fav] == ["Saddar Cover"] and fav[0]["is_favorite"] is True
    assert (await client.post(f"{API}/lots/{a.id}/favorite", headers=auth(d))).json() == {"is_favorite": False}
    assert (await client.get(f"{API}/lots/favorites", headers=auth(d))).json() == []


async def test_review_requires_completed_booking_then_updates_average(client):
    d, v, lot, slots = await setup_driver_lot()
    h = auth(d)
    r = await client.post(f"{API}/lots/{lot.id}/reviews", headers=h, json={"rating": 5, "comment": "Great"})
    assert r.status_code == 403 and r.json()["error"]["code"] == "REVIEW_NOT_ALLOWED"
    s, e = window(-60, 1)
    await Booking(driver_id=d.id, vehicle_id=v.id, plate_number=v.plate_number, lot_id=lot.id, slot_id=slots[0].id, start_time=s, end_time=e, status="COMPLETED",
                  qr_token="rv1", estimated_fee=100, final_fee=100).insert()
    ok = await client.post(f"{API}/lots/{lot.id}/reviews", headers=h, json={"rating": 4, "comment": "Nice"})
    assert ok.status_code == 201
    assert (await client.post(f"{API}/lots/{lot.id}/reviews", headers=h, json={"rating": 5})).status_code == 409
    d2 = await make_user()
    v2 = await make_vehicle(d2)
    await Booking(driver_id=d2.id, vehicle_id=v2.id, plate_number=v2.plate_number, lot_id=lot.id, slot_id=slots[1].id, start_time=s, end_time=e, status="COMPLETED",
                  qr_token="rv2", estimated_fee=100, final_fee=100).insert()
    await client.post(f"{API}/lots/{lot.id}/reviews", headers=auth(d2), json={"rating": 5})
    detail = (await client.get(f"{API}/lots/{lot.id}", headers=h)).json()
    assert detail["rating_avg"] == 4.5 and detail["rating_count"] == 2
    assert len((await client.get(f"{API}/lots/{lot.id}/reviews", headers=h)).json()) == 2


async def test_review_rating_range_validated(client):
    d, v, lot, _ = await setup_driver_lot()
    assert (await client.post(f"{API}/lots/{lot.id}/reviews", headers=auth(d), json={"rating": 9})).status_code == 422


async def test_booking_updates_slot_status_and_emits_realtime(client):
    from app.services.realtime import RealtimeService
    d, v, lot, slots = await setup_driver_lot(slots=2)
    s, e = window(5, 1)  # starts within 30 minutes -> slot becomes RESERVED immediately
    await book(client, d, lot, v, s, e)
    grid = (await client.get(f"{API}/lots/{lot.id}/slots", headers=auth(d))).json()
    assert grid[0]["status"] == "RESERVED" and grid[1]["status"] == "FREE"
    events = {ev for ev, _, _ in RealtimeService.events}
    assert {"slot:update", "lot:update", "booking:update"} <= events
    lot_evt = next(data for ev, data, room in RealtimeService.events if ev == "lot:update" and room == f"lot:{lot.id}")
    assert lot_evt["reserved"] == 1 and lot_evt["free"] == 1

from datetime import timedelta

from app.models.notification import Notification
from app.services.email_service import EmailService
from tests.helpers import auth, book, make_lot, make_user, make_vehicle, window

API = "/api/v1"


async def full_lot_with_two_waiters(client):
    lot, _ = await make_lot(slots=1)
    owner, w1, w2 = await make_user(), await make_user(), await make_user()
    vo = await make_vehicle(owner)
    s, e = window(120, 2)
    bid = (await book(client, owner, lot, vo, s, e)).json()["id"]
    for w in (w1, w2):
        r = await client.post(f"{API}/lots/{lot.id}/waitlist", headers=auth(w), json={"slot_type": "STANDARD"})
        assert r.status_code == 201
    return lot, owner, w1, w2, bid


async def test_waitlist_notifies_oldest_first_when_booking_cancelled(client):
    lot, owner, w1, w2, bid = await full_lot_with_two_waiters(client)
    await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(owner))
    first = await Notification.find({"user_id": w1.id, "type": "WAITLIST_AVAILABLE"}).to_list()
    second = await Notification.find({"user_id": w2.id, "type": "WAITLIST_AVAILABLE"}).to_list()
    assert len(first) == 2 and not second  # in-app + e-mail rows for w1 only
    assert any(m["template"] == "waitlist_available" and "reserve" in m["html"].lower() for m in EmailService.sent)


async def test_second_waiter_notified_after_second_release(client):
    lot, owner, w1, w2, bid = await full_lot_with_two_waiters(client)
    await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(owner))
    v1 = await make_vehicle(w1)
    s, e = window(120, 2)
    b2 = (await book(client, w1, lot, v1, s, e)).json()["id"]
    await client.post(f"{API}/bookings/{b2}/cancel", headers=auth(w1))
    assert await Notification.find({"user_id": w2.id, "type": "WAITLIST_AVAILABLE", "channel": "IN_APP"}).count() == 1


async def test_join_twice_conflict_and_listing(client):
    lot, owner, w1, w2, bid = await full_lot_with_two_waiters(client)
    dup = await client.post(f"{API}/lots/{lot.id}/waitlist", headers=auth(w1), json={"slot_type": "STANDARD"})
    assert dup.status_code == 409 and dup.json()["error"]["code"] == "ALREADY_ON_WAITLIST"
    mine = (await client.get(f"{API}/waitlist", headers=auth(w1))).json()
    assert len(mine) == 1 and mine[0]["lot_name"] == "Test Lot"


async def test_leave_waitlist(client):
    lot, owner, w1, w2, bid = await full_lot_with_two_waiters(client)
    assert (await client.delete(f"{API}/lots/{lot.id}/waitlist", headers=auth(w1))).status_code == 204
    assert (await client.delete(f"{API}/lots/{lot.id}/waitlist", headers=auth(w1))).status_code == 404
    await client.post(f"{API}/bookings/{bid}/cancel", headers=auth(owner))
    assert await Notification.find({"user_id": w1.id, "type": "WAITLIST_AVAILABLE"}).count() == 0

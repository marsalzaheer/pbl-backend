from app.models.notification import Notification
from app.services.email_service import EmailService
from app.services.realtime import RealtimeService
from tests.helpers import auth, book, make_lot, make_user, make_vehicle, setup_driver_lot, window

API = "/api/v1"


async def test_booking_creates_in_app_and_email_rows(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    inapp = await Notification.find({"user_id": d.id, "channel": "IN_APP", "type": "BOOKING_CONFIRMED"}).to_list()
    email = await Notification.find({"user_id": d.id, "channel": "EMAIL"}).to_list()
    assert len(inapp) == 1 and len(email) == 1 and email[0].meta["status"] == "outbox"


async def test_list_unread_and_mark_read(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    h = auth(d)
    r = (await client.get(f"{API}/notifications", headers=h)).json()
    assert r["unread_count"] == 1 and r["total"] == 1  # e-mail log rows are not shown in the bell
    nid = r["items"][0]["id"]
    assert (await client.post(f"{API}/notifications/{nid}/read", headers=h)).json()["is_read"] is True
    assert (await client.get(f"{API}/notifications?unread=true", headers=h)).json()["total"] == 0


async def test_mark_all_read(client):
    d, v, lot, _ = await setup_driver_lot(slots=3)
    v2 = await make_vehicle(d)
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    await book(client, d, lot, v2, s, e)
    h = auth(d)
    assert (await client.get(f"{API}/notifications", headers=h)).json()["unread_count"] == 2
    await client.post(f"{API}/notifications/read-all", headers=h)
    assert (await client.get(f"{API}/notifications", headers=h)).json()["unread_count"] == 0


async def test_cannot_mark_other_users_notification(client):
    d, v, lot, _ = await setup_driver_lot()
    other = await make_user()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    nid = (await client.get(f"{API}/notifications", headers=auth(d))).json()["items"][0]["id"]
    assert (await client.post(f"{API}/notifications/{nid}/read", headers=auth(other))).status_code == 403


async def test_new_notification_is_pushed_via_realtime(client):
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    await book(client, d, lot, v, s, e)
    pushes = [(data, room) for ev, data, room in RealtimeService.events if ev == "notification:new"]
    assert pushes and pushes[0][1] == f"user:{d.id}" and pushes[0][0]["notification"]["type"] == "BOOKING_CONFIRMED"


async def test_lot_full_alerts_admins_once_per_30_minutes(client):
    admin = await make_user("admin", email="boss@test.pk")
    lot, _ = await make_lot(slots=1)
    d1, d2 = await make_user(), await make_user()
    v1, v2 = await make_vehicle(d1), await make_vehicle(d2)
    s, e = window(5, 1)  # starts soon -> slot RESERVED -> lot is full
    await book(client, d1, lot, v1, s, e)
    alerts = await Notification.find({"user_id": admin.id, "type": "LOT_FULL", "channel": "IN_APP"}).to_list()
    assert len(alerts) == 1 and any(m["template"] == "lot_full_admin" and m["to"] == "boss@test.pk" for m in EmailService.sent)
    from app.services.lot_service import LotService
    assert await LotService.check_lot_full(lot.id) is True  # still full, but throttled
    assert await Notification.find({"user_id": admin.id, "type": "LOT_FULL", "channel": "IN_APP"}).count() == 1


async def test_email_failure_does_not_break_booking(client, monkeypatch):
    from app.config import settings
    import aiosmtplib
    async def boom(*a, **k):
        raise ConnectionError("smtp down")
    monkeypatch.setattr(aiosmtplib, "send", boom)
    settings.SMTP_USER = "user@example.com"
    settings.SMTP_PASSWORD = "x"
    d, v, lot, _ = await setup_driver_lot()
    s, e = window(120, 1)
    r = await book(client, d, lot, v, s, e)
    assert r.status_code == 201
    assert EmailService.sent[-1]["status"] == "failed"

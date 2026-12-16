from datetime import timedelta

from app.models.booking import Booking
from app.models.enums import SlotStatus
from app.models.notification import Notification
from app.models.parking_slot import ParkingSlot
from app.services.email_service import EmailService
from app.services.scheduler import Scheduler
from tests.helpers import auth, book, make_user, setup_driver_lot, window

API = "/api/v1"


async def checked_in(client, clock, hours=1, start_in=5):
    d, v, lot, slots = await setup_driver_lot(rate=100, penalty=100, grace=10)
    att = await make_user("attendant", lot=lot)
    s, e = window(start_in, hours, clock.now)
    b = (await book(client, d, lot, v, s, e)).json()
    await client.post(f"{API}/gate/check-in", headers=auth(att), json={"qr_token": b["qr_token"]})
    return d, lot, slots, att, b


async def test_reserve_upcoming_marks_slot_reserved_when_within_30_minutes(client, clock):
    d, v, lot, slots = await setup_driver_lot(slots=1)
    s, e = window(90, 1, clock.now)
    await book(client, d, lot, v, s, e)
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.FREE
    clock.advance(minutes=65)  # start is now 25 min away
    assert await Scheduler.reserve_upcoming() == 1
    assert (await ParkingSlot.get(slots[0].id)).status == SlotStatus.RESERVED
    assert await Scheduler.reserve_upcoming() == 1  # idempotent: still reserved, no error / change


async def test_expiry_reminder_sent_once_15_minutes_before_end(client, clock):
    d, lot, slots, att, b = await checked_in(client, clock, hours=1)
    assert await Scheduler.expiry_reminders() == 0  # too early
    clock.advance(minutes=5 + 50)  # 10 minutes before end
    assert await Scheduler.expiry_reminders() == 1
    assert await Scheduler.expiry_reminders() == 0
    assert await Notification.find({"user_id": d.id, "type": "EXPIRY_REMINDER", "channel": "IN_APP"}).count() == 1
    mail = next(m for m in EmailService.sent if m["template"] == "expiry_reminder")
    assert "Extend now" in mail["html"]


async def test_overstay_alert_after_grace_notifies_driver_and_attendant(client, clock):
    d, lot, slots, att, b = await checked_in(client, clock, hours=1)
    clock.advance(minutes=5 + 60 + 5)  # inside grace
    assert await Scheduler.overstay_alerts() == 0
    clock.advance(minutes=10)  # beyond grace
    assert await Scheduler.overstay_alerts() == 1
    assert await Scheduler.overstay_alerts() == 0
    assert await Notification.find({"user_id": d.id, "type": "OVERSTAY_ALERT", "channel": "IN_APP"}).count() == 1
    assert await Notification.find({"user_id": att.id, "type": "OVERSTAY_ALERT"}).count() == 1
    assert any(m["template"] == "overstay_alert" for m in EmailService.sent)


async def test_run_all_once_returns_summary(client, clock):
    res = await Scheduler.run_all_once()
    assert set(res) == {"reserve_upcoming", "no_show_sweep", "expiry_reminders", "overstay_alerts"}


async def test_receipt_numbers_are_sequential_and_unique(client, clock):
    nums = []
    for _ in range(3):
        d, lot, slots, att, b = await checked_in(client, clock, hours=1)
        clock.advance(minutes=65)
        r = await client.post(f"{API}/gate/check-out", headers=auth(att), json={"qr_token": b["qr_token"]})
        nums.append(r.json()["receipt_no"])
        clock.advance(minutes=1)
    assert len(set(nums)) == 3 and [int(n.split("-")[-1]) for n in nums] == [1, 2, 3]

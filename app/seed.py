"""Demo data: `python -m app.seed [--reset]`.  Creates users, 8 lots, 60 days of history, reviews, favourites, notifications."""
import asyncio
import random
import sys
from datetime import timedelta

from beanie import PydanticObjectId

from app.core import timeutil as tu
from app.core.security import hash_password
from app.models import ALL_MODELS
from app.models.booking import Booking
from app.models.enums import (BookingStatus, Channel, NotificationType, PaymentStatus, PaymentType, Role, SlotStatus, SlotType, VehicleType)
from app.models.favorite import Favorite
from app.models.notification import Notification
from app.models.parking_lot import ParkingLot
from app.models.parking_slot import ParkingSlot
from app.models.payment import Payment
from app.models.pricing_rule import PeakWindow, PricingRule
from app.models.receipt import Receipt
from app.models.review import Review
from app.models.user import User
from app.models.vehicle import Vehicle
from app.services.lot_service import LotService
from app.services.pricing_service import PricingService
from app.services.qr_service import QRService

RNG = random.Random(2026)

LOTS = [  # name, address, area, lat, lng, slots, rate, cover, ev, rating target
    ("Saddar Bazaar Parking", "Bank Road, Saddar", "Rawalpindi", 33.5973, 73.0479, 40, 80, True, False, 4.1),
    ("Raja Bazaar Plaza", "Raja Bazaar Main Chowk", "Rawalpindi", 33.6128, 73.0553, 30, 60, False, False, 3.8),
    ("Rawalpindi Railway Station", "Railway Road", "Rawalpindi", 33.6008, 73.0377, 36, 70, True, False, 3.9),
    ("PIMS Hospital Islamabad", "G-8/3, Ibn-e-Sina Road", "Islamabad", 33.7048, 73.0555, 50, 100, True, True, 4.3),
    ("Centaurus Mall", "F-8 Markaz, Jinnah Avenue", "Islamabad", 33.7077, 73.0500, 20, 200, True, True, 4.7),
    ("Blue Area Central", "Jinnah Avenue, Blue Area", "Islamabad", 33.7100, 73.0600, 60, 150, True, True, 4.4),
    ("Giga Mall DHA-II", "GT Road, DHA Phase II", "Islamabad", 33.5266, 73.1540, 45, 120, True, True, 4.5),
    ("NUST MCS Campus", "Humayun Road, Rawalpindi Cantt", "Rawalpindi", 33.6485, 73.0820, 24, 60, False, False, 4.0),
]
FIRST = ["Ahmed", "Fatima", "Bilal", "Hira", "Zain", "Ayesha", "Hamza", "Mariam", "Omar", "Noor", "Talha", "Iqra"]
LAST = ["Khan", "Malik", "Raza", "Butt", "Sheikh", "Qureshi", "Chaudhry", "Awan", "Mirza", "Abbasi"]
MODELS = ["Toyota Corolla", "Honda City", "Suzuki Alto", "Suzuki Cultus", "Honda Civic", "Toyota Yaris", "KIA Sportage", "Honda CD-70", "MG HS", "Hyundai Tucson"]
PEAK_W = {7: 3, 8: 8, 9: 9, 10: 7, 11: 5, 12: 4, 13: 4, 14: 3, 15: 3, 16: 5, 17: 9, 18: 10, 19: 7, 20: 4, 21: 2, 22: 1}


def plate() -> str:
    return f"{RNG.choice(['LEA', 'LEB', 'RIA', 'RIB', 'ICT', 'AEJ', 'BKA'])}-{RNG.randint(1000, 9999)}"


def local_to_utc(day, hour, minute=0):
    return tu.from_local(tu.to_local(tu.utcnow()).replace(hour=hour, minute=minute, second=0, microsecond=0) - timedelta(days=day))


async def wipe() -> None:
    for m in ALL_MODELS:
        await m.find_all().delete()
    await Receipt.get_motor_collection().database["counters"].delete_many({})


async def seed_if_empty() -> None:
    if await User.find({}).count() == 0:
        await seed()


async def seed(reset: bool = False) -> None:
    if reset:
        await wipe()
    now = tu.utcnow()
    pw_user, pw_admin = hash_password("Pass@1234"), hash_password("Admin@1234")

    # ----------------------------------------------------------- lots / slots / pricing
    lots, slots_by_lot, rules = [], {}, {}
    for name, addr, area, lat, lng, n, rate, cover, ev, _ in LOTS:
        lot = ParkingLot(name=name, address=addr, area=area, lat=lat, lng=lng, has_cover=cover, has_ev=ev, opening_hours="24/7" if n > 30 else "06:00 - 23:00",
                         description=f"Secure, CCTV-monitored parking at {name}. {'Covered bays available. ' if cover else ''}{'EV charging bays available.' if ev else ''}")
        lot.sync_location()
        await lot.insert()
        lots.append(lot)
        slots = []
        for i in range(1, n + 1):
            if ev and i <= max(2, n // 10):
                t, pfx = SlotType.EV_CHARGING, "E"
            elif i > n - max(2, n // 12):
                t, pfx = SlotType.DISABLED, "D"
            elif cover and i % 3 == 0:
                t, pfx = SlotType.COVERED, "C"
            else:
                t, pfx = SlotType.STANDARD, "A"
            slots.append(ParkingSlot(lot_id=lot.id, slot_number=f"{pfx}{i:02d}", slot_type=t))
        await ParkingSlot.insert_many(slots)
        slots_by_lot[lot.id] = await ParkingSlot.find({"lot_id": lot.id}).to_list()
        rule = PricingRule(lot_id=lot.id, base_rate_per_hour=rate, peak_windows=[PeakWindow(start="08:00", end="11:00"), PeakWindow(start="17:00", end="20:00")],
                           peak_multiplier=1.5, overstay_penalty_per_hour=round(rate * 1.0), grace_minutes=10, ev_surcharge_per_hour=40 if ev else 0)
        await rule.insert()
        rules[lot.id] = rule

    # ----------------------------------------------------------- users
    admin = User(name="SmartPak Admin", email="admin@smartpak.pk", phone="0300-0000001", password_hash=pw_admin, role=Role.admin)
    await admin.insert()
    attendants = []
    for email, nm, lot in (("gate.saddar@smartpak.pk", "Gate Saddar", lots[0]), ("gate.centaurus@smartpak.pk", "Gate Centaurus", lots[4]),
                           ("gate.pims@smartpak.pk", "Gate PIMS", lots[3])):
        u = User(name=nm, email=email, phone="0300-1112223", password_hash=pw_user, role=Role.attendant, assigned_lot_id=lot.id)
        await u.insert()
        attendants.append(u)
    named = [("Ali Raza", "ali@smartpak.pk", 9000), ("Sara Khan", "sara@smartpak.pk", 6500), ("Usman Tariq", "usman@smartpak.pk", 5200)]
    drivers = []
    for nm, em, bal in named:
        u = User(name=nm, email=em, phone=f"0321-{RNG.randint(1000000, 9999999)}", password_hash=pw_user, wallet_balance=bal)
        await u.insert()
        drivers.append(u)
    for i in range(1, 13):
        u = User(name=f"{RNG.choice(FIRST)} {RNG.choice(LAST)}", email=f"driver{i:02d}@smartpak.pk", phone=f"0333-{RNG.randint(1000000, 9999999)}",
                 password_hash=pw_user, wallet_balance=float(RNG.randrange(2000, 10001, 100)))
        await u.insert()
        drivers.append(u)
    vehicles: dict = {}
    used = set()
    for d in drivers:
        vs = []
        for k in range(RNG.choice([1, 2])):
            p = plate()
            while p in used:
                p = plate()
            used.add(p)
            v = Vehicle(owner_id=d.id, plate_number=p, type=RNG.choice([VehicleType.CAR, VehicleType.CAR, VehicleType.SUV, VehicleType.BIKE, VehicleType.EV]) if k else VehicleType.CAR,
                        make_model=RNG.choice(MODELS))
            await v.insert()
            vs.append(v)
        vehicles[d.id] = vs

    # ----------------------------------------------------------- 60 days of history
    bookings, payments, receipts = [], [], []
    counters: dict = {}

    def next_receipt(dt) -> str:
        y = tu.to_local(dt).year
        counters[y] = counters.get(y, 0) + 1
        return f"SP-{y}-{counters[y]:06d}"

    weights = [8, 5, 7, 9, 10, 11, 8, 6]  # busier lots get more history
    hours, hw = list(PEAK_W.keys()), list(PEAK_W.values())
    for _ in range(620):
        lot = RNG.choices(lots, weights)[0]
        rule = rules[lot.id]
        drv = RNG.choice(drivers)
        veh = RNG.choice(vehicles[drv.id])
        slot = RNG.choice(slots_by_lot[lot.id])
        day = RNG.randint(1, 60)
        hr = RNG.choices(hours, hw)[0]
        start = local_to_utc(day, hr, RNG.choice([0, 15, 30, 45]))
        dur = RNG.choice([1, 1, 2, 2, 3, 4, 0.5, 6])
        end = start + timedelta(hours=dur)
        r = RNG.random()
        entry = start + timedelta(minutes=RNG.randint(0, 10))
        if r < 0.05:  # cancelled
            est = PricingService.compute(rule, start, end, slot.slot_type)["total"]
            refund = round(est * RNG.choice([1.0, 0.8]), 2)
            b = Booking(driver_id=drv.id, vehicle_id=veh.id, plate_number=veh.plate_number, lot_id=lot.id, slot_id=slot.id, slot_type=slot.slot_type, start_time=start,
                        end_time=end, status=BookingStatus.CANCELLED, qr_token="x", estimated_fee=est, final_fee=round(est - refund, 2), closed_at=start - timedelta(hours=2),
                        created_at=start - timedelta(days=1))
            b.id = PydanticObjectId()
            b.qr_token = QRService.make_token(b.id)
            bookings.append(b)
            payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=est, type=PaymentType.PREPAID, direction="debit", created_at=b.created_at))
            if refund:
                payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=refund, type=PaymentType.REFUND, direction="credit", created_at=b.closed_at))
            continue
        if r < 0.07:  # no-show
            est = PricingService.compute(rule, start, end, slot.slot_type)["total"]
            kept = min(est, rule.base_rate_per_hour)
            b = Booking(driver_id=drv.id, vehicle_id=veh.id, plate_number=veh.plate_number, lot_id=lot.id, slot_id=slot.id, slot_type=slot.slot_type, start_time=start,
                        end_time=end, status=BookingStatus.EXPIRED, qr_token="x", estimated_fee=est, final_fee=kept, closed_at=start + timedelta(minutes=16),
                        created_at=start - timedelta(days=1))
            b.id = PydanticObjectId()
            b.qr_token = QRService.make_token(b.id)
            bookings.append(b)
            payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=est, type=PaymentType.PREPAID, direction="debit", created_at=b.created_at))
            payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=round(est - kept, 2), type=PaymentType.REFUND, direction="credit", created_at=b.closed_at))
            continue
        over = RNG.choice([15, 25, 40, 70]) if RNG.random() < 0.16 else RNG.choice([-20, -10, -5, 0, 0, 5])
        exit_t = max(entry + timedelta(minutes=20), end + timedelta(minutes=over))
        est = PricingService.compute(rule, start, end, slot.slot_type)["total"]
        bd = PricingService.compute(rule, start, end, slot.slot_type, exit_t)
        bd["prepaid"], bd["settlement"] = est, round(bd["total"] - est, 2)
        b = Booking(driver_id=drv.id, vehicle_id=veh.id, plate_number=veh.plate_number, lot_id=lot.id, slot_id=slot.id, slot_type=slot.slot_type, start_time=start, end_time=end,
                    status=BookingStatus.COMPLETED, qr_token="x", estimated_fee=est, final_fee=bd["total"], entry_time=entry, exit_time=exit_t, closed_at=exit_t,
                    reminder_sent=True, overstay_alert_sent=over > 10, created_at=start - timedelta(days=RNG.randint(0, 3)))
        b.id = PydanticObjectId()
        b.qr_token = QRService.make_token(b.id)
        bookings.append(b)
        payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=est, type=PaymentType.PREPAID, direction="debit", created_at=b.created_at))
        pid = None
        if bd["settlement"] > 0:
            p = Payment(user_id=drv.id, booking_id=b.id, amount=bd["settlement"], type=PaymentType.SETTLEMENT, direction="debit", created_at=exit_t)
            p.id = pid = PydanticObjectId()
            payments.append(p)
        receipts.append(Receipt(booking_id=b.id, payment_id=pid, receipt_no=next_receipt(exit_t), breakdown=bd, issued_at=exit_t, created_at=exit_t))

    # ----------------------------------------------------------- live state: checked-in + upcoming
    def live(lot, slot, drv, veh, start_ago, remaining, walk=False, plate_no=None):
        rule = rules[lot.id]
        start = now - timedelta(minutes=start_ago)
        end = now + timedelta(minutes=remaining)
        est = PricingService.compute(rule, start, end, slot.slot_type)["total"]
        b = Booking(driver_id=None if walk else drv.id, vehicle_id=None if walk else veh.id, plate_number=plate_no or veh.plate_number, lot_id=lot.id, slot_id=slot.id,
                    slot_type=slot.slot_type, start_time=start, end_time=end, status=BookingStatus.CHECKED_IN, qr_token="x", estimated_fee=est,
                    entry_time=start + timedelta(minutes=3), is_walk_in=walk, created_at=start - timedelta(hours=3), reminder_sent=remaining > 15)
        b.id = PydanticObjectId()
        b.qr_token = QRService.make_token(b.id)
        bookings.append(b)
        payments.append(Payment(user_id=None if walk else drv.id, booking_id=b.id, amount=est, type=PaymentType.PREPAID, direction="debit",
                                method="cash" if walk else "wallet", created_at=b.created_at))

    cent = lots[4]
    cs = [s for s in slots_by_lot[cent.id] if s.slot_type != SlotType.EV_CHARGING or True]
    for i, s in enumerate(cs[:19]):  # Centaurus ~95% full
        live(cent, s, None, None, RNG.randint(20, 150), RNG.choice([20, 45, 80, 120, 150]) if i != 3 else -25, walk=True, plate_no=plate())
    ali, sara, usman = drivers[0], drivers[1], drivers[2]
    for lot_i, drv, ago, rem in ((3, ali, 35, 85), (0, sara, 70, 12), (5, usman, 50, -22)):  # ali active, sara ending soon, usman overstaying
        lot = lots[lot_i]
        s = [x for x in slots_by_lot[lot.id] if x.slot_type == SlotType.STANDARD][RNG.randint(0, 5)]
        live(lot, s, drv, vehicles[drv.id][0], ago, rem)
    for lot_i in (1, 2, 6, 7, 5, 0):
        lot = lots[lot_i]
        for s in RNG.sample([x for x in slots_by_lot[lot.id] if x.slot_type == SlotType.STANDARD], 3 if lot_i != 7 else 2):
            d = RNG.choice(drivers[3:])
            live(lot, s, d, vehicles[d.id][0], RNG.randint(15, 120), RNG.randint(25, 160))
    # upcoming confirmed bookings
    upcoming = [(ali, 3, 26, 3), (ali, 6, 52, 2), (sara, 5, 5, 2), (sara, 4, 40, 4), (usman, 1, 20, 2), (usman, 2, 74, 3)]
    for drv, lot_i, start_h, dur in upcoming:
        lot, rule = lots[lot_i], rules[lots[lot_i].id]
        s = [x for x in slots_by_lot[lot.id] if x.slot_type == SlotType.STANDARD][-1 - RNG.randint(0, 3)]
        start = (now + timedelta(minutes=start_h * 60 // 4 + 20)).replace(second=0, microsecond=0)
        if lot_i == 4:
            s = slots_by_lot[lot.id][-1]
        end = start + timedelta(hours=dur)
        est = PricingService.compute(rule, start, end, s.slot_type)["total"]
        b = Booking(driver_id=drv.id, vehicle_id=vehicles[drv.id][-1].id, plate_number=vehicles[drv.id][-1].plate_number, lot_id=lot.id, slot_id=s.id, slot_type=s.slot_type,
                    start_time=start, end_time=end, status=BookingStatus.CONFIRMED, qr_token="x", estimated_fee=est, created_at=now - timedelta(hours=2))
        b.id = PydanticObjectId()
        b.qr_token = QRService.make_token(b.id)
        bookings.append(b)
        payments.append(Payment(user_id=drv.id, booking_id=b.id, amount=est, type=PaymentType.PREPAID, direction="debit", created_at=b.created_at))

    await Booking.insert_many(bookings)
    await Payment.insert_many(payments)
    await Receipt.insert_many(receipts)
    db = Receipt.get_motor_collection().database["counters"]
    for y, c in counters.items():
        await db.update_one({"_id": f"receipt-{y}"}, {"$set": {"seq": c}}, upsert=True)

    # ----------------------------------------------------------- slot statuses derived from live bookings
    by_slot: dict = {}
    for b in bookings:
        if b.status in (BookingStatus.CHECKED_IN, BookingStatus.CONFIRMED):
            by_slot.setdefault(b.slot_id, []).append(b)
    for lot in lots:
        for s in slots_by_lot[lot.id]:
            st = LotService.compute_status(s, by_slot.get(s.id, []), now)
            if st != s.status:
                s.status = SlotStatus(st)
                await s.save()
    ms = [s for s in slots_by_lot[lots[5].id] if s.status == SlotStatus.FREE][:2]
    for s in ms:  # two bays under maintenance for the admin demo
        s.status = SlotStatus.MAINTENANCE
        await s.save()

    # ----------------------------------------------------------- reviews & favourites
    for lot, meta in zip(lots, LOTS):
        target = meta[9]
        who = [b.driver_id for b in bookings if b.lot_id == lot.id and b.status == BookingStatus.COMPLETED]
        uniq = list(dict.fromkeys(who))[:8]
        ratings = []
        comments = ["Easy to find and very secure.", "Slots are well marked, quick entry with the QR ticket.", "A bit crowded at peak hours but fair price.",
                    "Great app experience, the live availability is spot on.", "Clean, covered and staff are helpful.", "Peak surcharge is high, otherwise good."]
        for i, did in enumerate(uniq):
            rating = max(1, min(5, round(RNG.gauss(target, 0.7))))
            ratings.append(rating)
            d = next(x for x in drivers if x.id == did)
            await Review(lot_id=lot.id, driver_id=did, driver_name=d.name, rating=rating, comment=comments[i % len(comments)], created_at=now - timedelta(days=RNG.randint(1, 50))).insert()
        if ratings:
            lot.rating_count, lot.rating_avg = len(ratings), round(sum(ratings) / len(ratings), 2)
            await lot.save()
    for drv, idxs in ((ali, (3, 4, 6)), (sara, (0, 4)), (usman, (5, 7))):
        for i in idxs:
            await Favorite(driver_id=drv.id, lot_id=lots[i].id).insert()

    # ----------------------------------------------------------- notifications
    for d in drivers[:6]:
        rows = [(NotificationType.WELCOME, "Welcome to SmartPak", "Your account is ready. Reserve your first slot today.", True),
                (NotificationType.PAYMENT_RECEIPT, "Receipt ready", "Your latest parking receipt is available in My Bookings.", True),
                (NotificationType.BOOKING_CONFIRMED, "Booking confirmed", "Your upcoming booking is confirmed. Show the QR code at the gate.", False),
                (NotificationType.EXPIRY_REMINDER, "Your parking time ends soon", "Extend your booking to avoid overstay penalties.", False)]
        for i, (t, title, msg, read) in enumerate(rows):
            await Notification(user_id=d.id, type=t, title=title, message=msg, channel=Channel.IN_APP, is_read=read, created_at=now - timedelta(hours=6 * (i + 1))).insert()
    await Notification(user_id=admin.id, type=NotificationType.LOT_FULL, title="Centaurus Mall is nearly full", message="19 of 20 slots are occupied.", channel=Channel.IN_APP,
                       created_at=now - timedelta(minutes=10)).insert()

    print("\n=== SmartPak demo data created ===")
    print(f"Lots: {len(lots)}  Users: {1 + len(attendants) + len(drivers)}  Bookings: {len(bookings)}  Receipts: {len(receipts)}")
    print("\nRole        E-mail                         Password")
    print("admin       admin@smartpak.pk              Admin@1234")
    for a in attendants:
        print(f"attendant   {a.email:<30} Pass@1234")
    for d in drivers[:3]:
        print(f"driver      {d.email:<30} Pass@1234")
    print("driver      driver01..12@smartpak.pk       Pass@1234\n")


if __name__ == "__main__":
    from app.database import init_db
    from app.core.logging import setup_logging

    setup_logging()

    async def _main():
        await init_db()
        await seed(reset="--reset" in sys.argv)

    asyncio.run(_main())

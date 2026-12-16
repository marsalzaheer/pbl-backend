"""Gate operations for attendants: verify QR, check-in, check-out, walk-in, cash collection."""
from datetime import timedelta

from beanie import PydanticObjectId

from app.config import settings
from app.core import timeutil as tu
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.models.booking import Booking
from app.models.enums import BookingStatus, NotificationType, PaymentStatus, PaymentType, SlotStatus
from app.models.vehicle import Vehicle
from app.notifications.channels import EmailPayload
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, SlotRepository
from app.repositories.payment_repo import PaymentRepository
from app.repositories.user_repo import UserRepository
from app.services.booking_service import BookingService, lot_lock
from app.services.conflict_checker import ConflictChecker
from app.services.lot_service import LotService
from app.services.notification_service import NotificationService
from app.services.payment_service import PaymentService
from app.services.pricing_service import PricingService, money
from app.services.qr_service import QRService
from app.services.realtime import RealtimeService
from app.services.receipt_service import ReceiptService
from app.services.waitlist_service import WaitlistService

EARLY_ALLOWANCE = timedelta(minutes=15)


def _v(x):
    return getattr(x, "value", x)


class GateService:
    @classmethod
    async def lot_for(cls, user, lot_id=None):
        """Attendants are pinned to their assigned lot; admins may pass lot_id (default: first lot)."""
        if _v(user.role) == "attendant":
            if not user.assigned_lot_id:
                raise forbidden("No parking lot is assigned to your account", "NO_LOT_ASSIGNED")
            lot = await LotRepository.get(user.assigned_lot_id)
        elif lot_id:
            lot = await LotRepository.get(lot_id)
        else:
            lots = await LotRepository.all()
            lot = lots[0] if lots else None
        if not lot:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        return lot

    # ------------------------------------------------------------------ status board
    @classmethod
    async def lot_status(cls, user, lot_id=None) -> dict:
        lot = await cls.lot_for(user, lot_id)
        slots = await SlotRepository.by_lot(lot.id)
        active = await BookingRepository.find({"lot_id": lot.id, "status": {"$in": ["CONFIRMED", "CHECKED_IN"]}}, sort="start_time")
        by_slot: dict = {}
        for b in active:
            by_slot.setdefault(b.slot_id, []).append(b)
        now = tu.utcnow()
        rows = []
        for s in slots:
            cur = None
            for b in by_slot.get(s.id, []):
                if _v(b.status) == "CHECKED_IN" or b.start_time <= now + timedelta(minutes=30):
                    cur = b
                    break
            rows.append({"id": str(s.id), "slot_number": s.slot_number, "slot_type": _v(s.slot_type), "status": _v(s.status),
                         "booking": {"id": str(cur.id), "plate": cur.plate_number, "status": _v(cur.status), "start": tu.iso(cur.start_time),
                                     "end": tu.iso(cur.end_time), "qr_token": cur.qr_token,
                                     "overstaying": _v(cur.status) == "CHECKED_IN" and cur.end_time < now} if cur else None})
        day_start = tu.from_local(tu.to_local(now).replace(hour=0, minute=0, second=0, microsecond=0))
        today = await BookingRepository.find(
            {"lot_id": lot.id, "$or": [{"entry_time": {"$gte": day_start}}, {"exit_time": {"$gte": day_start}}]}, sort="-start_time", limit=40)
        feed = []
        for b in today:
            if b.exit_time and b.exit_time >= day_start:
                feed.append({"time": tu.iso(b.exit_time), "kind": "CHECK_OUT", "plate": b.plate_number, "amount": b.final_fee})
            if b.entry_time and b.entry_time >= day_start:
                feed.append({"time": tu.iso(b.entry_time), "kind": "WALK_IN" if b.is_walk_in else "CHECK_IN", "plate": b.plate_number, "amount": None})
        feed.sort(key=lambda x: x["time"], reverse=True)
        return {"lot": {"id": str(lot.id), "name": lot.name, "area": lot.area}, "counts": LotService.count_slots(slots),
                "slots": rows, "activity": feed[:25]}

    # ------------------------------------------------------------------ resolve / verify
    @classmethod
    async def _resolve(cls, user, qr_token=None, booking_id=None, plate=None, lot_id=None):
        lot = await cls.lot_for(user, lot_id)
        b = None
        if qr_token:
            b = await BookingRepository.get(QRService.parse(qr_token))  # raises INVALID_QR for tampered tokens
        elif booking_id:
            b = await BookingRepository.get(booking_id)
        elif plate:
            p = plate.strip().upper().replace(" ", "")
            rows = await BookingRepository.find({"lot_id": lot.id, "plate_number": p, "status": {"$in": ["CHECKED_IN", "CONFIRMED"]}},
                                                sort="start_time")
            rows.sort(key=lambda x: (_v(x.status) != "CHECKED_IN", x.start_time))
            b = rows[0] if rows else None
        if b is None:
            raise not_found("No matching booking found", "BOOKING_NOT_FOUND")
        if b.lot_id != lot.id:
            raise bad_request("WRONG_LOT", "This ticket is for a different parking lot")
        return lot, b

    @staticmethod
    def _check_state(b: Booking, now) -> dict:
        st = _v(b.status)
        if st == "COMPLETED":
            raise conflict("ALREADY_USED", "This ticket has already been used")
        if st in ("CANCELLED", "EXPIRED"):
            raise conflict("TICKET_INVALID", f"This booking was {st.lower()}")
        if st == "CONFIRMED" and now < b.start_time - EARLY_ALLOWANCE:
            mins = int((b.start_time - EARLY_ALLOWANCE - now).total_seconds() // 60) + 1
            raise conflict("TOO_EARLY", f"Too early - check-in opens in {mins} min", minutes=mins)
        return {"can_check_in": st == "CONFIRMED", "can_check_out": st == "CHECKED_IN"}

    @classmethod
    async def verify(cls, user, qr_token=None, plate=None, lot_id=None) -> dict:
        lot, b = await cls._resolve(user, qr_token=qr_token, plate=plate, lot_id=lot_id)
        flags = cls._check_state(b, tu.utcnow())
        out = {"booking": (await BookingService.view([b]))[0], **flags}
        if flags["can_check_out"]:
            out["fee_preview"] = await cls._final_breakdown(b, tu.utcnow())
        drv = await UserRepository.get(b.driver_id) if b.driver_id else None
        out["driver"] = {"name": drv.name, "phone": drv.phone} if drv else {"name": "Walk-in customer", "phone": ""}
        return out

    # ------------------------------------------------------------------ check-in
    @classmethod
    async def check_in(cls, user, booking_id=None, qr_token=None, lot_id=None) -> dict:
        lot, b = await cls._resolve(user, qr_token=qr_token, booking_id=booking_id, lot_id=lot_id)
        now = tu.utcnow()
        flags = cls._check_state(b, now)
        if not flags["can_check_in"]:
            raise conflict("INVALID_STATE", "This vehicle is already checked in")
        async with lot_lock(lot.id):
            b = await BookingRepository.get(b.id)
            slot = await SlotRepository.get(b.slot_id)
            if _v(slot.status) == SlotStatus.OCCUPIED.value:  # previous vehicle still inside -> use another free slot of the same type
                alt = await ConflictChecker.pick_slot(lot.id, b.slot_type, now, b.end_time)
                if alt is None:
                    raise conflict("SLOT_OCCUPIED", "Slot is still occupied and no alternative slot is free")
                old, b.slot_id, slot = slot, alt.id, alt
                await LotService.refresh_slot(old)
            b.status, b.entry_time = BookingStatus.CHECKED_IN, now
            await b.save()
        await LotService.refresh_slot(slot)
        await RealtimeService.booking_update(b.driver_id, b.id, "CHECKED_IN", lot.id)
        return {"booking": (await BookingService.view([b]))[0], "slot_number": slot.slot_number}

    # ------------------------------------------------------------------ check-out
    @classmethod
    async def _final_breakdown(cls, b: Booking, exit_time) -> dict:
        rule = await PricingService.get_rule(b.lot_id)
        if b.is_walk_in and exit_time < b.end_time:
            exit_time = b.end_time  # walk-ins pay their hours in cash up front; there is no wallet to refund into
        bd = PricingService.compute(rule, b.start_time, b.end_time, b.slot_type, exit_time)
        bd["prepaid"] = b.estimated_fee
        bd["settlement"] = money(bd["total"] - b.estimated_fee)
        return bd

    @classmethod
    async def check_out(cls, user, booking_id=None, qr_token=None, plate=None, lot_id=None) -> dict:
        lot, b = await cls._resolve(user, qr_token=qr_token, booking_id=booking_id, plate=plate, lot_id=lot_id)
        if _v(b.status) != BookingStatus.CHECKED_IN.value:
            raise conflict("INVALID_STATE", "Only checked-in vehicles can be checked out")
        now = tu.utcnow()
        async with lot_lock(lot.id):
            b = await BookingRepository.get(b.id)
            if _v(b.status) != BookingStatus.CHECKED_IN.value:
                raise conflict("INVALID_STATE", "Vehicle already checked out")
            bd = await cls._final_breakdown(b, now)
            diff = bd["settlement"]
            b.status, b.exit_time, b.closed_at, b.final_fee = BookingStatus.COMPLETED, now, now, bd["total"]
            payment = None
            if diff > 0:
                paid = False
                if b.driver_id and not b.is_walk_in:
                    try:
                        await PaymentService.debit_wallet(b.driver_id, diff)
                        payment = await PaymentService.record(b.driver_id, diff, PaymentType.SETTLEMENT, "debit", booking_id=b.id,
                                                              note="Final fee settlement")
                        paid = True
                    except AppError as exc:
                        if exc.code != "INSUFFICIENT_FUNDS":
                            raise
                if not paid:  # wallet cannot cover the extra -> attendant collects cash at the gate
                    b.amount_due = diff
                    payment = await PaymentService.record(b.driver_id, diff, PaymentType.SETTLEMENT, "debit", booking_id=b.id, method="cash",
                                                          status=PaymentStatus.PENDING, note="Collect at gate")
            elif diff < 0 and b.driver_id:
                await PaymentService.credit_wallet(b.driver_id, -diff)
                payment = await PaymentService.record(b.driver_id, -diff, PaymentType.REFUND, "credit", booking_id=b.id, note="Early exit refund")
            await b.save()
            receipt = await ReceiptService.create(b, bd, payment.id if payment else None)
        slot = await SlotRepository.get(b.slot_id)
        await LotService.refresh_slot(slot)
        await RealtimeService.booking_update(b.driver_id, b.id, "COMPLETED", lot.id)
        await WaitlistService.process(lot.id, b.slot_type)
        await cls._send_receipt(b, receipt, lot, slot)
        return {"booking": (await BookingService.view([b]))[0], "breakdown": bd, "amount_due": b.amount_due,
                "receipt_no": receipt.receipt_no, "collect_at_gate": b.amount_due > 0}

    @staticmethod
    async def _send_receipt(b: Booking, receipt, lot, slot) -> None:
        drv = await UserRepository.get(b.driver_id) if b.driver_id else None
        if not drv:
            return
        pdf = ReceiptService.pdf(receipt, b, drv.name, lot.name, slot.slot_number)
        bd = receipt.breakdown
        ctx = {"receipt_no": receipt.receipt_no, "lot_name": lot.name, "plate": b.plate_number, "bd": bd, "total": f"{bd['total']:,.0f}",
               "entry": tu.fmt_local(b.entry_time), "exit": tu.fmt_local(b.exit_time), "amount_due": b.amount_due,
               "link": f"{settings.FRONTEND_URL}/app/bookings"}
        await NotificationService.notify(
            drv, NotificationType.PAYMENT_RECEIPT, "Receipt ready", f"Receipt {receipt.receipt_no}: Rs {bd['total']:,.0f} for your visit to {lot.name}.",
            {"booking_id": str(b.id), "receipt_no": receipt.receipt_no, "link": "/app/bookings"},
            EmailPayload("receipt", f"Your SmartPak receipt {receipt.receipt_no}", ctx, attachments=[(f"{receipt.receipt_no}.pdf", pdf, "application/pdf")]))

    # ------------------------------------------------------------------ walk-in
    @classmethod
    async def walk_in(cls, user, plate: str, vtype: str, slot_type: str, hours: float, lot_id=None) -> dict:
        lot = await cls.lot_for(user, lot_id)
        plate = plate.strip().upper().replace(" ", "")
        if await BookingRepository.find({"plate_number": plate, "status": {"$in": ["CHECKED_IN", "CONFIRMED"]}, "lot_id": lot.id}, limit=1):
            raise conflict("VEHICLE_ALREADY_BOOKED", f"{plate} already has an active booking here")
        now = tu.utcnow()
        end = now + timedelta(hours=hours)
        rule = await PricingService.get_rule(lot.id)
        async with lot_lock(lot.id):
            slot = await ConflictChecker.pick_slot(lot.id, slot_type, now, end)
            if slot is None:
                raise AppError(409, "NO_SLOT_AVAILABLE", "No free slot of this type", {"can_join_waitlist": False})
            fee = PricingService.compute(rule, now, end, slot_type)["total"]
            veh = await Vehicle.find_one({"plate_number": plate})
            bid = PydanticObjectId()
            b = Booking(id=bid, driver_id=veh.owner_id if veh else None, vehicle_id=veh.id if veh else None, plate_number=plate, lot_id=lot.id,
                        slot_id=slot.id, slot_type=slot.slot_type, start_time=now, end_time=end, status=BookingStatus.CHECKED_IN,
                        qr_token=QRService.make_token(bid), estimated_fee=fee, entry_time=now, is_walk_in=True)
            await b.insert()
            await PaymentService.record(b.driver_id, fee, PaymentType.PREPAID, "debit", booking_id=b.id, method="cash", note=f"Walk-in cash ({vtype})")
        await LotService.refresh_slot(slot)
        await RealtimeService.booking_update(b.driver_id, b.id, "CHECKED_IN", lot.id)
        return {"booking": (await BookingService.view([b]))[0], "slot_number": slot.slot_number, "fee": fee, "ticket_token": b.qr_token}

    # ------------------------------------------------------------------ cash collection
    @classmethod
    async def collect(cls, user, booking_id, lot_id=None) -> dict:
        lot = await cls.lot_for(user, lot_id)
        b = await BookingRepository.get(booking_id)
        if not b or b.lot_id != lot.id:
            raise not_found("Booking not found in your lot", "BOOKING_NOT_FOUND")
        pending = await PaymentRepository.pending_for_booking(b.id)
        if not pending or b.amount_due <= 0:
            raise conflict("NOTHING_TO_COLLECT", "There is no outstanding amount for this booking")
        pending.status, pending.method, pending.note = PaymentStatus.SUCCESS, "cash", f"Collected at gate by {user.name}"
        await pending.save()
        collected = b.amount_due
        b.amount_due = 0
        await b.save()
        return {"collected": collected, "booking_id": str(b.id)}

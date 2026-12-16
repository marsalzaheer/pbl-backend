"""Reservations: create / extend / cancel / no-show. Conflict-safe via a per-lot lock + re-check inside it."""
import asyncio
from datetime import datetime, timedelta

from beanie import PydanticObjectId

from app.config import settings
from app.core import timeutil as tu
from app.core.errors import AppError, bad_request, conflict, forbidden, not_found
from app.models.booking import Booking
from app.models.enums import BookingStatus, NotificationType, PaymentType
from app.notifications.channels import EmailPayload
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, SlotRepository
from app.repositories.user_repo import UserRepository
from app.repositories.vehicle_repo import VehicleRepository
from app.services.conflict_checker import ConflictChecker
from app.services.lot_service import LotService
from app.services.notification_service import NotificationService
from app.services.payment_service import PaymentService
from app.services.pricing_service import PricingService, money
from app.services.qr_service import QRService
from app.services.realtime import RealtimeService
from app.services.waitlist_service import WaitlistService

_locks: dict = {}
MIN_DURATION, MAX_DURATION = timedelta(minutes=30), timedelta(hours=24)
NO_SHOW_AFTER = timedelta(minutes=15)


def _v(x):
    return getattr(x, "value", x)


def lot_lock(lot_id) -> asyncio.Lock:
    """One asyncio lock per (event loop, lot): serialises check-then-write sections for a lot."""
    key = (id(asyncio.get_running_loop()), str(lot_id))
    if key not in _locks:
        _locks[key] = asyncio.Lock()
    return _locks[key]


class BookingService:
    # ------------------------------------------------------------------ helpers
    @staticmethod
    def validate_window(start: datetime, end: datetime) -> None:
        now = tu.utcnow()
        if start < now - timedelta(minutes=5):
            raise bad_request("INVALID_TIME", "Start time cannot be in the past")
        if end <= start:
            raise bad_request("INVALID_TIME", "End time must be after the start time")
        d = end - start
        if d < MIN_DURATION or d > MAX_DURATION:
            raise bad_request("INVALID_DURATION", "Booking duration must be between 30 minutes and 24 hours")

    @staticmethod
    async def get_owned(user, booking_id) -> Booking:
        b = await BookingRepository.get(booking_id)
        if not b:
            raise not_found("Booking not found", "BOOKING_NOT_FOUND")
        if b.driver_id != user.id:
            raise forbidden("This booking belongs to another driver")
        return b

    @classmethod
    async def view(cls, bookings: list[Booking]) -> list[dict]:
        """Enrich bookings with lot / slot info and derived action flags (JSON-ready)."""
        from app.core.serialize import serialize
        lots = {l.id: l for l in await LotRepository.many({b.lot_id for b in bookings})}
        out, now = [], tu.utcnow()
        for b in bookings:
            slot = await SlotRepository.get(b.slot_id)
            lot = lots.get(b.lot_id)
            st = _v(b.status)
            d = serialize(b)
            d.update({"lot_name": lot.name if lot else "?", "lot_area": lot.area if lot else "", "lat": lot.lat if lot else None,
                      "lng": lot.lng if lot else None, "slot_number": slot.slot_number if slot else "?"})
            d["can_cancel"] = st == "CONFIRMED"
            d["can_extend"] = st in ("CONFIRMED", "CHECKED_IN")
            d["minutes_to_end"] = int((b.end_time - now).total_seconds() // 60) if st in ("CONFIRMED", "CHECKED_IN") else None
            d["ending_soon"] = st == "CHECKED_IN" and 0 <= (d["minutes_to_end"] or 0) <= 15
            d["overstaying"] = st == "CHECKED_IN" and b.end_time < now
            out.append(d)
        return out

    # ------------------------------------------------------------------ create
    @classmethod
    async def create(cls, driver, lot_id, vehicle_id, slot_type: str, start: datetime, end: datetime) -> Booking:
        cls.validate_window(start, end)
        lot = await LotRepository.get(lot_id)
        if not lot or not lot.is_active:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        vehicle = await VehicleRepository.get(vehicle_id)
        if not vehicle or vehicle.owner_id != driver.id:
            raise not_found("Vehicle not found in your garage", "VEHICLE_NOT_FOUND")
        rule = await PricingService.get_rule(lot.id)
        fee = PricingService.compute(rule, start, end, slot_type)["total"]

        async with lot_lock(lot.id):  # atomic section: check + debit + insert
            if await BookingRepository.vehicle_overlap(vehicle.id, start, end):
                raise conflict("VEHICLE_ALREADY_BOOKED", f"{vehicle.plate_number} already has a booking in this time window")
            slot = await ConflictChecker.pick_slot(lot.id, slot_type, start, end)
            if slot is None:
                raise AppError(409, "NO_SLOT_AVAILABLE", "No slot of this type is available for the selected time",
                               {"can_join_waitlist": True, "lot_id": str(lot.id), "slot_type": slot_type})
            await PaymentService.debit_wallet(driver.id, fee)  # may raise 402 before anything is stored
            bid = PydanticObjectId()
            booking = Booking(id=bid, driver_id=driver.id, vehicle_id=vehicle.id, plate_number=vehicle.plate_number, lot_id=lot.id,
                              slot_id=slot.id, slot_type=slot.slot_type, start_time=start, end_time=end,
                              qr_token=QRService.make_token(bid), estimated_fee=fee)
            try:
                await booking.insert()
            except Exception:
                await PaymentService.credit_wallet(driver.id, fee)
                raise
            await PaymentService.record(driver.id, fee, PaymentType.PREPAID, "debit", booking_id=booking.id, note="Pre-paid estimate")

        await LotService.refresh_slot(slot)
        await RealtimeService.booking_update(driver.id, booking.id, "CONFIRMED", lot.id)
        await cls._send_confirmation(driver, booking, lot, slot)
        return booking

    @classmethod
    async def _send_confirmation(cls, driver, booking, lot, slot) -> None:
        ctx = {"lot_name": lot.name, "lot_address": lot.address, "slot_number": slot.slot_number, "plate": booking.plate_number,
               "start": tu.fmt_local(booking.start_time), "end": tu.fmt_local(booking.end_time), "fee": f"{booking.estimated_fee:,.0f}",
               "link": f"{settings.FRONTEND_URL}/app/bookings", "token": booking.qr_token}
        await NotificationService.notify(
            driver, NotificationType.BOOKING_CONFIRMED, "Booking confirmed",
            f"Slot {slot.slot_number} at {lot.name} is yours from {ctx['start']} to {ctx['end']}.",
            {"booking_id": str(booking.id), "link": "/app/bookings"},
            EmailPayload("booking_confirmed", f"Booking confirmed - {lot.name}", ctx, qr_png=QRService.png(booking.qr_token)))

    @classmethod
    async def resend_confirmation(cls, driver, booking_id) -> None:
        b = await cls.get_owned(driver, booking_id)
        lot, slot = await LotRepository.get(b.lot_id), await SlotRepository.get(b.slot_id)
        await cls._send_confirmation(driver, b, lot, slot)

    # ------------------------------------------------------------------ list
    @classmethod
    async def list(cls, driver, bucket: str | None, statuses: list[str] | None, start_from, start_to, page, size):
        if bucket == "upcoming":
            statuses = ["CONFIRMED"]
        elif bucket == "active":
            statuses = ["CHECKED_IN"]
        elif bucket == "history":
            statuses = ["COMPLETED", "CANCELLED", "EXPIRED"]
        items, total = await BookingRepository.list_for_driver(driver.id, statuses, start_from, start_to, page, size)
        if bucket == "upcoming":
            items.sort(key=lambda b: b.start_time)
        return await cls.view(items), total

    # ------------------------------------------------------------------ cancel
    @staticmethod
    def refund_terms(b: Booking, now: datetime | None = None) -> tuple[float, float]:
        now = now or tu.utcnow()
        pct = 1.0 if (b.start_time - now) >= timedelta(minutes=60) else 0.8
        return pct, money(b.estimated_fee * pct)

    @classmethod
    async def cancel_preview(cls, driver, booking_id) -> dict:
        b = await cls.get_owned(driver, booking_id)
        pct, refund = cls.refund_terms(b)
        return {"refund_percent": int(pct * 100), "refund_amount": refund, "retained": money(b.estimated_fee - refund), "paid": b.estimated_fee}

    @classmethod
    async def cancel(cls, driver, booking_id) -> dict:
        b = await cls.get_owned(driver, booking_id)
        if _v(b.status) != BookingStatus.CONFIRMED.value:
            raise conflict("INVALID_STATE", "Only upcoming (confirmed) bookings can be cancelled")
        pct, refund = cls.refund_terms(b)
        async with lot_lock(b.lot_id):
            b = await BookingRepository.get(b.id)
            if _v(b.status) != BookingStatus.CONFIRMED.value:
                raise conflict("INVALID_STATE", "Booking can no longer be cancelled")
            b.status, b.closed_at = BookingStatus.CANCELLED, tu.utcnow()
            b.final_fee = money(b.estimated_fee - refund)
            await b.save()
        await cls._refund(b, refund, "Cancellation refund")
        await cls._after_release(b)
        lot = await LotRepository.get(b.lot_id)
        await NotificationService.notify(
            driver, NotificationType.BOOKING_CANCELLED, "Booking cancelled",
            f"Your booking at {lot.name} was cancelled. Rs {refund:,.0f} ({int(pct * 100)}%) returned to your wallet.",
            {"booking_id": str(b.id)},
            EmailPayload("booking_cancelled", "Booking cancelled",
                         {"lot_name": lot.name, "refund": f"{refund:,.0f}", "percent": int(pct * 100), "start": tu.fmt_local(b.start_time)}))
        return {"booking": b, "refund_amount": refund, "refund_percent": int(pct * 100)}

    @staticmethod
    async def _refund(b: Booking, amount: float, note: str) -> None:
        if amount > 0 and b.driver_id:
            await PaymentService.credit_wallet(b.driver_id, amount)
            await PaymentService.record(b.driver_id, amount, PaymentType.REFUND, "credit", booking_id=b.id, note=note)

    @classmethod
    async def _after_release(cls, b: Booking) -> None:
        slot = await SlotRepository.get(b.slot_id)
        if slot:
            await LotService.refresh_slot(slot)
        await RealtimeService.booking_update(b.driver_id, b.id, _v(b.status), b.lot_id)
        await WaitlistService.process(b.lot_id, b.slot_type)

    # ------------------------------------------------------------------ extend
    @classmethod
    async def extend_preview(cls, driver, booking_id, new_end: datetime) -> dict:
        b = await cls.get_owned(driver, booking_id)
        return await cls._extension_quote(b, new_end)

    @classmethod
    async def _extension_quote(cls, b: Booking, new_end: datetime) -> dict:
        if _v(b.status) not in ("CONFIRMED", "CHECKED_IN"):
            raise conflict("INVALID_STATE", "Only active or upcoming bookings can be extended")
        if new_end <= b.end_time:
            raise bad_request("INVALID_TIME", "New end time must be after the current end time")
        if new_end - b.start_time > MAX_DURATION:
            raise bad_request("INVALID_DURATION", "A booking cannot exceed 24 hours in total")
        rule = await PricingService.get_rule(b.lot_id)
        new_total = PricingService.compute(rule, b.start_time, new_end, b.slot_type)["total"]
        return {"new_total": new_total, "extra": money(new_total - b.estimated_fee), "new_end": new_end}

    @classmethod
    async def extend(cls, driver, booking_id, new_end: datetime) -> Booking:
        b = await cls.get_owned(driver, booking_id)
        async with lot_lock(b.lot_id):
            b = await BookingRepository.get(b.id)
            quote = await cls._extension_quote(b, new_end)
            if await ConflictChecker.has_conflict(b.slot_id, b.end_time, new_end, exclude_id=b.id):
                raise conflict("EXTENSION_CONFLICT", "The slot is already booked by someone else after your current end time")
            await PaymentService.debit_wallet(driver.id, quote["extra"])
            b.end_time, b.estimated_fee = new_end, quote["new_total"]
            b.reminder_sent = False
            await b.save()
            await PaymentService.record(driver.id, quote["extra"], PaymentType.PREPAID, "debit", booking_id=b.id, note="Extension pre-payment")
        await RealtimeService.booking_update(driver.id, b.id, _v(b.status), b.lot_id)
        return b

    # ------------------------------------------------------------------ no-show
    @classmethod
    async def expire_no_show(cls, b: Booking) -> bool:
        """Mark a CONFIRMED booking EXPIRED, keep 1h at the base rate, refund the rest."""
        async with lot_lock(b.lot_id):
            b = await BookingRepository.get(b.id)
            if _v(b.status) != BookingStatus.CONFIRMED.value:
                return False
            rule = await PricingService.get_rule(b.lot_id)
            retained = min(b.estimated_fee, money(rule.base_rate_per_hour))
            refund = money(b.estimated_fee - retained)
            b.status, b.closed_at, b.final_fee = BookingStatus.EXPIRED, tu.utcnow(), retained
            await b.save()
        await cls._refund(b, refund, "No-show: kept 1 hour at base rate")
        await cls._after_release(b)
        driver, lot = await UserRepository.get(b.driver_id), await LotRepository.get(b.lot_id)
        if driver:
            await NotificationService.notify(
                driver, NotificationType.BOOKING_EXPIRED, "Booking expired (no-show)",
                f"You did not arrive at {lot.name} within 15 minutes. Rs {retained:,.0f} was kept; Rs {refund:,.0f} refunded.",
                {"booking_id": str(b.id)},
                EmailPayload("booking_cancelled", "Booking expired - no-show",
                             {"lot_name": lot.name, "refund": f"{refund:,.0f}", "percent": "-", "start": tu.fmt_local(b.start_time), "no_show": True}))
        return True

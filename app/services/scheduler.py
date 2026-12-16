"""APScheduler jobs. Every job is idempotent and exposes a ``run_once`` coroutine for tests."""
import logging
from datetime import timedelta

from apscheduler.schedulers.asyncio import AsyncIOScheduler

from app.config import settings
from app.core import timeutil as tu
from app.models.enums import NotificationType
from app.notifications.channels import EmailPayload
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, SlotRepository
from app.repositories.user_repo import UserRepository
from app.services.booking_service import NO_SHOW_AFTER, BookingService
from app.services.lot_service import LotService
from app.services.notification_service import NotificationService
from app.services.pricing_service import PricingService

log = logging.getLogger("smartpak.scheduler")


class Scheduler:
    _sched: AsyncIOScheduler | None = None

    # ------------------------------------------------------------------ jobs
    @staticmethod
    async def expiry_reminders() -> int:
        now, n = tu.utcnow(), 0
        rows = await BookingRepository.find({"status": "CHECKED_IN", "reminder_sent": False, "end_time": {"$lte": now + timedelta(minutes=15), "$gt": now}})
        for b in rows:
            b.reminder_sent = True
            await b.save()
            user, lot = await UserRepository.get(b.driver_id), await LotRepository.get(b.lot_id)
            if user:
                mins = max(1, int((b.end_time - now).total_seconds() // 60))
                await NotificationService.notify(
                    user, NotificationType.EXPIRY_REMINDER, "Your parking time ends soon", f"Your booking at {lot.name} ends in about {mins} min. Extend now to avoid penalties.",
                    {"booking_id": str(b.id), "link": "/app/bookings"},
                    EmailPayload("expiry_reminder", "Parking time ending soon", {"lot_name": lot.name, "minutes": mins, "end": tu.fmt_local(b.end_time), "plate": b.plate_number,
                                                                                "link": f"{settings.FRONTEND_URL}/app/bookings"}))
            n += 1
        return n

    @staticmethod
    async def overstay_alerts() -> int:
        now, n = tu.utcnow(), 0
        rows = await BookingRepository.find({"status": "CHECKED_IN", "overstay_alert_sent": False, "end_time": {"$lt": now}})
        for b in rows:
            rule = await PricingService.get_rule(b.lot_id)
            if now < b.end_time + timedelta(minutes=rule.grace_minutes):
                continue
            b.overstay_alert_sent = True
            await b.save()
            lot = await LotRepository.get(b.lot_id)
            user = await UserRepository.get(b.driver_id) if b.driver_id else None
            msg = f"{b.plate_number} has overstayed at {lot.name}. A penalty of Rs {rule.overstay_penalty_per_hour:.0f}/hour now applies."
            if user:
                await NotificationService.notify(
                    user, NotificationType.OVERSTAY_ALERT, "Overstay penalty is running", msg, {"booking_id": str(b.id), "link": "/app/bookings"},
                    EmailPayload("overstay_alert", "Overstay alert - penalty accruing", {"lot_name": lot.name, "plate": b.plate_number, "penalty": f"{rule.overstay_penalty_per_hour:.0f}",
                                                                                         "end": tu.fmt_local(b.end_time), "link": f"{settings.FRONTEND_URL}/app/bookings"}))
            await NotificationService.notify_lot_staff(b.lot_id, NotificationType.OVERSTAY_ALERT, "Vehicle overstaying", msg, {"booking_id": str(b.id)})
            n += 1
        return n

    @staticmethod
    async def no_show_sweep() -> int:
        cutoff = tu.utcnow() - NO_SHOW_AFTER
        rows = await BookingRepository.find({"status": "CONFIRMED", "start_time": {"$lt": cutoff}})
        return sum([1 for b in rows if await BookingService.expire_no_show(b)])

    @staticmethod
    async def reserve_upcoming() -> int:
        now = tu.utcnow()
        rows = await BookingRepository.find({"status": "CONFIRMED", "start_time": {"$lte": now + timedelta(minutes=30)}, "end_time": {"$gt": now}})
        n = 0
        for b in rows:
            slot = await SlotRepository.get(b.slot_id)
            if slot and await LotService.refresh_slot(slot) == "RESERVED":
                n += 1
        # also release RESERVED slots whose window passed without a booking (self-healing)
        for s in await SlotRepository.all():
            if getattr(s.status, "value", s.status) in ("RESERVED",):
                await LotService.refresh_slot(s)
        return n

    @staticmethod
    async def keep_alive() -> None:
        if settings.APP_ENV != "production":
            return
        import httpx
        try:
            async with httpx.AsyncClient(timeout=10) as c:
                await c.get(f"{settings.PUBLIC_API_URL}/health")
        except Exception as exc:
            log.warning("keep-alive failed: %s", exc)

    @classmethod
    async def run_all_once(cls) -> dict:
        return {"reserve_upcoming": await cls.reserve_upcoming(), "no_show_sweep": await cls.no_show_sweep(),
                "expiry_reminders": await cls.expiry_reminders(), "overstay_alerts": await cls.overstay_alerts()}

    # ------------------------------------------------------------------ lifecycle
    @classmethod
    def start(cls) -> None:
        cls._sched = AsyncIOScheduler(timezone="UTC")
        for fn in (cls.reserve_upcoming, cls.no_show_sweep, cls.expiry_reminders, cls.overstay_alerts):
            cls._sched.add_job(cls._safe(fn), "interval", minutes=1, id=fn.__name__, max_instances=1, coalesce=True)
        cls._sched.add_job(cls._safe(cls.keep_alive), "interval", minutes=10, id="keep_alive")
        cls._sched.start()
        log.info("Scheduler started with %d jobs", len(cls._sched.get_jobs()))

    @staticmethod
    def _safe(fn):
        async def wrapper():
            try:
                await fn()
            except Exception as exc:
                log.exception("job %s failed: %s", fn.__name__, exc)
        return wrapper

    @classmethod
    def shutdown(cls) -> None:
        if cls._sched:
            cls._sched.shutdown(wait=False)
            cls._sched = None

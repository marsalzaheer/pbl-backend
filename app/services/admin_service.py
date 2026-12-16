"""Admin back-office: lots, slots, pricing rules, users, test e-mail."""
from beanie import PydanticObjectId

from app.core.errors import bad_request, conflict, not_found
from app.core.security import hash_password
from app.models.enums import BookingStatus, Role, SlotStatus
from app.models.parking_lot import ParkingLot
from app.models.parking_slot import ParkingSlot
from app.models.pricing_rule import PricingRule, default_windows
from app.models.user import User
from app.models.waitlist import WaitlistEntry
from app.repositories.booking_repo import BookingRepository
from app.repositories.lot_repo import LotRepository, PricingRuleRepository, SlotRepository
from app.repositories.misc_repo import NotificationRepository
from app.repositories.user_repo import UserRepository
from app.services.email_service import EmailService
from app.services.lot_service import LotService
from app.services.waitlist_service import WaitlistService


def _v(x):
    return getattr(x, "value", x)


class AdminService:
    # ------------------------------------------------------------------ lots
    @staticmethod
    async def list_lots() -> list[dict]:
        lots = await LotRepository.all(active_only=False)
        counts, types = await LotService.counts_by_lot()
        rules = {r.lot_id: r for r in await PricingRule.find({}).to_list()}
        return [LotService.card(l, counts.get(l.id, LotService.count_slots([])), types.get(l.id, []), rules.get(l.id)) for l in lots]

    @staticmethod
    async def create_lot(data) -> ParkingLot:
        lot = ParkingLot(**data.model_dump())
        lot.sync_location()
        await lot.insert()
        await PricingRule(lot_id=lot.id, base_rate_per_hour=100, peak_windows=default_windows()).insert()
        return lot

    @staticmethod
    async def update_lot(lot_id, data) -> ParkingLot:
        lot = await LotRepository.get(lot_id)
        if not lot:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        for k, v in data.model_dump().items():
            setattr(lot, k, v)
        lot.sync_location()
        await lot.save()
        return lot

    @staticmethod
    async def delete_lot(lot_id) -> None:
        lot = await LotRepository.get(lot_id)
        if not lot:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        if await BookingRepository.count({"lot_id": lot.id, "status": {"$in": ["CONFIRMED", "CHECKED_IN"]}}):
            raise conflict("LOT_HAS_ACTIVE_BOOKINGS", "This lot has active or upcoming bookings. Deactivate it instead of deleting.")
        await ParkingSlot.find({"lot_id": lot.id}).delete()
        await PricingRule.find({"lot_id": lot.id}).delete()
        await WaitlistEntry.find({"lot_id": lot.id}).delete()
        await lot.delete()

    @staticmethod
    async def generate_slots(lot_id, count: int, slot_type, prefix: str) -> list[ParkingSlot]:
        lot = await LotRepository.get(lot_id)
        if not lot:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        existing = {s.slot_number for s in await SlotRepository.by_lot(lot.id)}
        created, n = [], 1
        while len(created) < count:
            num = f"{prefix}{n:02d}"
            n += 1
            if num in existing:
                continue
            created.append(ParkingSlot(lot_id=lot.id, slot_number=num, slot_type=slot_type))
        await ParkingSlot.insert_many(created)
        if _v(slot_type) == "EV_CHARGING" and not lot.has_ev:
            lot.has_ev = True
        if _v(slot_type) == "COVERED" and not lot.has_cover:
            lot.has_cover = True
        await lot.save()
        from app.services.realtime import RealtimeService
        await RealtimeService.lot_update(lot.id)
        return await SlotRepository.by_lot(lot.id)

    @staticmethod
    async def update_slot(slot_id, status=None, slot_type=None) -> ParkingSlot:
        slot = await SlotRepository.get(slot_id)
        if not slot:
            raise not_found("Slot not found", "SLOT_NOT_FOUND")
        if slot_type:
            slot.slot_type = slot_type
        if status:
            st = _v(status)
            if st == SlotStatus.MAINTENANCE.value:
                if await BookingRepository.count({"slot_id": slot.id, "status": {"$in": ["CONFIRMED", "CHECKED_IN"]}}):
                    raise conflict("SLOT_HAS_BOOKINGS", "This slot has active or upcoming bookings and cannot be set to maintenance")
                slot.status = SlotStatus.MAINTENANCE
            else:
                was_maintenance = _v(slot.status) == SlotStatus.MAINTENANCE.value
                slot.status = SlotStatus.FREE
                await slot.save()
                await LotService.refresh_slot(slot, emit=False)
                slot = await SlotRepository.get(slot.id)
                if was_maintenance:
                    await WaitlistService.process(slot.lot_id, slot.slot_type)
        await slot.save()
        from app.services.realtime import RealtimeService
        await RealtimeService.slot_update(slot.lot_id, slot.id, _v(slot.status))
        await RealtimeService.lot_update(slot.lot_id)
        return slot

    # ------------------------------------------------------------------ pricing
    @staticmethod
    async def get_pricing(lot_id) -> PricingRule:
        if not await LotRepository.get(lot_id):
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        rule = await PricingRuleRepository.by_lot(PydanticObjectId(str(lot_id)))
        if not rule:
            rule = PricingRule(lot_id=PydanticObjectId(str(lot_id)), base_rate_per_hour=100, peak_windows=default_windows())
            await rule.insert()
        return rule

    @classmethod
    async def put_pricing(cls, lot_id, data) -> PricingRule:
        rule = await cls.get_pricing(lot_id)
        for k, v in data.model_dump().items():
            setattr(rule, k, v)
        rule.peak_windows = list(data.peak_windows)
        await rule.save()
        return rule

    # ------------------------------------------------------------------ users
    @staticmethod
    async def create_user(data) -> User:
        email = data.email.lower().strip()
        if await UserRepository.by_email(email):
            raise conflict("EMAIL_TAKEN", "An account with this e-mail already exists")
        lot_id = None
        if data.assigned_lot_id:
            lot = await LotRepository.get(data.assigned_lot_id)
            if not lot:
                raise not_found("Parking lot not found", "LOT_NOT_FOUND")
            lot_id = lot.id
        if data.role == Role.attendant and not lot_id:
            raise bad_request("LOT_REQUIRED", "Attendants must be assigned to a parking lot")
        u = User(name=data.name.strip(), email=email, phone=data.phone, password_hash=hash_password(data.password), role=data.role,
                 assigned_lot_id=lot_id)
        await u.insert()
        return u

    @staticmethod
    async def update_user(admin, user_id, data) -> User:
        u = await UserRepository.get(user_id)
        if not u:
            raise not_found("User not found", "USER_NOT_FOUND")
        changes = {}
        if data.role is not None:
            if u.id == admin.id and data.role != Role.admin:
                raise bad_request("SELF_DEMOTION", "You cannot remove your own admin role")
            changes["role"] = data.role.value
        if data.is_active is not None:
            if u.id == admin.id and not data.is_active:
                raise bad_request("SELF_DEACTIVATION", "You cannot deactivate your own account")
            changes["is_active"] = data.is_active
        if data.name:
            changes["name"] = data.name.strip()
        if data.assigned_lot_id is not None:
            if data.assigned_lot_id == "":
                changes["assigned_lot_id"] = None
            else:
                lot = await LotRepository.get(data.assigned_lot_id)
                if not lot:
                    raise not_found("Parking lot not found", "LOT_NOT_FOUND")
                changes["assigned_lot_id"] = lot.id
        if changes:
            await u.set(changes)
        return await UserRepository.get(user_id)

    # ------------------------------------------------------------------ e-mail
    @staticmethod
    async def test_email(admin) -> dict:
        rec = await EmailService.send(admin.email, "SmartPak test e-mail", "welcome",
                                      {"user_name": admin.name, "link": "http://localhost:5173/admin"})
        # Log it like any other e-mail so it shows in the admin E-mail table, not only in the counter.
        from app.models.enums import Channel, NotificationType
        from app.models.notification import Notification
        await Notification(user_id=admin.id, type=NotificationType.WELCOME, title="SmartPak test e-mail",
                           message=f"E-mail to {admin.email} ({rec['status']})", channel=Channel.EMAIL, is_read=True,
                           meta={"status": rec["status"], "test": True}).insert()
        return {"mode": EmailService.mode(), "status": rec["status"], "to": admin.email, "error": rec.get("error")}

    @staticmethod
    async def email_overview() -> dict:
        log = await NotificationRepository.email_log(60)
        return {"mode": EmailService.mode(), "sent_count": len(EmailService.sent), "log": log}

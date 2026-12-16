"""Smart waitlist (E4): notify the oldest waiting driver the moment a slot of their type frees up."""
from app.core.errors import conflict, not_found
from app.models.enums import NotificationType, SlotStatus
from app.models.waitlist import WaitlistEntry
from app.notifications.channels import EmailPayload
from app.repositories.lot_repo import LotRepository, SlotRepository
from app.repositories.misc_repo import WaitlistRepository
from app.repositories.user_repo import UserRepository
from app.config import settings


class WaitlistService:
    @staticmethod
    async def join(user, lot_id, slot_type: str) -> WaitlistEntry:
        lot = await LotRepository.get(lot_id)
        if not lot:
            raise not_found("Parking lot not found", "LOT_NOT_FOUND")
        if await WaitlistRepository.get(lot.id, user.id):
            raise conflict("ALREADY_ON_WAITLIST", "You are already on the waitlist for this lot")
        entry = WaitlistEntry(lot_id=lot.id, driver_id=user.id, slot_type=slot_type)
        await entry.insert()
        return entry

    @staticmethod
    async def leave(user, lot_id) -> None:
        lot = await LotRepository.get(lot_id)
        entry = await WaitlistRepository.get(lot.id, user.id) if lot else None
        if not entry:
            raise not_found("You are not on the waitlist for this lot")
        await entry.delete()

    @staticmethod
    async def mine(user) -> list[dict]:
        rows = []
        for e in await WaitlistRepository.for_driver(user.id):
            lot = await LotRepository.get(e.lot_id)
            rows.append({"id": str(e.id), "lot_id": str(e.lot_id), "lot_name": lot.name if lot else "?", "slot_type": getattr(e.slot_type, "value", e.slot_type),
                         "notified": e.notified, "created_at": e.created_at})
        return rows

    @staticmethod
    async def process(lot_id, slot_type) -> bool:
        """Called after a slot may have become available. Notifies the oldest un-notified entry."""
        from app.services.notification_service import NotificationService
        st = getattr(slot_type, "value", slot_type)
        free = [s for s in await SlotRepository.by_lot(lot_id, st) if getattr(s.status, "value", s.status) == SlotStatus.FREE.value]
        if not free:
            return False
        entry = await WaitlistRepository.oldest_pending(lot_id, st)
        if not entry:
            return False
        user, lot = await UserRepository.get(entry.driver_id), await LotRepository.get(lot_id)
        entry.notified = True
        await entry.save()
        if user and lot:
            link = f"{settings.FRONTEND_URL}/app/lots/{lot.id}"
            await NotificationService.notify(
                user, NotificationType.WAITLIST_AVAILABLE, "A slot just opened up!", f"A {st.replace('_', ' ').title()} slot is now available at {lot.name}. Book it before someone else does.",
                {"lot_id": str(lot.id), "link": f"/app/lots/{lot.id}"},
                EmailPayload("waitlist_available", f"A slot is available at {lot.name}", {"lot_name": lot.name, "slot_type": st.replace("_", " ").title(), "link": link}))
        return True

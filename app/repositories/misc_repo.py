from beanie import PydanticObjectId

from app.models.favorite import Favorite
from app.models.notification import Notification
from app.models.review import Review
from app.models.waitlist import WaitlistEntry


class NotificationRepository:
    @staticmethod
    async def list_for_user(user_id, unread: bool, page: int, size: int):
        q: dict = {"user_id": user_id, "channel": "IN_APP"}
        if unread:
            q["is_read"] = False
        cur = Notification.find(q)
        total = await cur.count()
        return await cur.sort("-created_at").skip((page - 1) * size).limit(size).to_list(), total

    @staticmethod
    async def unread_count(user_id) -> int:
        return await Notification.find({"user_id": user_id, "channel": "IN_APP", "is_read": False}).count()

    @staticmethod
    async def get(nid) -> Notification | None:
        try:
            return await Notification.get(PydanticObjectId(str(nid)))
        except Exception:
            return None

    @staticmethod
    async def mark_all_read(user_id) -> None:
        await Notification.find({"user_id": user_id, "is_read": False}).update({"$set": {"is_read": True}})

    @staticmethod
    async def email_log(limit: int = 50) -> list[Notification]:
        return await Notification.find({"channel": "EMAIL"}).sort("-created_at").limit(limit).to_list()


class ReviewRepository:
    @staticmethod
    async def for_lot(lot_id) -> list[Review]:
        return await Review.find({"lot_id": lot_id}).sort("-created_at").to_list()

    @staticmethod
    async def get(lot_id, driver_id) -> Review | None:
        return await Review.find_one({"lot_id": lot_id, "driver_id": driver_id})


class FavoriteRepository:
    @staticmethod
    async def get(driver_id, lot_id) -> Favorite | None:
        return await Favorite.find_one({"driver_id": driver_id, "lot_id": lot_id})

    @staticmethod
    async def for_driver(driver_id) -> list[Favorite]:
        return await Favorite.find({"driver_id": driver_id}).to_list()


class WaitlistRepository:
    @staticmethod
    async def get(lot_id, driver_id) -> WaitlistEntry | None:
        return await WaitlistEntry.find_one({"lot_id": lot_id, "driver_id": driver_id, "notified": False})

    @staticmethod
    async def for_driver(driver_id) -> list[WaitlistEntry]:
        return await WaitlistEntry.find({"driver_id": driver_id}).sort("-created_at").to_list()

    @staticmethod
    async def oldest_pending(lot_id, slot_type: str) -> WaitlistEntry | None:
        rows = await WaitlistEntry.find({"lot_id": lot_id, "slot_type": slot_type, "notified": False}).sort("created_at").limit(1).to_list()
        return rows[0] if rows else None

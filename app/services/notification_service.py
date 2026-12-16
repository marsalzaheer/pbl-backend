"""Fans a domain event out to every NotificationChannel (in-app + e-mail)."""
import logging

from app.models.user import User
from app.notifications.channels import EmailChannel, EmailPayload, InAppChannel, NotificationChannel
from app.repositories.misc_repo import NotificationRepository
from app.repositories.user_repo import UserRepository
from app.core.errors import forbidden, not_found

log = logging.getLogger("smartpak.notify")


class NotificationService:
    channels: list[NotificationChannel] = [InAppChannel(), EmailChannel()]

    @classmethod
    async def notify(cls, user: User, ntype, title: str, message: str, meta: dict | None = None,
                     email: EmailPayload | None = None) -> None:
        for ch in cls.channels:
            try:
                await ch.send(user, ntype, title, message, meta or {}, email)
            except Exception as exc:  # one failing channel must not block the others
                log.error("channel %s failed: %s", type(ch).__name__, exc)

    @classmethod
    async def notify_admins(cls, ntype, title, message, meta=None, email: EmailPayload | None = None) -> None:
        for admin in await UserRepository.admins():
            await cls.notify(admin, ntype, title, message, meta, email)

    @classmethod
    async def notify_lot_staff(cls, lot_id, ntype, title, message, meta=None) -> None:
        for att in await UserRepository.attendants_of_lot(lot_id):
            await cls.notify(att, ntype, title, message, meta)

    @staticmethod
    async def list(user: User, unread: bool, page: int, size: int):
        items, total = await NotificationRepository.list_for_user(user.id, unread, page, size)
        return items, total, await NotificationRepository.unread_count(user.id)

    @staticmethod
    async def mark_read(user: User, nid: str):
        n = await NotificationRepository.get(nid)
        if not n:
            raise not_found("Notification not found")
        if n.user_id != user.id:
            raise forbidden()
        n.is_read = True
        await n.save()
        return n

    @staticmethod
    async def mark_all_read(user: User) -> None:
        await NotificationRepository.mark_all_read(user.id)

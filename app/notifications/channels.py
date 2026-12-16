"""Observer-style notification channels. NotificationService fans every event out to all channels."""
import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field

from app.core.serialize import serialize
from app.models.enums import Channel
from app.models.notification import Notification
from app.models.user import User

log = logging.getLogger("smartpak.notify")


@dataclass
class EmailPayload:
    template: str
    subject: str
    ctx: dict = field(default_factory=dict)
    attachments: list = field(default_factory=list)
    qr_png: bytes | None = None


class NotificationChannel(ABC):
    @abstractmethod
    async def send(self, user: User, ntype, title: str, message: str, meta: dict, email: EmailPayload | None) -> Notification | None: ...


class InAppChannel(NotificationChannel):
    async def send(self, user, ntype, title, message, meta, email):
        from app.services.realtime import RealtimeService
        n = Notification(user_id=user.id, type=ntype, title=title, message=message, channel=Channel.IN_APP, meta=meta)
        await n.insert()
        await RealtimeService.notification(str(user.id), serialize(n))
        return n


class EmailChannel(NotificationChannel):
    async def send(self, user, ntype, title, message, meta, email):
        if email is None or not user.email:
            return None
        from app.services.email_service import EmailService
        ctx = {"user_name": user.name, **email.ctx}
        result = await EmailService.send(user.email, email.subject, email.template, ctx, email.attachments, email.qr_png)
        n = Notification(user_id=user.id, type=ntype, title=email.subject, message=f"E-mail to {user.email} ({result['status']})",
                         channel=Channel.EMAIL, is_read=True, meta={**meta, "status": result["status"]})
        await n.insert()
        return n

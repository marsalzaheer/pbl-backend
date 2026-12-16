from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc
from app.models.enums import Channel, NotificationType


class Notification(BaseDoc):
    user_id: PydanticObjectId
    type: NotificationType
    title: str
    message: str
    channel: Channel = Channel.IN_APP
    is_read: bool = False
    meta: dict = {}

    class Settings:
        name = "notifications"
        indexes = [IndexModel([("user_id", 1), ("is_read", 1)])]

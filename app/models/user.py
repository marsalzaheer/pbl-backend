from datetime import datetime
from typing import Optional

from beanie import PydanticObjectId
from pymongo import IndexModel

from app.models.base import BaseDoc
from app.models.enums import Role


class User(BaseDoc):
    name: str
    email: str
    phone: str = ""
    password_hash: str
    role: Role = Role.driver
    wallet_balance: float = 0.0
    assigned_lot_id: Optional[PydanticObjectId] = None
    is_active: bool = True
    reset_token: Optional[str] = None
    reset_expiry: Optional[datetime] = None

    class Settings:
        name = "users"
        indexes = [IndexModel([("email", 1)], unique=True)]

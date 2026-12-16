import re

from beanie import PydanticObjectId

from app.models.enums import Role
from app.models.user import User


class UserRepository:
    @staticmethod
    async def get(user_id) -> User | None:
        try:
            return await User.get(PydanticObjectId(str(user_id)))
        except Exception:
            return None

    @staticmethod
    async def by_email(email: str) -> User | None:
        return await User.find_one({"email": email.lower().strip()})

    @staticmethod
    async def by_reset_token(token: str) -> User | None:
        return await User.find_one({"reset_token": token})

    @staticmethod
    async def admins() -> list[User]:
        return await User.find({"role": Role.admin.value, "is_active": True}).to_list()

    @staticmethod
    async def attendants_of_lot(lot_id) -> list[User]:
        return await User.find({"role": Role.attendant.value, "assigned_lot_id": lot_id}).to_list()

    @staticmethod
    async def search(q: str | None, role: str | None, page: int, size: int):
        query: dict = {}
        if role:
            query["role"] = role
        if q:
            rx = {"$regex": re.escape(q), "$options": "i"}
            query["$or"] = [{"name": rx}, {"email": rx}, {"phone": rx}]
        cur = User.find(query)
        total = await cur.count()
        items = await cur.sort("-created_at").skip((page - 1) * size).limit(size).to_list()
        return items, total

    @staticmethod
    async def count(query: dict | None = None) -> int:
        return await User.find(query or {}).count()

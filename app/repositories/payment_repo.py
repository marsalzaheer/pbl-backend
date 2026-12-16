from beanie import PydanticObjectId

from app.models.payment import Payment
from app.models.receipt import Receipt


class PaymentRepository:
    @staticmethod
    async def get(pid) -> Payment | None:
        try:
            return await Payment.get(PydanticObjectId(str(pid)))
        except Exception:
            return None

    @staticmethod
    async def for_user(user_id, ptype: str | None, page: int, size: int):
        q: dict = {"user_id": user_id}
        if ptype:
            q["type"] = ptype
        cur = Payment.find(q)
        total = await cur.count()
        return await cur.sort("-created_at").skip((page - 1) * size).limit(size).to_list(), total

    @staticmethod
    async def paginate(query: dict, page: int, size: int):
        cur = Payment.find(query)
        total = await cur.count()
        return await cur.sort("-created_at").skip((page - 1) * size).limit(size).to_list(), total

    @staticmethod
    async def for_booking(booking_id) -> list[Payment]:
        return await Payment.find({"booking_id": booking_id}).sort("created_at").to_list()

    @staticmethod
    async def pending_for_booking(booking_id) -> Payment | None:
        return await Payment.find_one({"booking_id": booking_id, "status": "PENDING"})


class ReceiptRepository:
    @staticmethod
    async def for_booking(booking_id) -> Receipt | None:
        return await Receipt.find_one({"booking_id": booking_id})

    @staticmethod
    async def next_number(year: int) -> str:
        col = Receipt.get_motor_collection().database["counters"]
        doc = await col.find_one_and_update({"_id": f"receipt-{year}"}, {"$inc": {"seq": 1}}, upsert=True, return_document=True)
        return f"SP-{year}-{int(doc['seq']):06d}"

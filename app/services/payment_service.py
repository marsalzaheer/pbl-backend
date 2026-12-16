"""Wallet (atomic) + payments. All card processing goes through the PaymentGateway adapter."""
from beanie import PydanticObjectId
from pymongo import ReturnDocument

from app.core.errors import AppError, bad_request, not_found, payment_required
from app.models.enums import PaymentStatus, PaymentType
from app.models.payment import Payment
from app.models.user import User
from app.payments.gateway import PaymentGateway, SimulatedGateway
from app.repositories.payment_repo import PaymentRepository
from app.repositories.user_repo import UserRepository

TOPUP_MIN, TOPUP_MAX = 100, 50000


class PaymentService:
    gateway: PaymentGateway = SimulatedGateway()

    @staticmethod
    async def balance(user_id) -> float:
        u = await UserRepository.get(user_id)
        return round(u.wallet_balance, 2) if u else 0.0

    @staticmethod
    async def debit_wallet(user_id, amount: float) -> float:
        """Atomically subtract ``amount``; raises 402 INSUFFICIENT_FUNDS if the balance is too low."""
        amount = round(amount, 2)
        if amount <= 0:
            return await PaymentService.balance(user_id)
        col = User.get_motor_collection()
        doc = await col.find_one_and_update(
            {"_id": PydanticObjectId(str(user_id)), "wallet_balance": {"$gte": amount}},
            {"$inc": {"wallet_balance": -amount}}, return_document=ReturnDocument.AFTER)
        if doc is None:
            bal = await PaymentService.balance(user_id)
            raise payment_required("INSUFFICIENT_FUNDS", f"Insufficient wallet balance. Required Rs {amount:.0f}, available Rs {bal:.0f}",
                                   required=amount, balance=bal)
        return round(doc["wallet_balance"], 2)

    @staticmethod
    async def credit_wallet(user_id, amount: float) -> float:
        col = User.get_motor_collection()
        doc = await col.find_one_and_update({"_id": PydanticObjectId(str(user_id))}, {"$inc": {"wallet_balance": round(amount, 2)}},
                                            return_document=ReturnDocument.AFTER)
        if doc is None:
            raise not_found("User not found")
        return round(doc["wallet_balance"], 2)

    @staticmethod
    async def record(user_id, amount: float, ptype: PaymentType, direction: str, booking_id=None, method="wallet",
                     status: PaymentStatus = PaymentStatus.SUCCESS, reference: str = "", note: str = "") -> Payment:
        p = Payment(user_id=user_id, booking_id=booking_id, amount=round(amount, 2), type=ptype, direction=direction,
                    method=method, status=status, reference=reference, note=note)
        await p.insert()
        return p

    @classmethod
    async def topup(cls, user: User, amount: float, card_last4: str) -> dict:
        if not (TOPUP_MIN <= amount <= TOPUP_MAX):
            raise bad_request("INVALID_AMOUNT", f"Top-up must be between Rs {TOPUP_MIN} and Rs {TOPUP_MAX:,}")
        result = await cls.gateway.charge(amount, "simulated_card", card_last4)
        if not result.success:
            await cls.record(user.id, amount, PaymentType.TOPUP, "credit", method="simulated_card",
                             status=PaymentStatus.FAILED, reference=result.reference, note=result.message)
            raise AppError(402, "PAYMENT_DECLINED", result.message, {"reference": result.reference})
        balance = await cls.credit_wallet(user.id, amount)
        p = await cls.record(user.id, amount, PaymentType.TOPUP, "credit", method="simulated_card",
                             reference=result.reference, note=f"Card ending {card_last4}")
        return {"payment": p, "balance": balance}

    @staticmethod
    async def history(user: User, ptype: str | None, page: int, size: int):
        return await PaymentRepository.for_user(user.id, ptype, page, size)

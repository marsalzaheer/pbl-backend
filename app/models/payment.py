from typing import Optional

from beanie import PydanticObjectId

from app.models.base import BaseDoc
from app.models.enums import PaymentStatus, PaymentType


class Payment(BaseDoc):
    booking_id: Optional[PydanticObjectId] = None
    user_id: Optional[PydanticObjectId] = None
    amount: float
    direction: str = "debit"  # debit = money leaves the wallet, credit = money returns
    type: PaymentType
    method: str = "wallet"  # wallet | simulated_card | cash
    status: PaymentStatus = PaymentStatus.SUCCESS
    reference: str = ""
    note: str = ""

    class Settings:
        name = "payments"

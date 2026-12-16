"""Adapter pattern: the app talks to ``PaymentGateway``; ``SimulatedGateway`` is the demo implementation."""
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass


@dataclass
class GatewayResult:
    success: bool
    reference: str
    message: str = ""


class PaymentGateway(ABC):
    @abstractmethod
    async def charge(self, amount: float, method: str, card_last4: str | None = None) -> GatewayResult: ...


class SimulatedGateway(PaymentGateway):
    """Approves everything except cards ending in 0000 (demo of a declined payment)."""

    async def charge(self, amount: float, method: str, card_last4: str | None = None) -> GatewayResult:
        ref = "SIM-" + uuid.uuid4().hex[:12].upper()
        if card_last4 == "0000":
            return GatewayResult(False, ref, "Card declined by issuer (simulated)")
        return GatewayResult(True, ref, "Approved")

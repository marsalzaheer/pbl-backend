"""Signed QR tokens: '<booking_id>.<hmac_sha256[:16]>'."""
import hashlib
import hmac
import io

import qrcode

from app.config import settings
from app.core.errors import AppError


class QRService:
    @staticmethod
    def _sig(booking_id: str) -> str:
        return hmac.new(settings.JWT_SECRET.encode(), booking_id.encode(), hashlib.sha256).hexdigest()[:16]

    @classmethod
    def make_token(cls, booking_id) -> str:
        bid = str(booking_id)
        return f"{bid}.{cls._sig(bid)}"

    @classmethod
    def parse(cls, token: str) -> str:
        """Return the booking id if the signature is valid, else raise 422 INVALID_QR ("invalid ticket", Phase 3 TC-20)."""
        token = (token or "").strip()
        if "." not in token:
            raise AppError(422, "INVALID_QR", "Invalid ticket: this QR code is not a SmartPak ticket")
        bid, sig = token.rsplit(".", 1)
        if not hmac.compare_digest(sig, cls._sig(bid)):
            raise AppError(422, "INVALID_QR", "Invalid ticket: this QR code has been tampered with")
        return bid

    @staticmethod
    def png(data: str, box_size: int = 8) -> bytes:
        img = qrcode.make(data, box_size=box_size, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return buf.getvalue()

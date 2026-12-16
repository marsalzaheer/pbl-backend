from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.core.deps import driver_only
from app.core.errors import not_found
from app.core.serialize import serialize
from app.models.user import User
from app.repositories.payment_repo import PaymentRepository, ReceiptRepository
from app.schemas.booking import BookingIn, ExtendIn, TopupIn
from app.schemas.common import UTCDateTime
from app.services.booking_service import BookingService
from app.services.payment_service import PaymentService
from app.services.qr_service import QRService
from app.services.receipt_service import ReceiptService

router = APIRouter(tags=["Bookings, Wallet & Payments (F3, F4)"])


@router.post("/bookings", status_code=201)
async def create_booking(body: BookingIn, user: User = Depends(driver_only)):
    b = await BookingService.create(user, body.lot_id, body.vehicle_id, body.slot_type.value, body.start, body.end)
    return (await BookingService.view([b]))[0]


@router.get("/bookings")
async def list_bookings(bucket: str | None = Query(None, pattern="^(upcoming|active|history)$"), status: str | None = None,
                        start_from: UTCDateTime | None = Query(None, alias="from"), start_to: UTCDateTime | None = Query(None, alias="to"),
                        page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), user: User = Depends(driver_only)):
    statuses = [s.strip().upper() for s in status.split(",")] if status else None
    items, total = await BookingService.list(user, bucket, statuses, start_from, start_to, page, page_size)
    return {"items": items, "total": total, "page": page, "page_size": page_size}


@router.get("/bookings/{booking_id}")
async def get_booking(booking_id: str, user: User = Depends(driver_only)):
    return (await BookingService.view([await BookingService.get_owned(user, booking_id)]))[0]


@router.get("/bookings/{booking_id}/cancel-preview")
async def cancel_preview(booking_id: str, user: User = Depends(driver_only)):
    return await BookingService.cancel_preview(user, booking_id)


@router.post("/bookings/{booking_id}/cancel")
async def cancel(booking_id: str, user: User = Depends(driver_only)):
    r = await BookingService.cancel(user, booking_id)
    return {"booking": (await BookingService.view([r["booking"]]))[0], "refund_amount": r["refund_amount"], "refund_percent": r["refund_percent"]}


@router.post("/bookings/{booking_id}/extend-preview")
async def extend_preview(booking_id: str, body: ExtendIn, user: User = Depends(driver_only)):
    return serialize(await BookingService.extend_preview(user, booking_id, body.new_end))


@router.post("/bookings/{booking_id}/extend")
async def extend(booking_id: str, body: ExtendIn, user: User = Depends(driver_only)):
    return (await BookingService.view([await BookingService.extend(user, booking_id, body.new_end)]))[0]


@router.get("/bookings/{booking_id}/qr")
async def booking_qr(booking_id: str, user: User = Depends(driver_only)):
    b = await BookingService.get_owned(user, booking_id)
    return Response(QRService.png(b.qr_token), media_type="image/png", headers={"Cache-Control": "private, max-age=300"})


@router.post("/bookings/{booking_id}/resend-email")
async def resend_email(booking_id: str, user: User = Depends(driver_only)):
    await BookingService.resend_confirmation(user, booking_id)
    return {"message": "Confirmation e-mail sent"}


@router.get("/bookings/{booking_id}/receipt.pdf")
async def booking_receipt(booking_id: str, user: User = Depends(driver_only)):
    b = await BookingService.get_owned(user, booking_id)
    return await _receipt_response(user, b)


async def _receipt_response(user, booking):
    from app.repositories.lot_repo import LotRepository, SlotRepository
    r = await ReceiptRepository.for_booking(booking.id)
    if not r:
        raise not_found("No receipt is available for this booking yet", "RECEIPT_NOT_FOUND")
    lot, slot = await LotRepository.get(booking.lot_id), await SlotRepository.get(booking.slot_id)
    pdf = ReceiptService.pdf(r, booking, user.name, lot.name, slot.slot_number)
    return Response(pdf, media_type="application/pdf", headers={"Content-Disposition": f'inline; filename="{r.receipt_no}.pdf"'})


# ---------------------------------------------------------------- wallet & payments
@router.get("/wallet")
async def wallet(user: User = Depends(driver_only)):
    return {"balance": await PaymentService.balance(user.id), "currency": "PKR"}


@router.post("/wallet/topup", status_code=201)
async def topup(body: TopupIn, user: User = Depends(driver_only)):
    r = await PaymentService.topup(user, body.amount, body.card_last4)
    return {"balance": r["balance"], "payment": serialize(r["payment"])}


@router.get("/payments")
async def payments(type: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=100), user: User = Depends(driver_only)):
    items, total = await PaymentService.history(user, type, page, page_size)
    return {"items": serialize(items), "total": total, "page": page, "page_size": page_size}


@router.get("/payments/{payment_id}/receipt.pdf")
async def payment_receipt(payment_id: str, user: User = Depends(driver_only)):
    p = await PaymentRepository.get(payment_id)
    if not p or p.user_id != user.id:
        raise not_found("Payment not found", "PAYMENT_NOT_FOUND")
    if not p.booking_id:
        raise not_found("Top-ups do not have a parking receipt", "RECEIPT_NOT_FOUND")
    b = await BookingService.get_owned(user, p.booking_id)
    return await _receipt_response(user, b)

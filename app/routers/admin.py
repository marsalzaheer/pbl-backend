import re

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.core.deps import admin_only
from app.core.serialize import serialize
from app.models.user import User
from app.repositories.booking_repo import BookingRepository
from app.repositories.user_repo import UserRepository
from app.schemas.admin import LotIn, PricingIn, SlotGenIn, SlotUpdateIn, UserCreateIn, UserUpdateIn
from app.services.admin_service import AdminService
from app.services.analytics_service import AnalyticsService
from app.services.booking_service import BookingService
from app.repositories.lot_repo import SlotRepository

router = APIRouter(prefix="/admin", tags=["Admin & Analytics (F5)"], dependencies=[Depends(admin_only)])


# ---- lots & slots
@router.get("/lots")
async def lots():
    return await AdminService.list_lots()


@router.post("/lots", status_code=201)
async def create_lot(body: LotIn):
    return serialize(await AdminService.create_lot(body))


@router.put("/lots/{lot_id}")
async def update_lot(lot_id: str, body: LotIn):
    return serialize(await AdminService.update_lot(lot_id, body))


@router.delete("/lots/{lot_id}", status_code=204)
async def delete_lot(lot_id: str):
    await AdminService.delete_lot(lot_id)


@router.get("/lots/{lot_id}/slots")
async def lot_slots(lot_id: str):
    from beanie import PydanticObjectId
    return serialize(await SlotRepository.by_lot(PydanticObjectId(lot_id)))


@router.post("/lots/{lot_id}/slots/generate", status_code=201)
async def generate_slots(lot_id: str, body: SlotGenIn):
    return serialize(await AdminService.generate_slots(lot_id, body.count, body.slot_type, body.prefix))


@router.put("/slots/{slot_id}")
async def update_slot(slot_id: str, body: SlotUpdateIn):
    return serialize(await AdminService.update_slot(slot_id, body.status, body.slot_type))


# ---- pricing
@router.get("/pricing-rules/{lot_id}")
async def get_pricing(lot_id: str):
    return serialize(await AdminService.get_pricing(lot_id))


@router.put("/pricing-rules/{lot_id}")
async def put_pricing(lot_id: str, body: PricingIn):
    return serialize(await AdminService.put_pricing(lot_id, body))


# ---- users
@router.get("/users")
async def users(q: str | None = None, role: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    items, total = await UserRepository.search(q, role, page, page_size)
    return {"items": serialize(items), "total": total, "page": page, "page_size": page_size}


@router.post("/users", status_code=201)
async def create_user(body: UserCreateIn):
    return serialize(await AdminService.create_user(body))


@router.put("/users/{user_id}")
async def update_user(user_id: str, body: UserUpdateIn, admin: User = Depends(admin_only)):
    return serialize(await AdminService.update_user(admin, user_id, body))


# ---- bookings & payments tables
@router.get("/bookings")
async def all_bookings(status: str | None = None, q: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    query: dict = {}
    if status:
        query["status"] = status.upper()
    if q:
        query["plate_number"] = {"$regex": re.escape(q.upper()), "$options": "i"}
    items, total = await BookingRepository.paginate(query, page, page_size)
    return {"items": await BookingService.view(items), "total": total, "page": page, "page_size": page_size}


@router.get("/payments")
async def all_payments(type: str | None = None, status: str | None = None, page: int = Query(1, ge=1), page_size: int = Query(20, ge=1, le=100)):
    items, total = await AnalyticsService.payments_page(page, page_size, type, status)
    return {"items": serialize(items), "total": total, "page": page, "page_size": page_size}


# ---- analytics
@router.get("/analytics/overview")
async def overview(date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to")):
    return await AnalyticsService.overview(date_from, date_to)


@router.get("/analytics/occupancy")
async def occupancy(date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to")):
    return await AnalyticsService.occupancy(date_from, date_to)


@router.get("/analytics/revenue")
async def revenue(date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to")):
    return await AnalyticsService.revenue(date_from, date_to)


@router.get("/analytics/peak-hours")
async def peak_hours(date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to")):
    return await AnalyticsService.peak_hours(date_from, date_to)


@router.get("/analytics/top-lots")
async def top_lots(date_from: str | None = Query(None, alias="from"), date_to: str | None = Query(None, alias="to")):
    return await AnalyticsService.top_lots(date_from, date_to)


@router.get("/reports/export")
async def export(type: str = Query(..., pattern="^(revenue|occupancy|bookings)$"), date_from: str | None = Query(None, alias="from"),
                 date_to: str | None = Query(None, alias="to")):
    csv_text = await AnalyticsService.export_csv(type, date_from, date_to)
    return Response(csv_text, media_type="text/csv", headers={"Content-Disposition": f'attachment; filename="smartpak_{type}.csv"'})


# ---- e-mail
@router.post("/test-email")
async def test_email(admin: User = Depends(admin_only)):
    return await AdminService.test_email(admin)


@router.get("/email")
async def email_overview():
    return serialize(await AdminService.email_overview())

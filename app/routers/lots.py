from datetime import datetime

from fastapi import APIRouter, Depends, Query

from app.core.deps import driver_only, get_current_user
from app.core.serialize import page, serialize
from app.models.user import User
from app.schemas.booking import EstimateIn, ReviewIn, WaitlistIn
from app.schemas.common import UTCDateTime
from app.services.lot_service import LotService
from app.services.pricing_service import PricingService
from app.services.waitlist_service import WaitlistService
from app.core import timeutil as tu

router = APIRouter(tags=["Lots, Search & Availability (F2)"])


@router.get("/public/stats")
async def public_stats():
    """Landing-page statistics (no authentication required)."""
    return await LotService.public_stats()


@router.get("/lots")
async def search_lots(q: str | None = None, area: str | None = None, min_price: float | None = None, max_price: float | None = None,
                      covered: bool | None = None, ev: bool | None = None, slot_type: str | None = None, lat: float | None = None,
                      lng: float | None = None, radius_km: float | None = None,
                      sort: str = Query("distance", pattern="^(distance|price|rating|availability)$"), only_available: bool = False,
                      page_no: int = Query(1, ge=1, alias="page"), page_size: int = Query(50, ge=1, le=100),
                      user: User = Depends(get_current_user)):
    items, total = await LotService.search(user, q, area, min_price, max_price, covered, ev, slot_type, lat, lng, radius_km, sort,
                                           only_available, False, page_no, page_size)
    return {"items": items, "total": total, "page": page_no, "page_size": page_size}


@router.get("/lots/favorites")
async def my_favorites(user: User = Depends(driver_only)):
    return await LotService.favorites(user)


@router.get("/lots/{lot_id}")
async def lot_detail(lot_id: str, user: User = Depends(get_current_user)):
    return await LotService.detail(user, lot_id)


@router.get("/lots/{lot_id}/slots")
async def lot_slots(lot_id: str, user: User = Depends(get_current_user)):
    return await LotService.slots(lot_id)


@router.get("/lots/{lot_id}/availability")
async def lot_availability(lot_id: str, start: UTCDateTime, end: UTCDateTime, slot_type: str | None = None, user: User = Depends(get_current_user)):
    return serialize(await LotService.availability(lot_id, start, end, slot_type))


@router.post("/lots/{lot_id}/favorite")
async def toggle_favorite(lot_id: str, user: User = Depends(driver_only)):
    return await LotService.toggle_favorite(user, lot_id)


@router.get("/lots/{lot_id}/reviews")
async def get_reviews(lot_id: str, user: User = Depends(get_current_user)):
    return serialize(await LotService.reviews(lot_id))


@router.post("/lots/{lot_id}/reviews", status_code=201)
async def add_review(lot_id: str, body: ReviewIn, user: User = Depends(driver_only)):
    return serialize(await LotService.add_review(user, lot_id, body.rating, body.comment))


@router.post("/lots/{lot_id}/waitlist", status_code=201)
async def join_waitlist(lot_id: str, body: WaitlistIn, user: User = Depends(driver_only)):
    return serialize(await WaitlistService.join(user, lot_id, body.slot_type.value))


@router.delete("/lots/{lot_id}/waitlist", status_code=204)
async def leave_waitlist(lot_id: str, user: User = Depends(driver_only)):
    await WaitlistService.leave(user, lot_id)


@router.get("/waitlist")
async def my_waitlist(user: User = Depends(driver_only)):
    return serialize(await WaitlistService.mine(user))


@router.post("/pricing/estimate")
async def estimate(body: EstimateIn, user: User = Depends(get_current_user)):
    return await PricingService.estimate(body.lot_id, body.slot_type.value, body.start, body.end)

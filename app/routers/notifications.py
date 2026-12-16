from fastapi import APIRouter, Depends, Query

from app.core.deps import get_current_user
from app.core.serialize import serialize
from app.models.user import User
from app.services.notification_service import NotificationService

router = APIRouter(prefix="/notifications", tags=["Notifications (F5)"])


@router.get("")
async def list_notifications(unread: bool = False, page: int = Query(1, ge=1), page_size: int = Query(30, ge=1, le=100),
                             user: User = Depends(get_current_user)):
    items, total, unread_count = await NotificationService.list(user, unread, page, page_size)
    return {"items": serialize(items), "total": total, "unread_count": unread_count, "page": page, "page_size": page_size}


@router.post("/read-all")
async def read_all(user: User = Depends(get_current_user)):
    await NotificationService.mark_all_read(user)
    return {"message": "All notifications marked as read"}


@router.post("/{notification_id}/read")
async def read_one(notification_id: str, user: User = Depends(get_current_user)):
    return serialize(await NotificationService.mark_read(user, notification_id))

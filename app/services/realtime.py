"""RealtimeService is the ONLY emitter of Socket.IO events (rooms: user:{id}, lot:{id}, admins, lot_ops:{id})."""
import logging

import socketio

from app.config import settings
from app.core.errors import AppError
from app.core.security import decode_token

log = logging.getLogger("smartpak.realtime")

sio = socketio.AsyncServer(
    async_mode="asgi",
    cors_allowed_origins="*" if settings.APP_ENV != "production" else settings.cors_list,
)


class RealtimeService:
    capture: bool = False
    events: list[tuple[str, dict, str]] = []

    @classmethod
    async def emit(cls, event: str, data: dict, room: str) -> None:
        if cls.capture:
            cls.events.append((event, data, room))
        try:
            await sio.emit(event, data, room=room)
        except Exception as exc:  # realtime must never break a business flow
            log.warning("emit failed: %s", exc)

    @classmethod
    async def lot_update(cls, lot_id) -> None:
        from app.repositories.lot_repo import SlotRepository
        slots = await SlotRepository.by_lot(lot_id)
        counts = {"free": 0, "reserved": 0, "occupied": 0, "maintenance": 0}
        for s in slots:
            counts[str(getattr(s.status, "value", s.status)).lower()] += 1
        data = {"lot_id": str(lot_id), "total": len(slots), **counts}
        await cls.emit("lot:update", data, f"lot:{lot_id}")
        await cls.emit("lot:update", data, "admins")
        await cls.emit("lot:update", data, f"lot_ops:{lot_id}")

    @classmethod
    async def slot_update(cls, lot_id, slot_id, status: str) -> None:
        data = {"lot_id": str(lot_id), "slot_id": str(slot_id), "status": status}
        await cls.emit("slot:update", data, f"lot:{lot_id}")
        await cls.emit("slot:update", data, f"lot_ops:{lot_id}")

    @classmethod
    async def booking_update(cls, user_id, booking_id, status: str, lot_id=None) -> None:
        data = {"booking_id": str(booking_id), "status": status}
        if user_id:
            await cls.emit("booking:update", data, f"user:{user_id}")
        if lot_id:
            await cls.emit("booking:update", data, f"lot_ops:{lot_id}")

    @classmethod
    async def notification(cls, user_id: str, notification: dict) -> None:
        await cls.emit("notification:new", {"notification": notification}, f"user:{user_id}")


@sio.event
async def connect(sid, environ, auth=None):
    from app.repositories.user_repo import UserRepository
    token = (auth or {}).get("token") if isinstance(auth, dict) else None
    try:
        payload = decode_token(token or "", "access")
    except AppError:
        raise socketio.exceptions.ConnectionRefusedError("invalid token")
    user = await UserRepository.get(payload["sub"])
    if not user or not user.is_active:
        raise socketio.exceptions.ConnectionRefusedError("inactive user")
    await sio.enter_room(sid, f"user:{user.id}")
    role = getattr(user.role, "value", user.role)
    if role == "admin":
        await sio.enter_room(sid, "admins")
    if role == "attendant" and user.assigned_lot_id:
        await sio.enter_room(sid, f"lot_ops:{user.assigned_lot_id}")
    await sio.save_session(sid, {"user_id": str(user.id), "role": role})


@sio.event
async def subscribe_lot(sid, lot_ids):
    for lid in lot_ids or []:
        await sio.enter_room(sid, f"lot:{lid}")


@sio.event
async def unsubscribe_lot(sid, lot_ids):
    for lid in lot_ids or []:
        await sio.leave_room(sid, f"lot:{lid}")

from fastapi import APIRouter, Depends

from app.core.deps import gate_staff
from app.core.serialize import serialize
from app.models.user import User
from app.schemas.gate import GateActionIn, VerifyIn, WalkInIn
from app.services.gate_service import GateService

router = APIRouter(prefix="/gate", tags=["Gate Console (F3/F4)"])


@router.get("/lot-status")
async def lot_status(lot_id: str | None = None, user: User = Depends(gate_staff)):
    return await GateService.lot_status(user, lot_id)


@router.post("/verify")
async def verify(body: VerifyIn, user: User = Depends(gate_staff)):
    return serialize(await GateService.verify(user, body.qr_token, body.plate, body.lot_id))


@router.post("/check-in")
async def check_in(body: GateActionIn, user: User = Depends(gate_staff)):
    return serialize(await GateService.check_in(user, body.booking_id, body.qr_token, body.lot_id))


@router.post("/check-out")
async def check_out(body: GateActionIn, user: User = Depends(gate_staff)):
    return serialize(await GateService.check_out(user, body.booking_id, body.qr_token, body.plate, body.lot_id))


@router.post("/walk-in", status_code=201)
async def walk_in(body: WalkInIn, user: User = Depends(gate_staff)):
    return serialize(await GateService.walk_in(user, body.plate, body.type.value, body.slot_type.value, body.hours, body.lot_id))


@router.post("/{booking_id}/collect")
async def collect(booking_id: str, lot_id: str | None = None, user: User = Depends(gate_staff)):
    return serialize(await GateService.collect(user, booking_id, lot_id))

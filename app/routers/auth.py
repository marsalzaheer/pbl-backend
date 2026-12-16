from app.config import settings
from fastapi import APIRouter, Depends

from app.core.deps import driver_only, get_current_user
from app.core.rate_limit import rate_limit
from app.core.serialize import serialize
from app.models.user import User
from app.repositories.vehicle_repo import VehicleRepository
from app.schemas.auth import (ChangePasswordIn, ForgotIn, LoginIn, ProfileIn, RefreshIn, RegisterIn, ResetIn)
from app.schemas.vehicle import VehicleCreate, VehicleUpdate
from app.services.auth_service import AuthService

router = APIRouter(tags=["Auth & Vehicles (F1)"])


@router.post("/auth/register", status_code=201)
async def register(body: RegisterIn):
    user, tokens = await AuthService.register(body)
    return {**tokens, "user": serialize(user)}


@router.post("/auth/login", dependencies=[Depends(rate_limit(10, 60))])
async def login(body: LoginIn):
    user, tokens = await AuthService.login(body.email, body.password)
    return {**tokens, "user": serialize(user)}


@router.post("/auth/refresh")
async def refresh(body: RefreshIn):
    return await AuthService.refresh(body.refresh_token)


@router.get("/auth/me")
async def me(user: User = Depends(get_current_user)):
    return serialize(user)


@router.put("/auth/me")
async def update_me(body: ProfileIn, user: User = Depends(get_current_user)):
    return serialize(await AuthService.update_profile(user, body.name, body.phone))


@router.post("/auth/change-password")
async def change_password(body: ChangePasswordIn, user: User = Depends(get_current_user)):
    await AuthService.change_password(user, body.current_password, body.new_password)
    return {"message": "Password updated"}


@router.post("/auth/forgot-password", dependencies=[Depends(rate_limit(10, 60))])
async def forgot_password(body: ForgotIn):
    link = await AuthService.forgot_password(body.email)
    out = {"message": "If that e-mail is registered, a reset link has been sent."}
    if link and not settings.smtp_enabled and not settings.is_production:  # local demo only: in production this would allow account takeover
        out["dev_reset_link"] = link
    return out


@router.post("/auth/reset-password")
async def reset_password(body: ResetIn):
    await AuthService.reset_password(body.token, body.new_password)
    return {"message": "Password reset. You can now sign in."}


@router.get("/vehicles")
async def list_vehicles(user: User = Depends(driver_only)):
    return serialize(await VehicleRepository.by_owner(user.id))


@router.post("/vehicles", status_code=201)
async def add_vehicle(body: VehicleCreate, user: User = Depends(driver_only)):
    return serialize(await AuthService.add_vehicle(user, body.plate_number, body.type, body.make_model))


@router.put("/vehicles/{vehicle_id}")
async def update_vehicle(vehicle_id: str, body: VehicleUpdate, user: User = Depends(driver_only)):
    return serialize(await AuthService.update_vehicle(user, vehicle_id, body))


@router.delete("/vehicles/{vehicle_id}", status_code=204)
async def delete_vehicle(vehicle_id: str, user: User = Depends(driver_only)):
    await AuthService.delete_vehicle(user, vehicle_id)

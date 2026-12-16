"""Registration, login, tokens, profile, password reset and vehicles."""
import secrets
from datetime import timedelta

from pymongo.errors import DuplicateKeyError

from app.config import settings
from app.core import timeutil as tu
from app.core.errors import AppError, conflict, forbidden, not_found, unauthorized
from app.core.security import (create_access_token, create_refresh_token, decode_token, hash_password, verify_password)
from app.models.enums import NotificationType, Role
from app.models.user import User
from app.models.vehicle import Vehicle
from app.notifications.channels import EmailPayload
from app.repositories.booking_repo import BookingRepository
from app.repositories.user_repo import UserRepository
from app.repositories.vehicle_repo import VehicleRepository
from app.services.notification_service import NotificationService


def tokens_for(user: User) -> dict:
    return {"access_token": create_access_token(str(user.id)), "refresh_token": create_refresh_token(str(user.id)), "token_type": "bearer"}


class AuthService:
    @classmethod
    async def register(cls, data) -> tuple[User, dict]:
        email = data.email.lower().strip()
        if await UserRepository.by_email(email):
            raise conflict("EMAIL_TAKEN", "An account with this e-mail already exists")
        user = User(name=data.name.strip(), email=email, phone=data.phone, password_hash=hash_password(data.password), role=Role.driver)
        try:
            await user.insert()
        except DuplicateKeyError:
            raise conflict("EMAIL_TAKEN", "An account with this e-mail already exists")
        if data.vehicle:
            await cls.add_vehicle(user, data.vehicle.plate_number, data.vehicle.type, data.vehicle.make_model)
        await NotificationService.notify(
            user, NotificationType.WELCOME, "Welcome to SmartPak", "Your account is ready. Add a vehicle, top up your wallet and reserve your first slot.",
            {"link": "/app"}, EmailPayload("welcome", "Welcome to SmartPak", {"link": f"{settings.FRONTEND_URL}/app"}))
        return user, tokens_for(user)

    @classmethod
    async def login(cls, email: str, password: str) -> tuple[User, dict]:
        user = await UserRepository.by_email(email)
        if not user or not verify_password(password, user.password_hash):
            raise unauthorized("Invalid e-mail or password", "INVALID_CREDENTIALS")
        if not user.is_active:
            raise forbidden("This account has been deactivated", "ACCOUNT_DISABLED")
        return user, tokens_for(user)

    @classmethod
    async def refresh(cls, refresh_token: str) -> dict:
        payload = decode_token(refresh_token, "refresh")
        user = await UserRepository.get(payload["sub"])
        if not user or not user.is_active:
            raise unauthorized("Account not found or deactivated", "INVALID_TOKEN")
        return tokens_for(user)

    @staticmethod
    async def update_profile(user: User, name=None, phone=None) -> User:
        if name is not None:
            user.name = name.strip()
        if phone is not None:
            user.phone = phone
        await user.set({"name": user.name, "phone": user.phone})  # partial update: never overwrite wallet_balance
        return user

    @staticmethod
    async def change_password(user: User, current: str, new: str) -> None:
        if not verify_password(current, user.password_hash):
            raise AppError(400, "WRONG_PASSWORD", "Current password is incorrect")
        await user.set({"password_hash": hash_password(new)})

    @staticmethod
    async def forgot_password(email: str) -> str | None:
        """Always succeeds silently (no account enumeration)."""
        user = await UserRepository.by_email(email)
        if not user or not user.is_active:
            return None
        token = secrets.token_urlsafe(32)
        await user.set({"reset_token": token, "reset_expiry": tu.utcnow() + timedelta(hours=1)})
        link = f"{settings.FRONTEND_URL}/reset-password/{token}"
        await NotificationService.notify(user, NotificationType.PASSWORD_RESET, "Password reset requested", "A reset link was e-mailed to you (valid for 1 hour).",
                                         {}, EmailPayload("password_reset", "Reset your SmartPak password", {"link": link}))
        return link

    @staticmethod
    async def reset_password(token: str, new_password: str) -> None:
        user = await UserRepository.by_reset_token(token)
        if not user or not user.reset_expiry or user.reset_expiry < tu.utcnow():
            raise AppError(400, "INVALID_RESET_TOKEN", "This reset link is invalid or has expired")
        await user.set({"password_hash": hash_password(new_password), "reset_token": None, "reset_expiry": None})

    # ------------------------------------------------------------------ vehicles
    @staticmethod
    async def add_vehicle(user: User, plate: str, vtype, make_model: str = "") -> Vehicle:
        if await VehicleRepository.by_plate(plate):
            raise conflict("PLATE_TAKEN", f"Vehicle {plate} is already registered")
        v = Vehicle(owner_id=user.id, plate_number=plate, type=vtype, make_model=make_model)
        await v.insert()
        return v

    @staticmethod
    async def update_vehicle(user: User, vid: str, data) -> Vehicle:
        v = await VehicleRepository.get(vid)
        if not v or v.owner_id != user.id:
            raise not_found("Vehicle not found", "VEHICLE_NOT_FOUND")
        if data.plate_number and data.plate_number != v.plate_number:
            if await VehicleRepository.by_plate(data.plate_number):
                raise conflict("PLATE_TAKEN", f"Vehicle {data.plate_number} is already registered")
            v.plate_number = data.plate_number
        if data.type:
            v.type = data.type
        if data.make_model is not None:
            v.make_model = data.make_model
        await v.save()
        return v

    @staticmethod
    async def delete_vehicle(user: User, vid: str) -> None:
        v = await VehicleRepository.get(vid)
        if not v or v.owner_id != user.id:
            raise not_found("Vehicle not found", "VEHICLE_NOT_FOUND")
        if await BookingRepository.active_for_vehicle(v.id):
            raise conflict("VEHICLE_IN_USE", "This vehicle has an active booking and cannot be removed")
        await v.delete()

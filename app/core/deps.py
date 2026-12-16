"""FastAPI dependencies: current user + role guards."""
from beanie import PydanticObjectId
from fastapi import Depends
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.errors import forbidden, unauthorized
from app.core.security import decode_token
from app.models.enums import Role
from app.models.user import User

bearer = HTTPBearer(auto_error=False)


async def get_current_user(cred: HTTPAuthorizationCredentials | None = Depends(bearer)) -> User:
    if cred is None:
        raise unauthorized()
    payload = decode_token(cred.credentials, "access")
    try:
        user = await User.get(PydanticObjectId(payload["sub"]))
    except Exception:
        user = None
    if user is None or not user.is_active:
        raise unauthorized("Account not found or deactivated", "INVALID_TOKEN")
    return user


def require_roles(*roles: Role):
    allowed = {r.value for r in roles}

    async def checker(user: User = Depends(get_current_user)) -> User:
        if user.role not in allowed and getattr(user.role, "value", user.role) not in allowed:
            raise forbidden(f"This action requires role: {', '.join(sorted(allowed))}")
        return user

    return checker


driver_only = require_roles(Role.driver)
admin_only = require_roles(Role.admin)
gate_staff = require_roles(Role.attendant, Role.admin)

"""Password hashing (bcrypt) and JWT helpers (PyJWT)."""
from datetime import timedelta

import bcrypt
import jwt

from app.config import settings
from app.core import timeutil as tu
from app.core.errors import unauthorized

ALGO = "HS256"


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode()[:72], bcrypt.gensalt(rounds=10)).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode()[:72], hashed.encode())
    except ValueError:
        return False


def create_token(user_id: str, kind: str, expires: timedelta) -> str:
    now = tu.utcnow()
    payload = {"sub": user_id, "type": kind, "iat": now, "exp": now + expires}
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=ALGO)


def create_access_token(user_id: str) -> str:
    return create_token(user_id, "access", timedelta(minutes=settings.JWT_ACCESS_MINUTES))


def create_refresh_token(user_id: str) -> str:
    return create_token(user_id, "refresh", timedelta(days=settings.JWT_REFRESH_DAYS))


def decode_token(token: str, expected: str = "access") -> dict:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[ALGO])
    except jwt.ExpiredSignatureError:
        raise unauthorized("Token has expired", "TOKEN_EXPIRED")
    except jwt.PyJWTError:
        raise unauthorized("Invalid token", "INVALID_TOKEN")
    if payload.get("type") != expected:
        raise unauthorized("Wrong token type", "INVALID_TOKEN")
    return payload

from datetime import datetime, timedelta, timezone
from uuid import UUID

import jwt
from pwdlib import PasswordHash

from backend.app.core.config import get_settings


password_hash = PasswordHash.recommended()


def hash_password(password: str) -> str:
    return password_hash.hash(password)


def verify_password(
    plain_password: str,
    hashed_password: str,
) -> bool:
    try:
        return password_hash.verify(
            plain_password,
            hashed_password,
        )
    except Exception:
        return False


def create_access_token(user_id: UUID) -> tuple[str, int]:
    settings = get_settings()

    expires_in = settings.jwt_access_token_expire_minutes * 60

    now = datetime.now(timezone.utc)

    payload = {
        "sub": str(user_id),
        "iat": now,
        "exp": now + timedelta(seconds=expires_in),
        "type": "access",
    }

    token = jwt.encode(
        payload,
        settings.jwt_secret_key,
        algorithm="HS256",
    )

    return token, expires_in


def create_platform_access_token(admin_id: UUID) -> tuple[str, int]:
    settings = get_settings()
    expires_in = settings.jwt_access_token_expire_minutes * 60
    now = datetime.now(timezone.utc)
    token = jwt.encode(
        {
            "sub": str(admin_id),
            "iat": now,
            "exp": now + timedelta(seconds=expires_in),
            "type": "access",
            "scope": "platform_admin",
        },
        settings.jwt_secret_key,
        algorithm="HS256",
    )
    return token, expires_in


def decode_platform_access_token(token: str) -> UUID:
    settings = get_settings()
    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=["HS256"],
        options={"require": ["sub", "iat", "exp", "type", "scope"]},
    )
    if payload.get("type") != "access" or payload.get("scope") != "platform_admin":
        raise jwt.InvalidTokenError("Invalid platform administrator token")
    return UUID(payload["sub"])


def decode_access_token(token: str) -> UUID:
    settings = get_settings()

    payload = jwt.decode(
        token,
        settings.jwt_secret_key,
        algorithms=["HS256"],
        options={
            "require": ["sub", "iat", "exp", "type"],
        },
    )

    if payload.get("type") != "access":
        raise jwt.InvalidTokenError("Invalid token type")

    if "scope" in payload:
        raise jwt.InvalidTokenError("Platform credentials are not tenant credentials")

    return UUID(payload["sub"])

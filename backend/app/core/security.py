from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from uuid import uuid4

import bcrypt
import jwt

from app.core.config import Settings
from app.core.exceptions import AppError

JWT_ALGORITHM = "HS256"


def hash_password(plain_password: str) -> str:
    salt = bcrypt.gensalt(rounds=10)
    return bcrypt.hashpw(plain_password.encode("utf-8"), salt).decode("utf-8")


_WEAK_PASSWORDS = {
    "1234567890",
    "password",
    "password123",
    "admin123456",
    "qwertyuiop",
    "iloveyou",
}


def validate_password_strength(password: str, username: str = "") -> str:
    """Enforce strong password policy for user creation / password changes (with BCrypt 72-byte cap)."""
    pwd = password or ""
    if len(pwd) < 10 or len(pwd) > 72 or len(pwd.encode("utf-8")) > 72:
        raise AppError(400, 40001, "密码长度必须为 10~72 字节")
    if not any(ch.isalpha() for ch in pwd) or not any(ch.isdigit() for ch in pwd):
        raise AppError(400, 40001, "密码必须同时包含字母和数字")
    lower = pwd.lower()
    if lower in _WEAK_PASSWORDS or "password" in lower or "123456" in pwd:
        raise AppError(400, 40001, "密码包含常见弱口令组合，请更换更复杂的密码")
    if username and username.lower() in lower:
        raise AppError(400, 40001, "密码不能包含用户名")
    return pwd


def verify_password(plain_password: str, password_hash: str) -> bool:
    if not password_hash or not password_hash.startswith("$2"):
        return False
    try:
        return bcrypt.checkpw(plain_password.encode("utf-8"), password_hash.encode("utf-8"))
    except ValueError:
        return False


def create_token(
    *,
    user_id: int,
    username: str,
    is_super_admin: bool,
    token_version: int,
    token_type: str,
    settings: Settings,
) -> tuple[str, str, int]:
    now = datetime.now(timezone.utc)
    ttl = settings.JWT_ACCESS_TTL_SECONDS if token_type == "access" else settings.JWT_REFRESH_TTL_SECONDS
    jti = uuid4().hex
    payload: dict[str, Any] = {
        "sub": str(user_id),
        "uid": user_id,
        "username": username,
        "sa": bool(is_super_admin),
        "tv": token_version,
        "type": token_type,
        "jti": jti,
        "iat": int(now.timestamp()),
        "exp": int((now + timedelta(seconds=ttl)).timestamp()),
    }
    encoded = jwt.encode(payload, settings.JWT_SECRET, algorithm=JWT_ALGORITHM)
    return encoded, jti, ttl


def decode_token(token: str, settings: Settings, expected_type: str = "access") -> dict[str, Any]:
    try:
        payload = jwt.decode(token, settings.JWT_SECRET, algorithms=[JWT_ALGORITHM])
    except jwt.ExpiredSignatureError as exc:
        raise AppError(401, 40101, "登录凭证已过期，请重新登录或刷新令牌") from exc
    except jwt.InvalidTokenError as exc:
        raise AppError(401, 40101, "无效的登录凭证") from exc

    if payload.get("type") != expected_type:
        raise AppError(401, 40101, f"令牌类型不匹配，期望 {expected_type}")
    return payload

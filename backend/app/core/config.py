from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal
from urllib.parse import urlparse

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_FORBIDDEN_SECRET_PATTERNS = (
    "change_me",
    "replace_with",
    "dev-secret",
    "default",
    "secret123",
    "password",
    "123456",
    "labmanager",
    "admin123",
    "root123",
    "qwerty",
)

_BUILTIN_VENDOR_PUBKEY = Path(__file__).resolve().parent / "vendor_public.pem"


def _is_weak_secret(val: str) -> bool:
    lower = val.strip().lower()
    if not lower:
        return True
    return any(pat in lower for pat in _FORBIDDEN_SECRET_PATTERNS)


def _extract_url_password(url: str) -> str:
    # Handle passwords containing unescaped '#' (e.g. Str0ngDb#2026) in addition to standard RFC 3986 URLs
    if "://" in url:
        rest = url.split("://", 1)[1]
        authority = rest.split("/", 1)[0]
        if "@" in authority:
            userinfo = authority.rsplit("@", 1)[0]
            if ":" in userinfo:
                return userinfo.split(":", 1)[1]
    parsed = urlparse(url)
    return parsed.password or ""


class Settings(BaseSettings):
    """Fail-Fast application settings. Refuses to start with weak or missing secrets."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    APP_ENV: Literal["production", "development", "test"] = "production"
    APP_NAME: str = "LabManager V2.0"
    API_PREFIX: str = "/api/v1"

    # Required secrets (NO weak defaults)
    DATABASE_URL: str = Field(..., min_length=8)
    JWT_SECRET: str = Field(..., min_length=32)
    REDIS_URL: str = Field(default="redis://localhost:6379/0")

    # Token lifetimes (V2.0 §10.1: Access 30min = 1800s, Refresh 7d = 604800s)
    JWT_ACCESS_TTL_SECONDS: int = 1800
    JWT_REFRESH_TTL_SECONDS: int = 604800

    # Upload / OCR limits (20MB)
    MAX_UPLOAD_MB: int = 20

    # Business timezone for interpreting naive local datetime strings (e.g. Asia/Shanghai = UTC+8)
    BUSINESS_TIMEZONE: str = "Asia/Shanghai"
    # Failed login rate-limit (per username+IP per 5-minute window)
    LOGIN_RATE_LIMIT_ATTEMPTS: int = 20
    LOGIN_RATE_LIMIT_WINDOW_SECONDS: int = 300
    # Trusted reverse-proxy IPs/CIDRs allowed to supply X-Real-IP / X-Forwarded-For
    TRUSTED_PROXY_IPS: str = "127.0.0.1,::1,172.16.0.0/12,10.0.0.0/8,testclient"

    # Offline License paths & keys (read-only verification key separated from writable heartbeat dir)
    HOST_FINGERPRINT_PATH: str = "/run/labmanager/host-fingerprint.json"
    LICENSE_STORAGE_DIR: str = "/var/lib/labmanager/license"
    FILE_STORAGE_DIR: str = "/var/lib/labmanager/files"
    BACKEND_INTERNAL_URL: str = "http://backend:8000"
    LICENSE_PUBLIC_KEY_PEM: str = ""
    LICENSE_PUBLIC_KEY_PATH: str = "/etc/labmanager/license_public.pem"
    LICENSE_GRACE_DAYS: int = 7
    LICENSE_CACHE_TTL_SECONDS: int = 60

    # Initial superadmin password for first-boot idempotent seeding
    INITIAL_SUPERADMIN_PASSWORD: str = ""

    # Comma-separated explicit CORS origins (production defaults to same-origin behind Nginx; never '*')
    CORS_ALLOWED_ORIGINS: str = ""

    @field_validator("JWT_SECRET")
    @classmethod
    def validate_jwt_secret(cls, v: str) -> str:
        if len(v.strip()) < 32:
            raise ValueError("JWT_SECRET must be at least 32 characters long (Fail-Fast).")
        if _is_weak_secret(v):
            raise ValueError("JWT_SECRET contains a forbidden placeholder/weak value (Fail-Fast).")
        return v

    @model_validator(mode="after")
    def validate_production_secrets(self) -> "Settings":
        if self.APP_ENV == "production":
            db_pwd = _extract_url_password(self.DATABASE_URL)
            if not self.DATABASE_URL.startswith("sqlite"):
                if not db_pwd or len(db_pwd) < 8 or _is_weak_secret(db_pwd):
                    raise ValueError(
                        "DATABASE_URL must specify a strong password (>=8 chars, no weak/placeholder values). Fail-Fast!"
                    )
            redis_pwd = _extract_url_password(self.REDIS_URL)
            if not redis_pwd or len(redis_pwd) < 8 or _is_weak_secret(redis_pwd):
                raise ValueError(
                    "REDIS_URL must specify a strong password (>=8 chars, no passwordless or weak Redis). Fail-Fast!"
                )
        elif self.APP_ENV != "test":
            db_pwd = _extract_url_password(self.DATABASE_URL)
            if db_pwd and _is_weak_secret(db_pwd):
                raise ValueError("DATABASE_URL contains a forbidden placeholder password. Fail-Fast!")
            redis_pwd = _extract_url_password(self.REDIS_URL)
            if redis_pwd and _is_weak_secret(redis_pwd):
                raise ValueError("REDIS_URL contains a forbidden placeholder password. Fail-Fast!")
        return self

    def cors_origins_list(self) -> list[str]:
        if self.CORS_ALLOWED_ORIGINS.strip():
            return [o.strip() for o in self.CORS_ALLOWED_ORIGINS.split(",") if o.strip() and o.strip() != "*"]
        if self.APP_ENV == "production":
            return []
        return [f"http://{host}:{port}" for host in ("localhost", "127.0.0.1") for port in (5173, 5174)]

    def load_license_public_key_pem(self) -> str:
        if self.LICENSE_PUBLIC_KEY_PEM.strip():
            return self.LICENSE_PUBLIC_KEY_PEM
        p = Path(self.LICENSE_PUBLIC_KEY_PATH)
        if p.exists():
            return p.read_text(encoding="utf-8")
        if _BUILTIN_VENDOR_PUBKEY.exists():
            return _BUILTIN_VENDOR_PUBKEY.read_text(encoding="utf-8")
        return ""


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    return Settings()

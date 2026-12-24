from __future__ import annotations

from datetime import datetime, timezone
from zoneinfo import ZoneInfo

from app.core.config import get_settings


def to_naive_utc(dt: datetime) -> datetime:
    """Convert aware datetime to naive UTC; interpret naive datetime in configured business timezone."""
    settings = get_settings()
    tz_name = getattr(settings, "BUSINESS_TIMEZONE", "Asia/Shanghai") or "Asia/Shanghai"
    try:
        local_tz = ZoneInfo(tz_name)
    except Exception:
        from datetime import timedelta

        local_tz = timezone(timedelta(hours=8))
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(tzinfo=local_tz).astimezone(timezone.utc).replace(tzinfo=None)


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

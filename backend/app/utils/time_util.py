from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from app.core.config import get_settings


def _get_business_tz():
    settings = get_settings()
    tz_name = getattr(settings, "BUSINESS_TIMEZONE", "Asia/Shanghai") or "Asia/Shanghai"
    try:
        return ZoneInfo(tz_name)
    except Exception:
        from datetime import timedelta

        return timezone(timedelta(hours=8))


def to_naive_utc(dt: datetime) -> datetime:
    """Convert aware datetime to naive UTC; interpret naive datetime in configured business timezone."""
    local_tz = _get_business_tz()
    if dt.tzinfo is not None:
        return dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt.replace(tzinfo=local_tz).astimezone(timezone.utc).replace(tzinfo=None)


def today_business_date() -> date:
    """Return current calendar date in configured business timezone (default Asia/Shanghai)."""
    return datetime.now(_get_business_tz()).date()


def iso_utc(dt: datetime | None) -> str | None:
    if dt is None:
        return None
    aware = dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)
    return aware.isoformat()


def now_naive_utc() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)

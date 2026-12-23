from __future__ import annotations

import pytest
from pydantic import ValidationError

from app.core.config import Settings


def test_failfast_rejects_short_jwt_secret():
    with pytest.raises(ValidationError, match="32"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="mysql+pymysql://lab:StrongPass99!@mysql:3306/labmanager",
            REDIS_URL="redis://:StrongRedis99!@redis:6379/0",
            JWT_SECRET="too-short",
        )


def test_failfast_rejects_placeholder_jwt_secret():
    with pytest.raises(ValidationError, match="forbidden"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="mysql+pymysql://lab:StrongPass99!@mysql:3306/labmanager",
            REDIS_URL="redis://:StrongRedis99!@redis:6379/0",
            JWT_SECRET="labmanager-dev-secret-change_me-32bytes-minimum",
        )


def test_failfast_rejects_weak_db_password_in_production():
    with pytest.raises(ValidationError, match="DATABASE_URL"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="mysql+pymysql://lab:change_me_mysql_password@mysql:3306/labmanager",
            REDIS_URL="redis://:StrongRedis99!@redis:6379/0",
            JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
        )


def test_accepts_strong_production_config():
    cfg = Settings(
        APP_ENV="production",
        DATABASE_URL="mysql+pymysql://lab:Str0ngDb#2026@mysql:3306/labmanager",
        REDIS_URL="redis://:Str0ngRedis#2026@redis:6379/0",
        JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
    )
    assert cfg.MAX_UPLOAD_MB == 20

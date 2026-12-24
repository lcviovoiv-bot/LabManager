from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import fakeredis
import pytest
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from fastapi.testclient import TestClient

from app.api.deps import reset_license_service
from app.core.config import Settings, get_settings
from app.core.database import get_session_factory, init_engine
from app.core.redis_client import init_redis
from app.core.security import hash_password
from app.main import create_app
from app.models.core import SysGroup, SysGroupMember, SysUser

TEST_JWT_SECRET = "LabMgr_V2_Strong_Test_Secret_Key_9f8e7d6c5b4a3210_OK"


@pytest.fixture(scope="session")
def rsa_keypair():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    ).decode("utf-8")
    return private_key, public_pem


def sign_license_payload(private_key, payload: dict[str, Any]) -> dict[str, Any]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    sig = private_key.sign(canonical, padding.PKCS1v15(), hashes.SHA256())
    return {"payload": payload, "signature": base64.b64encode(sig).decode("ascii")}


@pytest.fixture()
def test_env(tmp_path: Path, rsa_keypair, monkeypatch):
    private_key, public_pem = rsa_keypair

    # Support running against real MySQL 8.0 + Redis in CI, or local SQLite + FakeRedis
    db_url = os.getenv("TEST_DATABASE_URL") or f"sqlite:///{tmp_path / 'labmanager_test.db'}"
    fp_path = tmp_path / "host-fingerprint.json"
    lic_dir = tmp_path / "license"
    lic_dir.mkdir(parents=True, exist_ok=True)
    pub_path = lic_dir / "public.pem"
    pub_path.write_text(public_pem, encoding="utf-8")

    host_fp = {
        "dmiUuidHash": "a1" * 32,
        "nicMacHash": "b2" * 32,
        "diskUuidHash": "c3" * 32,
        "collectedAt": datetime.now(timezone.utc).isoformat(),
    }
    fp_path.write_text(json.dumps(host_fp), encoding="utf-8")

    monkeypatch.setenv("APP_ENV", "test")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("JWT_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("REDIS_URL", os.getenv("TEST_REDIS_URL") or "redis://localhost:6379/15")
    monkeypatch.setenv("HOST_FINGERPRINT_PATH", str(fp_path))
    monkeypatch.setenv("LICENSE_STORAGE_DIR", str(lic_dir))
    monkeypatch.setenv("FILE_STORAGE_DIR", str(tmp_path / "files"))
    monkeypatch.setenv("LICENSE_PUBLIC_KEY_PATH", str(pub_path))
    monkeypatch.setenv("LICENSE_CACHE_TTL_SECONDS", "60")

    get_settings.cache_clear()
    reset_license_service()

    # Run real Alembic migrations (0001_v1_init -> 0002_v2_hardening)
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    init_engine(db_url)
    if os.getenv("TEST_REDIS_URL"):
        redis_store = init_redis(os.getenv("TEST_REDIS_URL"))
        redis_store._client.flushdb()
    else:
        redis_store = init_redis("redis://fake", custom_client=fakeredis.FakeRedis(decode_responses=True))

    # Seed roles + two isolated groups & users for Slice 1 tests
    from sqlalchemy import text
    from app.models.core import SysRole

    session_factory = get_session_factory()
    with session_factory() as db:
        if not db_url.startswith("sqlite"):
            db.execute(text("SET FOREIGN_KEY_CHECKS = 0"))
            for tbl in (
                "stock_idempotency",
                "leave_request",
                "approval_task",
                "approval_instance",
                "approval_flow",
                "file_version",
                "file_object",
                "file_folder",
                "achievement",
                "project_handover",
                "progress_report",
                "experiment_data",
                "project",
                "stock_usage",
                "stock_batch",
                "material",
                "reservation",
                "instrument",
                "notification",
                "notice",
                "reimbursement",
                "purchase_quote",
                "purchase_request",
                "budget_ledger",
                "budget_item",
                "fund",
                "sys_audit_log",
                "sys_license",
                "student_profile",
                "sys_group_member",
                "sys_role_permission",
                "sys_permission",
                "sys_user",
                "sys_group",
                "sys_role",
            ):
                db.execute(text(f"TRUNCATE TABLE {tbl}"))
            db.execute(text("SET FOREIGN_KEY_CHECKS = 1"))
            db.commit()

        role_pi = SysRole(id=1, role_code="PI", role_name="导师（PI）")
        role_ga = SysRole(id=2, role_code="GROUP_ADMIN", role_name="课题组管理员")
        role_mem = SysRole(id=3, role_code="MEMBER", role_name="学生/成员")
        role_fin = SysRole(id=4, role_code="FINANCE_ADMIN", role_name="财务管理员")
        db.add_all([role_pi, role_ga, role_mem, role_fin])
        db.flush()
        from app.core.seed import sync_permissions_and_role_matrix

        sync_permissions_and_role_matrix(db)

        g1 = SysGroup(group_code="GRP-ALPHA", name="阿尔法课题组", department="化学学院", status=1)
        g2 = SysGroup(group_code="GRP-BETA", name="贝塔课题组", department="物理学院", status=1)
        db.add_all([g1, g2])
        db.flush()

        sa_user = SysUser(
            username="superadmin",
            password_hash=hash_password("SuperAdmin#2026!"),
            real_name="系统超管",
            is_super_admin=1,
            status=1,
            token_version=1,
        )
        pi_alpha = SysUser(
            username="pi_alpha",
            password_hash=hash_password("PiAlpha#2026!"),
            real_name="张导师",
            is_super_admin=0,
            status=1,
            token_version=1,
        )
        member_alpha = SysUser(
            username="stu_alpha",
            password_hash=hash_password("StuAlpha#2026!"),
            real_name="李同学",
            is_super_admin=0,
            status=1,
            token_version=1,
        )
        pi_beta = SysUser(
            username="pi_beta",
            password_hash=hash_password("PiBeta#2026!"),
            real_name="王导师",
            is_super_admin=0,
            status=1,
            token_version=1,
        )
        db.add_all([sa_user, pi_alpha, member_alpha, pi_beta])
        db.flush()

        db.add_all(
            [
                SysGroupMember(group_id=g1.id, user_id=pi_alpha.id, role_id=1, status=1),
                SysGroupMember(group_id=g1.id, user_id=member_alpha.id, role_id=3, status=1),
                SysGroupMember(group_id=g2.id, user_id=pi_beta.id, role_id=1, status=1),
            ]
        )
        db.commit()

        seed_ids = {
            "g1_id": g1.id,
            "g2_id": g2.id,
            "sa_id": sa_user.id,
            "pi_alpha_id": pi_alpha.id,
            "member_alpha_id": member_alpha.id,
            "pi_beta_id": pi_beta.id,
        }

    app = create_app()
    client = TestClient(app)

    yield {
        "client": client,
        "db_url": db_url,
        "host_fp": host_fp,
        "private_key": private_key,
        "public_pem": public_pem,
        "lic_dir": lic_dir,
        "redis_store": redis_store,
        "ids": seed_ids,
        "settings": get_settings(),
    }

    get_settings.cache_clear()
    reset_license_service()


def login_as(client: TestClient, username: str, password: str) -> dict[str, Any]:
    resp = client.post("/api/v1/auth/login", json={"username": username, "password": password})
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]


def install_active_license(test_env: dict[str, Any], days_valid: int = 365) -> dict[str, Any]:
    sa_auth = login_as(test_env["client"], "superadmin", "SuperAdmin#2026!")
    expire_at = (datetime.now(timezone.utc) + timedelta(days=days_valid)).isoformat()
    payload = {
        "licenseId": "LIC-2026-DEMO-001",
        "institutionName": "示例大学材料学院",
        "maxGroups": 20,
        "maxUsers": 500,
        "expireAt": expire_at,
        "hardwareFingerprint": {
            "dmiUuidHash": test_env["host_fp"]["dmiUuidHash"],
            "nicMacHash": test_env["host_fp"]["nicMacHash"],
            "diskUuidHash": test_env["host_fp"]["diskUuidHash"],
        },
    }
    doc = sign_license_payload(test_env["private_key"], payload)
    resp = test_env["client"].post(
        "/api/v1/admin/license/upload",
        json=doc,
        headers={"Authorization": f"Bearer {sa_auth['accessToken']}"},
    )
    assert resp.status_code == 200, resp.text
    return resp.json()["data"]

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import create_engine, text

from app.api.deps import get_license_service, reset_license_service
from app.core.config import Settings, get_settings
from app.core.database import get_session_factory, init_engine
from app.core.security import hash_password
from app.core.seed import seed_database
from app.models.core import (
    SysGroup,
    SysGroupMember,
    SysRole,
    SysUser,
)
from app.services.license_service import LicenseService
from tests.conftest import install_active_license, login_as, sign_license_payload


def _locate_sign_license_script() -> Path:
    candidates = [
        Path(__file__).resolve().parents[2] / "deploy" / "scripts" / "sign-license.py",
        Path("/app/deploy/scripts/sign-license.py"),
    ]
    for p in candidates:
        if p.exists():
            return p
    pytest.skip("deploy/scripts/sign-license.py not found in workspace")


# =========================================================================
# P0-1 & P1-2: sign-license.py e2e CLI keygen + sign -> upload activation
# =========================================================================
def test_p0_1_sign_license_cli_end_to_end_activation_and_p1_2_fields(test_env, tmp_path: Path, monkeypatch):
    script = _locate_sign_license_script()
    keys_dir = tmp_path / "keys"
    priv_pem = keys_dir / "private.pem"
    pub_pem = keys_dir / "public.pem"
    lic_file = tmp_path / "lab.lic"
    fp_file = tmp_path / "cli_fp.json"
    fp_file.write_text(json.dumps(test_env["host_fp"]), encoding="utf-8")

    # 1. Generate RSA-2048 keypair via sign-license.py
    r1 = subprocess.run(
        [sys.executable, str(script), "keygen", "--out-dir", str(keys_dir)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert priv_pem.exists() and pub_pem.exists(), r1.stderr

    # 2. Sign .lic file via sign-license.py
    valid_from = datetime.now(timezone.utc).date().isoformat()
    valid_until = (datetime.now(timezone.utc) + timedelta(days=180)).date().isoformat()
    r2 = subprocess.run(
        [
            sys.executable,
            str(script),
            "sign",
            "--private-key",
            str(priv_pem),
            "--fingerprint",
            str(fp_file),
            "--instance",
            "湖南大学化学化工学院",
            "--valid-from",
            valid_from,
            "--valid-until",
            valid_until,
            "--max-groups",
            "12",
            "--max-users",
            "300",
            "--out",
            str(lic_file),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert lic_file.exists(), r2.stderr
    lic_doc = json.loads(lic_file.read_text(encoding="utf-8"))
    assert "payload" in lic_doc and "signature" in lic_doc
    assert "hardwareFingerprint" in lic_doc["payload"]
    assert "expireAt" in lic_doc["payload"]
    assert "institutionName" in lic_doc["payload"]

    # 3. Point backend to generated public key & upload .lic via real HTTP API
    monkeypatch.setenv("LICENSE_PUBLIC_KEY_PATH", str(pub_pem))
    get_settings.cache_clear()
    reset_license_service()

    client = test_env["client"]
    sa = login_as(client, "superadmin", "SuperAdmin#2026!")
    resp = client.post(
        "/api/v1/admin/license/upload",
        json=lic_doc,
        headers={"Authorization": f"Bearer {sa['accessToken']}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert data["status"] == "ACTIVE"
    # P1-2: frontend AdminLicenseView.vue fields must be present and non-null
    assert data["instanceName"] == "湖南大学化学化工学院"
    assert data["validUntil"] is not None
    assert isinstance(data["daysRemaining"], int) and data["daysRemaining"] >= 179
    assert data["readOnly"] is False


# =========================================================================
# P0-2: Re-uploading valid .lic MUST NOT launder CLOCK_ROLLBACK
# =========================================================================
def test_p0_2_reupload_license_cannot_launder_clock_rollback(test_env):
    install_active_license(test_env, days_valid=365)

    # Simulate system clock rolled back 3 hours behind heartbeat.json
    hb_path = test_env["lic_dir"] / "heartbeat.json"
    future_ts = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    hb_path.write_text(json.dumps({"lastSeenUtc": future_ts}), encoding="utf-8")

    lic_service = get_license_service(test_env["settings"])
    lic_service.invalidate_cache()

    client = test_env["client"]
    sa = login_as(client, "superadmin", "SuperAdmin#2026!")
    payload = {
        "licenseId": "LIC-REUPLOAD-ATTEMPT",
        "institutionName": "示例大学",
        "maxGroups": 20,
        "maxUsers": 500,
        "expireAt": (datetime.now(timezone.utc) + timedelta(days=365)).isoformat(),
        "hardwareFingerprint": test_env["host_fp"],
    }
    doc = sign_license_payload(test_env["private_key"], payload)

    resp = client.post(
        "/api/v1/admin/license/upload",
        json=doc,
        headers={"Authorization": f"Bearer {sa['accessToken']}"},
    )
    assert resp.status_code == 423
    assert resp.json()["code"] == 42301

    # heartbeat.json must NOT have been overwritten backward
    saved_hb = json.loads(hb_path.read_text(encoding="utf-8"))["lastSeenUtc"]
    assert saved_hb == future_ts

    # License state must remain CLOCK_ROLLBACK / read_only=True
    with get_session_factory()() as db:
        state = lic_service.evaluate(db, force_refresh=True)
        assert state.status == "CLOCK_ROLLBACK"
        assert state.read_only is True


# =========================================================================
# P0-3: seed.py idempotent bootstrap & production demo-group suppression
# =========================================================================
def test_p0_3_seed_database_idempotent_and_production_safe(tmp_path: Path, monkeypatch):
    db_url = f"sqlite:///{tmp_path / 'seed_test.db'}"
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)
    command.upgrade(alembic_cfg, "head")

    # 1. Fail-Fast when INITIAL_SUPERADMIN_PASSWORD < 12 chars
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", db_url)
    monkeypatch.setenv("REDIS_URL", "redis://:Str0ngRedis#2026@localhost:6379/0")
    monkeypatch.setenv("JWT_SECRET", "Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong")
    monkeypatch.setenv("INITIAL_SUPERADMIN_PASSWORD", "short")
    get_settings.cache_clear()
    init_engine(db_url)
    with get_session_factory()() as db:
        with pytest.raises(RuntimeError, match="INITIAL_SUPERADMIN_PASSWORD"):
            seed_database(db)

    # 2. Valid production seed: roles + 17 perms + role_perms + superadmin, NO demo group
    monkeypatch.setenv("INITIAL_SUPERADMIN_PASSWORD", "SuperAdminProd#2026!")
    get_settings.cache_clear()
    with get_session_factory()() as db:
        first = seed_database(db)
        assert first["createdSuperadmin"] is True
        assert first["createdDemoGroup"] is False

        # 3. Second invocation is fully idempotent
        second = seed_database(db)
        assert second["createdSuperadmin"] is False
        assert second["createdDemoGroup"] is False

    with get_session_factory()() as db:
        assert db.query(SysRole).count() == 4
        assert db.execute(text("SELECT COUNT(*) FROM sys_permission")).scalar() == 17
        assert db.execute(text("SELECT COUNT(*) FROM sys_role_permission")).scalar() >= 17
        sa = db.query(SysUser).filter(SysUser.username == "superadmin").first()
        assert sa is not None and sa.is_super_admin == 1
        assert db.query(SysGroup).filter(SysGroup.group_code == "LAB-DEMO-01").first() is None


# =========================================================================
# P0-4: Built-in vendor_public.pem fallback exists & loads cleanly
# =========================================================================
def test_p0_4_builtin_vendor_public_key_fallback(tmp_path: Path):
    settings = Settings(
        APP_ENV="test",
        DATABASE_URL=f"sqlite:///{tmp_path / 'dummy.db'}",
        JWT_SECRET="LabMgr_V2_Strong_Test_Secret_Key_9f8e7d6c5b4a3210_OK",
        LICENSE_PUBLIC_KEY_PATH=str(tmp_path / "nonexistent_public.pem"),
        LICENSE_STORAGE_DIR=str(tmp_path / "lic"),
        HOST_FINGERPRINT_PATH=str(tmp_path / "fp.json"),
    )
    pub_pem = settings.load_license_public_key_pem()
    assert "BEGIN PUBLIC KEY" in pub_pem


# =========================================================================
# P0-5 & P1-8: GROUP_ADMIN cannot offboard PI; MEMBER cannot export CSV
# =========================================================================
def test_p0_5_group_admin_cannot_offboard_pi_and_member_cannot_export(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    # Add a GROUP_ADMIN to g1
    with get_session_factory()() as db:
        ga = SysUser(
            username="ga_alpha",
            password_hash=hash_password("GaAlpha#2026!"),
            real_name="赵管理员",
            is_super_admin=0,
            status=1,
            token_version=1,
        )
        db.add(ga)
        db.flush()
        db.add(SysGroupMember(group_id=ids["g1_id"], user_id=ga.id, role_id=2, status=1))
        db.commit()

    ga_auth = login_as(client, "ga_alpha", "GaAlpha#2026!")
    ga_headers = {"Authorization": f"Bearer {ga_auth['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # GROUP_ADMIN attempting to offboard PI must be blocked with 403 / 40301
    resp = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['pi_alpha_id']}/offboard",
        headers=ga_headers,
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301

    # P1-8: Regular MEMBER attempting to export group members CSV must be blocked with 403
    stu_auth = login_as(client, "stu_alpha", "StuAlpha#2026!")
    stu_headers = {"Authorization": f"Bearer {stu_auth['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    exp = client.get(f"/api/v1/groups/{ids['g1_id']}/members/export", headers=stu_headers)
    assert exp.status_code == 403
    assert exp.json()["code"] == 40301


# =========================================================================
# P0-7: pdfplumber importable & finance.py reconcile_match uses ok()
# =========================================================================
def test_p0_7_pdfplumber_available_and_finance_reconcile_match_ok(test_env):
    import pdfplumber  # noqa: F401

    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    headers = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    resp = client.post(
        "/api/v1/reimbursements/reconcile-match",
        json={"schoolRecords": [], "dayTolerance": 3},
        headers=headers,
    )
    assert resp.status_code == 200, resp.text
    assert resp.json()["code"] == 0


# =========================================================================
# P1-3: /auth/login & /auth/me include roleName
# =========================================================================
def test_p1_3_auth_groups_include_role_name(test_env):
    client = test_env["client"]
    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    assert pi["groups"][0]["roleCode"] == "PI"
    assert pi["groups"][0]["roleName"] == "导师（PI）"

    me = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {pi['accessToken']}"})
    assert me.status_code == 200
    assert me.json()["data"]["groups"][0]["roleName"] == "导师（PI）"


# =========================================================================
# P1-4: "unknown" fingerprint collision blocked + 7-day hardware drift grace
# =========================================================================
def test_p1_4_unknown_fingerprint_no_collision_and_hardware_drift_grace(test_env):
    unknown_hash = hashlib.sha256(b"unknown").hexdigest()
    fp_a = {"dmiUuidHash": unknown_hash, "nicMacHash": "", "diskUuidHash": unknown_hash}
    fp_b = {"dmiUuidHash": unknown_hash, "nicMacHash": "", "diskUuidHash": unknown_hash}
    assert LicenseService.match_fingerprint(fp_a, fp_b) == 0

    # Install active license, then simulate hardware replacement (0/3 match)
    install_active_license(test_env, days_valid=365)
    drifted_fp = {
        "dmiUuidHash": "d4" * 32,
        "nicMacHash": "e5" * 32,
        "diskUuidHash": "f6" * 32,
    }
    Path(test_env["settings"].HOST_FINGERPRINT_PATH).write_text(json.dumps(drifted_fp), encoding="utf-8")

    lic_service = get_license_service(test_env["settings"])
    with get_session_factory()() as db:
        now = datetime.now(timezone.utc)
        s1 = lic_service.evaluate(db, now_utc=now, force_refresh=True)
        assert s1.status == "GRACE_PERIOD"
        assert s1.read_only is False

        # 8 days later -> READ_ONLY
        s2 = lic_service.evaluate(db, now_utc=now + timedelta(days=8), force_refresh=True)
        assert s2.status == "READ_ONLY"
        assert s2.read_only is True


# =========================================================================
# P1-5: Unauthenticated write returns 401 before touching License DB
# =========================================================================
def test_p1_5_unauthenticated_write_returns_401_not_423(test_env):
    client = test_env["client"]
    ids = test_env["ids"]
    # No license installed AND no Authorization header -> must return 401, not 423
    resp = client.post(f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard")
    assert resp.status_code == 401


# =========================================================================
# P1-6: Access TTL == 1800 & production Fail-Fast rejects weak Redis/DB URLs
# =========================================================================
def test_p1_6_config_access_ttl_and_production_fail_fast():
    default_settings = Settings(
        APP_ENV="test",
        DATABASE_URL="sqlite:///./tmp.db",
        JWT_SECRET="LabMgr_V2_Strong_Test_Secret_Key_9f8e7d6c5b4a3210_OK",
    )
    assert default_settings.JWT_ACCESS_TTL_SECONDS == 1800

    # Passwordless Redis in production must fail fast
    with pytest.raises(ValueError, match="REDIS_URL"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="mysql+pymysql://lab:Str0ngDb#2026@mysql:3306/labmanager",
            REDIS_URL="redis://redis:6379/0",
            JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
        )

    # Weak DB password in production must fail fast
    with pytest.raises(ValueError, match="DATABASE_URL"):
        Settings(
            APP_ENV="production",
            DATABASE_URL="mysql+pymysql://lab:123456@mysql:3306/labmanager",
            REDIS_URL="redis://:Str0ngRedis#2026@redis:6379/0",
            JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
        )


# =========================================================================
# P1-7: /logout ownership, atomic /refresh replay protection, whitelist
# =========================================================================
def test_p1_7_logout_ownership_atomic_refresh_and_whitelist(test_env):
    client = test_env["client"]
    pi_a = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_b = login_as(client, "pi_beta", "PiBeta#2026!")

    # 1. pi_alpha trying to revoke pi_beta's refresh token -> 403 / 40301
    cross = client.post(
        "/api/v1/auth/logout",
        json={"refreshToken": pi_b["refreshToken"]},
        headers={"Authorization": f"Bearer {pi_a['accessToken']}"},
    )
    assert cross.status_code == 403
    assert cross.json()["code"] == 40301

    # 2. Concurrent /refresh replay: only ONE request may succeed
    def _do_refresh():
        return client.post("/api/v1/auth/refresh", json={"refreshToken": pi_b["refreshToken"]}).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        codes = list(pool.map(lambda _: _do_refresh(), range(4)))
    assert codes.count(200) == 1
    assert codes.count(401) == 3

    # 3. Redis flush invalidates whitelisted refresh tokens (no resurrection on restart)
    pi_fresh = login_as(client, "pi_alpha", "PiAlpha#2026!")
    test_env["redis_store"]._client.flushdb()
    after_flush = client.post("/api/v1/auth/refresh", json={"refreshToken": pi_fresh["refreshToken"]})
    assert after_flush.status_code == 401


# =========================================================================
# P1-8: Disabled SysGroup blocked & non-numeric group_id returns 40001
# =========================================================================
def test_p1_8_disabled_group_blocked_and_non_numeric_group_id_400(test_env):
    client = test_env["client"]
    ids = test_env["ids"]
    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")

    # Non-numeric path group_id -> 400 (not 500)
    bad = client.get(
        "/api/v1/groups/not-a-number/members",
        headers={"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])},
    )
    assert bad.status_code == 400
    assert bad.json()["code"] == 40001

    # Disable g1 -> access denied with 403 / 40301
    with get_session_factory()() as db:
        g1 = db.get(SysGroup, ids["g1_id"])
        g1.status = 0
        db.commit()

    disabled_resp = client.get(
        f"/api/v1/groups/{ids['g1_id']}/members",
        headers={"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])},
    )
    assert disabled_resp.status_code == 403
    assert disabled_resp.json()["code"] == 40301


# =========================================================================
# P1-9: Alembic downgrade base -> upgrade head round-trip & group-scoped uniques
# =========================================================================
def test_p1_9_alembic_downgrade_upgrade_and_scoped_uniques(tmp_path: Path):
    db_url = f"sqlite:///{tmp_path / 'alembic_roundtrip.db'}"
    backend_dir = Path(__file__).resolve().parents[1]
    alembic_cfg = Config(str(backend_dir / "alembic.ini"))
    alembic_cfg.set_main_option("script_location", str(backend_dir / "alembic"))
    alembic_cfg.set_main_option("sqlalchemy.url", db_url)

    command.upgrade(alembic_cfg, "head")
    command.downgrade(alembic_cfg, "base")
    command.upgrade(alembic_cfg, "head")

    # Verify two different groups can share the same instrument.asset_code and stock_batch.batch_code
    engine = create_engine(db_url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "INSERT INTO instrument (group_id, asset_code, name, manager_id, status) VALUES "
                "(1, 'INST-001', 'XRD', 1, 'AVAILABLE'), "
                "(2, 'INST-001', 'XRD', 2, 'AVAILABLE')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO stock_batch (group_id, material_id, batch_code, initial_qty, remaining_qty, in_date, expire_date) VALUES "
                "(1, 10, 'LOT-2026', 10.0, 10.0, '2026-01-01', '2027-01-01'), "
                "(2, 20, 'LOT-2026', 10.0, 10.0, '2026-01-01', '2027-01-01')"
            )
        )
    engine.dispose()

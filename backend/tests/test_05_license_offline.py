from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

from app.api.deps import get_license_service
from app.core.database import get_session_factory
from tests.conftest import install_active_license, login_as, sign_license_payload


def test_unlicensed_blocks_writes_with_423_but_allows_read_and_export(test_env):
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    headers = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # Mutating request blocked with 423 Locked (42301)
    mut = client.post(f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard", headers=headers)
    assert mut.status_code == 423
    assert mut.json()["code"] == 42301

    # Read & authenticated CSV export STILL succeed (permanent data access guarantee)
    read_resp = client.get(f"/api/v1/groups/{ids['g1_id']}/members", headers=headers)
    assert read_resp.status_code == 200

    export_resp = client.get(f"/api/v1/groups/{ids['g1_id']}/members/export", headers=headers)
    assert export_resp.status_code == 200
    assert "text/csv" in export_resp.headers["content-type"]
    assert "pi_alpha" in export_resp.text


def test_forged_license_signature_is_rejected(test_env):
    client = test_env["client"]
    sa = login_as(client, "superadmin", "SuperAdmin#2026!")

    bad_doc = {
        "payload": {
            "licenseId": "LIC-FORGED",
            "institutionName": "Fake Lab",
            "maxGroups": 99,
            "maxUsers": 999,
            "expireAt": (datetime.now(timezone.utc) + timedelta(days=365)).isoformat(),
            "hardwareFingerprint": test_env["host_fp"],
        },
        "signature": "AAAA_NOT_A_VALID_SIGNATURE_AAAA",
    }
    resp = client.post(
        "/api/v1/admin/license/upload",
        json=bad_doc,
        headers={"Authorization": f"Bearer {sa['accessToken']}"},
    )
    assert resp.status_code == 400
    assert "签名校验失败" in resp.json()["message"]


def test_clock_rollback_triggers_423_readonly_protection(test_env):
    install_active_license(test_env, days_valid=365)

    # Simulate host heartbeat recorded 2 hours in the future (system clock rolled back)
    hb_path = test_env["lic_dir"] / "heartbeat.json"
    future_ts = (datetime.now(timezone.utc) + timedelta(hours=2)).isoformat()
    hb_path.write_text(json.dumps({"lastSeenUtc": future_ts}), encoding="utf-8")

    lic_service = get_license_service(test_env["settings"])
    lic_service.invalidate_cache()

    with get_session_factory()() as db:
        state = lic_service.evaluate(db, force_refresh=True)
        assert state.status == "CLOCK_ROLLBACK"
        assert state.read_only is True

    # Mutating API returns 423
    client = test_env["client"]
    ids = test_env["ids"]
    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    resp = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard",
        headers={"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])},
    )
    assert resp.status_code == 423
    assert resp.json()["code"] == 42301


def test_grace_period_and_post_grace_readonly_downgrade(test_env):
    # P1-4: Uploading an already-expired license is rejected immediately
    client = test_env["client"]
    sa = login_as(client, "superadmin", "SuperAdmin#2026!")
    expired_payload = {
        "licenseId": "LIC-EXPIRED-UPLOAD",
        "institutionName": "示例大学",
        "maxGroups": 10,
        "maxUsers": 100,
        "expireAt": (datetime.now(timezone.utc) - timedelta(days=2)).isoformat(),
        "hardwareFingerprint": test_env["host_fp"],
    }
    expired_doc = sign_license_payload(test_env["private_key"], expired_payload)
    rej = client.post(
        "/api/v1/admin/license/upload",
        json=expired_doc,
        headers={"Authorization": f"Bearer {sa['accessToken']}"},
    )
    assert rej.status_code == 400
    assert "已过有效期" in rej.json()["message"]

    # Upload a valid license expiring in 1 day, then advance clock into grace period and beyond
    install_active_license(test_env, days_valid=1)
    lic_service = get_license_service(test_env["settings"])

    with get_session_factory()() as db:
        grace_now = datetime.now(timezone.utc) + timedelta(days=3)
        grace_state = lic_service.evaluate(db, now_utc=grace_now, force_refresh=True)
        assert grace_state.status == "GRACE_PERIOD"
        assert grace_state.read_only is False

        # Simulate 10 days later (past 7-day grace period) -> READ_ONLY
        future_now = datetime.now(timezone.utc) + timedelta(days=10)
        ro_state = lic_service.evaluate(db, now_utc=future_now, force_refresh=True)
        assert ro_state.status == "READ_ONLY"
        assert ro_state.read_only is True


def test_two_of_three_hardware_fingerprint_tolerance(test_env):
    client = test_env["client"]
    sa = login_as(client, "superadmin", "SuperAdmin#2026!")
    payload = {
        "licenseId": "LIC-2OF3-OK",
        "institutionName": "示例大学",
        "maxGroups": 10,
        "maxUsers": 100,
        "expireAt": (datetime.now(timezone.utc) + timedelta(days=90)).isoformat(),
        "hardwareFingerprint": {
            "dmiUuidHash": test_env["host_fp"]["dmiUuidHash"],
            "nicMacHash": "changed_nic_mac_hash",  # Replaced NIC
            "diskUuidHash": test_env["host_fp"]["diskUuidHash"],
        },
    }
    doc = sign_license_payload(test_env["private_key"], payload)
    resp = client.post(
        "/api/v1/admin/license/upload",
        json=doc,
        headers={"Authorization": f"Bearer {sa['accessToken']}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["status"] == "ACTIVE"

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

import jwt
import pytest

from app.core.exceptions import AppError
from app.services.file_service import _resolve_object_path
from tests.conftest import TEST_JWT_SECRET, install_active_license, login_as


# =========================================================================
# P1-1: /auth/logout verifies refresh token signature (prevents JTI DoS)
# =========================================================================
def test_p1_1_logout_verifies_refresh_signature_and_blocks_forged_jti_revocation(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    victim = login_as(client, "pi_alpha", "PiAlpha#2026!")
    attacker = login_as(client, "stu_alpha", "StuAlpha#2026!")

    # Extract victim's refresh token jti (simulating attacker knowing/guessing a jti)
    victim_payload = jwt.decode(victim["refreshToken"], TEST_JWT_SECRET, algorithms=["HS256"])
    victim_jti = victim_payload["jti"]

    # Forge an HS256 token signed with a WRONG secret carrying victim's jti
    forged_refresh = jwt.encode(
        {
            "sub": str(ids["member_alpha_id"]),
            "typ": "refresh",
            "jti": victim_jti,
            "exp": int((datetime.now(timezone.utc) + timedelta(days=1)).timestamp()),
        },
        "WRONG_SECRET_KEY_FOR_FORGERY_TEST_1234567890",
        algorithm="HS256",
    )

    # Attacker calls /auth/logout with forged refresh token
    resp = client.post(
        "/api/v1/auth/logout",
        json={"refreshToken": forged_refresh},
        headers={"Authorization": f"Bearer {attacker['accessToken']}"},
    )
    assert resp.status_code == 200

    # Victim's refresh token MUST NOT have been revoked!
    refreshed = client.post(
        "/api/v1/auth/refresh",
        json={"refreshToken": victim["refreshToken"]},
    )
    assert refreshed.status_code == 200, refreshed.text
    assert refreshed.json()["data"]["accessToken"]


# =========================================================================
# P1-2: Cannot add superadmin to group; adding existing user doesn't kick them out
# =========================================================================
def test_p1_2_block_superadmin_group_add_and_no_cross_group_kickout(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi_a = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_b = login_as(client, "pi_beta", "PiBeta#2026!")
    pi_a_h = {"Authorization": f"Bearer {pi_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    pi_b_h = {"Authorization": f"Bearer {pi_b['accessToken']}", "X-Group-Id": str(ids["g2_id"])}

    # 1. Attempting to add superadmin by userId (blocked as blind userId add: 400) or username -> 403
    r_sa_id = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members",
        json={"userId": ids["sa_id"], "roleCode": "MEMBER"},
        headers=pi_a_h,
    )
    assert r_sa_id.status_code in (400, 403)

    r_sa_name = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members",
        json={"username": "superadmin", "roleCode": "MEMBER"},
        headers=pi_a_h,
    )
    assert r_sa_name.status_code == 403

    # 2. Adding existing user pi_beta to Group Alpha (via exact username + realName) MUST NOT invalidate pi_beta's active session
    r_add = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members",
        json={"username": "pi_beta", "realName": "王导师", "roleCode": "MEMBER"},
        headers=pi_a_h,
    )
    assert r_add.status_code == 200, r_add.text

    still_valid = client.get("/api/v1/dashboard/summary", headers=pi_b_h)
    assert still_valid.status_code == 200, still_valid.text


# =========================================================================
# P1-3: Financial privacy isolation for MEMBER role
# =========================================================================
def test_p1_3_member_financial_privacy_isolation(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    fund = client.post(
        "/api/v1/funds",
        json={"fundCode": "F-P13-PRIV", "name": "隐私隔离经费", "totalAmount": 50000},
        headers=pi_h,
    ).json()["data"]
    bi = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund["id"], "category": "测试费", "budgetAmount": 20000},
        headers=pi_h,
    ).json()["data"]

    # PI creates a purchase & reimbursement; student creates their own
    pr_pi = client.post(
        "/api/v1/purchases",
        json={"budgetItemId": bi["id"], "purchaseType": "CONSUMABLE", "estimatedAmount": 1200},
        headers=pi_h,
    ).json()["data"]
    pr_stu = client.post(
        "/api/v1/purchases",
        json={"budgetItemId": bi["id"], "purchaseType": "CONSUMABLE", "estimatedAmount": 300},
        headers=stu_h,
    ).json()["data"]
    rb_pi = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi["id"], "invoiceNo": "INV-PI-PRIV-1", "amount": 800},
        headers=pi_h,
    ).json()["data"]
    rb_stu = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi["id"], "invoiceNo": "INV-STU-PRIV-1", "amount": 150},
        headers=stu_h,
    ).json()["data"]

    # 1. MEMBER gets 403 on GET /funds and GET /budget-items/{id}/ledger
    assert client.get("/api/v1/funds", headers=stu_h).status_code == 403
    assert client.get(f"/api/v1/budget-items/{bi['id']}/ledger", headers=stu_h).status_code == 403

    # 2. MEMBER sees masked budget items (only id/fundId/fundName/category, no balance numbers)
    stu_bis = client.get("/api/v1/budget-items", headers=stu_h).json()["data"]
    target_bi = next(it for it in stu_bis if it["id"] == bi["id"])
    assert target_bi["category"] == "测试费"
    assert "budgetAmount" not in target_bi
    assert "availableAmount" not in target_bi
    assert "frozenAmount" not in target_bi

    # 3. MEMBER only sees their own purchases & reimbursements
    stu_prs = client.get("/api/v1/purchases", headers=stu_h).json()["data"]
    stu_pr_ids = {p["id"] for p in stu_prs}
    assert pr_stu["id"] in stu_pr_ids
    assert pr_pi["id"] not in stu_pr_ids

    stu_rbs = client.get("/api/v1/reimbursements", headers=stu_h).json()["data"]
    stu_rb_ids = {r["id"] for r in stu_rbs}
    assert rb_stu["id"] in stu_rb_ids
    assert rb_pi["id"] not in stu_rb_ids


# =========================================================================
# P1-4: Unified dashboard approval dispatch for RESERVATION & HANDOVER
# =========================================================================
def test_p1_4_dashboard_approval_dispatch_reservation_and_handover(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # 1. RESERVATION approve via /approvals/tasks/RESERVATION-{id}/approve
    inst = client.post(
        "/api/v1/instruments",
        json={"assetCode": "INST-P14-01", "name": "拉曼光谱仪", "needApproval": True},
        headers=pi_h,
    ).json()["data"]
    st = (datetime.now(timezone.utc) + timedelta(hours=5)).isoformat()
    et = (datetime.now(timezone.utc) + timedelta(hours=6)).isoformat()
    resv = client.post(
        "/api/v1/reservations",
        json={"instrumentId": inst["id"], "startTime": st, "endTime": et},
        headers=stu_h,
    ).json()["data"]
    appr_r = client.post(
        f"/api/v1/approvals/tasks/RESERVATION-{resv['id']}/approve",
        json={"reason": "准予上机"},
        headers=pi_h,
    )
    assert appr_r.status_code == 200, appr_r.text
    assert appr_r.json()["data"]["status"] == "CONFIRMED"

    # 2. HANDOVER reject via /approvals/tasks/HANDOVER-{id}/reject -> REJECTED (not CANCELLED)
    proj = client.post(
        "/api/v1/projects",
        json={"projectCode": "PRJ-P14-01", "name": "交接驳回测试课题", "sourceType": "VERTICAL", "ownerId": ids["member_alpha_id"]},
        headers=pi_h,
    ).json()["data"]
    ho = client.post(
        f"/api/v1/projects/{proj['id']}/handover",
        json={"toUserId": ids["pi_alpha_id"], "checklist": {"data": True}},
        headers=stu_h,
    ).json()["data"]
    rej_h = client.post(
        f"/api/v1/approvals/tasks/HANDOVER-{ho['id']}/reject",
        json={"reason": "原始实验记录未补齐"},
        headers=pi_h,
    )
    assert rej_h.status_code == 200, rej_h.text
    assert rej_h.json()["data"]["status"] == "REJECTED"


# =========================================================================
# P1-5: Offboard checklist blocks PENDING_APPROVAL controlled reagent claim
# =========================================================================
def test_p1_5_offboard_blocked_by_pending_approval_controlled_claim(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    mat = client.post(
        "/api/v1/materials",
        json={"name": "剧毒氰化物测试品", "baseUnit": "g", "casNo": "151-50-8", "hazardLevel": 2},
        headers=pi_h,
    ).json()["data"]
    client.post(
        "/api/v1/stock-batches",
        json={"materialId": mat["id"], "initialQty": 100, "expireDate": (date.today() + timedelta(days=180)).isoformat()},
        headers=pi_h,
    )
    claim = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": mat["id"], "quantity": 5},
        headers=stu_h,
    ).json()["data"]
    assert claim["status"] == "PENDING_APPROVAL"

    chk = client.get(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard-checklist",
        headers=pi_h,
    ).json()["data"]
    assert chk["canOffboard"] is False
    assert any(not it["passed"] and it["blockingCount"] >= 1 for it in chk["items"])

    off = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard",
        headers=pi_h,
    )
    assert off.status_code == 409


# =========================================================================
# P1-6: Active web file MIME neutralization (XSS) & path traversal guard
# =========================================================================
def test_p1_6_file_xss_headers_and_path_traversal_guard(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # S3 hardening: active web/script uploads are now blocked at upload time (40001)
    up_html = client.post(
        "/api/v1/files/upload",
        files={"file": ("poc.html", b"<script>alert(1)</script>", "text/html")},
        headers=pi_h,
    )
    assert up_html.status_code == 400
    assert up_html.json()["code"] == 40001

    # Safe upload still returns nosniff + sandbox security headers on download
    up = client.post(
        "/api/v1/files/upload",
        files={"file": ("report.bin", b"binary payload", "application/octet-stream")},
        headers=pi_h,
    )
    assert up.status_code == 200
    fid = up.json()["data"]["id"]

    dl = client.get(f"/api/v1/files/{fid}/download", headers=pi_h)
    assert dl.status_code == 200
    assert dl.headers.get("x-content-type-options") == "nosniff"
    assert dl.headers.get("content-type", "").startswith("application/octet-stream")
    assert "sandbox" in (dl.headers.get("content-security-policy") or "")

    # Path traversal guard
    with pytest.raises(AppError) as exc_info:
        _resolve_object_path("../../etc/passwd")
    assert exc_info.value.status_code == 400

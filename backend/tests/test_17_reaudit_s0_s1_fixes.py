from __future__ import annotations

import base64
from datetime import datetime, timedelta, timezone
from urllib.parse import quote

import jwt
from sqlalchemy import select

from app.core.database import get_session_factory
from app.models.core import SysAuditLog
from app.models.finance import PurchaseRequest
from app.models.lab import Notification, StockBatch, StockUsage
from tests.conftest import TEST_JWT_SECRET, install_active_license, login_as, sign_license_payload


def _auth_headers(token: str, group_id: int | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if group_id is not None:
        headers["X-Group-Id"] = str(group_id)
    return headers


def test_s0_1_controlled_claim_source_length_no_double_count_and_member_scope(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    stu_id = test_env["ids"]["member_alpha_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # Add a second student to verify MEMBER pending-approval isolation
    r = client.post(
        f"/api/v1/groups/{g1}/members",
        json={
            "username": "stu_alpha_2",
            "realName": "赵同学",
            "password": "StuAlpha2#2026!",
            "roleCode": "MEMBER",
        },
        headers=_auth_headers(pi_tok, g1),
    )
    assert r.status_code == 200, r.text
    stu2_tok = login_as(client, "stu_alpha_2", "StuAlpha2#2026!")["accessToken"]

    # Create controlled reagent (hazardLevel=2) + batch
    mat_r = client.post(
        "/api/v1/materials",
        json={"name": "强酸试剂A", "baseUnit": "mL", "hazardLevel": 2, "safetyStock": 10},
        headers=_auth_headers(pi_tok, g1),
    )
    assert mat_r.status_code == 200, mat_r.text
    mat_id = mat_r.json()["data"]["id"]

    batch_r = client.post(
        "/api/v1/stock-batches",
        json={"materialId": mat_id, "initialQty": 100, "expireDate": "2028-12-31"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert batch_r.status_code == 200, batch_r.text
    batch_id = batch_r.json()["data"]["id"]

    # Both students submit controlled claims
    c1 = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": mat_id, "quantity": 10},
        headers={**_auth_headers(stu_tok, g1), "Idempotency-Key": "s0-1-claim-1"},
    )
    assert c1.status_code == 200, c1.text
    usage1_id = c1.json()["data"]["usageId"]

    c2 = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": mat_id, "quantity": 5},
        headers={**_auth_headers(stu2_tok, g1), "Idempotency-Key": "s0-1-claim-2"},
    )
    assert c2.status_code == 200, c2.text

    # MEMBER only sees their own pending controlled claims
    pending_stu1 = client.get("/api/v1/stock-usages/pending-approval", headers=_auth_headers(stu_tok, g1))
    assert pending_stu1.status_code == 200, pending_stu1.text
    assert len(pending_stu1.json()["data"]) == 1
    assert pending_stu1.json()["data"][0]["id"] == usage1_id

    # PI sees both
    pending_pi = client.get("/api/v1/stock-usages/pending-approval", headers=_auth_headers(pi_tok, g1))
    assert pending_pi.status_code == 200
    assert len(pending_pi.json()["data"]) == 2

    # PI approves stu_alpha's claim
    appr = client.post(f"/api/v1/stock-usages/{usage1_id}/approve", headers=_auth_headers(pi_tok, g1))
    assert appr.status_code == 200, appr.text

    # Verify DB: no double-counting, source <= 24 chars, batch deducted once
    sf = get_session_factory()
    with sf() as db:
        usages = db.scalars(
            select(StockUsage).where(StockUsage.group_id == g1, StockUsage.operator_id == stu_id)
        ).all()
        assert len(usages) == 1
        assert usages[0].usage_status == "DEDUCTED"
        assert usages[0].source == "CONTROLLED_CLAIM"
        assert len(usages[0].source) <= 24
        assert float(usages[0].quantity) == 10.0

        batch = db.get(StockBatch, batch_id)
        assert batch is not None
        assert float(batch.remaining_qty) == 90.0


def test_s0_2_preview_auth_no_bearer_bypass_urlsafe_b64_and_revocation(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # 1. Bearer header MUST NOT bypass preview-auth (blocks /preview/index SSRF/admin access)
    bypass = client.get(
        "/api/v1/files/preview-auth",
        headers={
            "Authorization": f"Bearer {stu_tok}",
            "X-Original-URI": "/preview/index",
        },
    )
    assert bypass.status_code == 401, bypass.text

    # 2. Upload file & verify urlsafe_b64encode preview-auth succeeds
    up = client.post(
        "/api/v1/files/upload",
        files={"file": ("report.pdf", b"%PDF-1.4 sample content", "application/pdf")},
        headers=_auth_headers(pi_tok, g1),
    )
    assert up.status_code == 200, up.text
    file_id = up.json()["data"]["id"]

    pt_r = client.get(f"/api/v1/files/{file_id}/preview-token", headers=_auth_headers(stu_tok, g1))
    assert pt_r.status_code == 200, pt_r.text
    preview_token = pt_r.json()["data"]["previewToken"]

    internal_base = test_env["settings"].BACKEND_INTERNAL_URL.rstrip("/")
    internal_url = f"{internal_base}/api/v1/files/{file_id}/download?token={preview_token}"
    b64_urlsafe = base64.urlsafe_b64encode(internal_url.encode("utf-8")).decode("ascii")
    auth_ok = client.get(
        "/api/v1/files/preview-auth",
        headers={"X-Original-URI": f"/preview/onlinePreview?url={quote(b64_urlsafe, safe='')}"},
    )
    assert auth_ok.status_code == 204, auth_ok.text

    # 3. Offboard stu_alpha -> existing preview_token MUST be revoked immediately
    stu_id = test_env["ids"]["member_alpha_id"]
    off = client.post(f"/api/v1/groups/{g1}/members/{stu_id}/offboard", headers=_auth_headers(pi_tok, g1))
    assert off.status_code == 200, off.text

    auth_revoked = client.get(
        "/api/v1/files/preview-auth",
        headers={"X-Original-URI": f"/preview/onlinePreview?url={quote(b64_urlsafe, safe='')}"},
    )
    assert auth_revoked.status_code in (401, 403), auth_revoked.text


def test_s1_1_logout_expired_refresh_and_case_insensitive_rate_limit(test_env):
    client = test_env["client"]
    redis_store = test_env["redis_store"]

    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # 1. Logout with an expired but validly-signed refresh token (type == "refresh")
    expired_jti = "expired-refresh-jti-s1-1"
    expired_refresh = jwt.encode(
        {
            "sub": str(test_env["ids"]["member_alpha_id"]),
            "uid": test_env["ids"]["member_alpha_id"],
            "jti": expired_jti,
            "type": "refresh",
            "tv": 1,
            "exp": int((datetime.now(timezone.utc) - timedelta(hours=1)).timestamp()),
        },
        TEST_JWT_SECRET,
        algorithm="HS256",
    )
    r = client.post("/api/v1/auth/logout", json={"refreshToken": expired_refresh}, headers=_auth_headers(stu_tok))
    assert r.status_code == 200, r.text
    assert redis_store.is_jti_revoked(expired_jti)

    # 2. Oversized refreshToken rejected with 422
    stu_tok2 = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]
    r_big = client.post("/api/v1/auth/logout", json={"refreshToken": "x" * 2100}, headers=_auth_headers(stu_tok2))
    assert r_big.status_code == 422

    # 3. Case-insensitive login rate limit
    variants = ["stu_alpha", "STU_ALPHA", "Stu_Alpha", "sTu_AlPhA", "stu_ALPHA", "STU_alpha"]
    limit = test_env["settings"].LOGIN_RATE_LIMIT_ATTEMPTS
    statuses = []
    for i in range(limit + 2):
        uname = variants[i % len(variants)]
        resp = client.post("/api/v1/auth/login", json={"username": uname, "password": "WrongPassword#1"})
        statuses.append(resp.status_code)
    assert 429 in statuses, f"Expected 429 rate limit across case variants, got {statuses}"


def test_s1_2_approval_role_isolation_notifications_and_handover_reject(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    g2 = test_env["ids"]["g2_id"]
    pi_id = test_env["ids"]["pi_alpha_id"]
    stu_id = test_env["ids"]["member_alpha_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # Add FINANCE_ADMIN in g1
    r = client.post(
        f"/api/v1/groups/{g1}/members",
        json={
            "username": "fin_alpha",
            "realName": "钱财务",
            "password": "FinAlpha#2026!",
            "roleCode": "FINANCE_ADMIN",
        },
        headers=_auth_headers(pi_tok, g1),
    )
    assert r.status_code == 200, r.text
    fin_tok = login_as(client, "fin_alpha", "FinAlpha#2026!")["accessToken"]

    # 1. Configuring LEAVE flow with FINANCE_ADMIN must be rejected (400)
    bad_flow = client.put(
        "/api/v1/approval-flows/LEAVE",
        json={"nodes": [{"stepNo": 1, "approverRole": "FINANCE_ADMIN"}]},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bad_flow.status_code == 400, bad_flow.text

    # 2. Student submits leave request; FINANCE_ADMIN cannot approve via /approvals/tasks
    lv = client.post(
        "/api/v1/leave-requests",
        json={
            "leaveType": "PERSONAL",
            "startTime": "2027-01-10T09:00:00",
            "endTime": "2027-01-11T18:00:00",
            "reason": "事假",
        },
        headers=_auth_headers(stu_tok, g1),
    )
    assert lv.status_code == 200, lv.text
    leave_id = lv.json()["data"]["id"]

    fin_appr = client.post(
        f"/api/v1/approvals/tasks/LEAVE-{leave_id}/approve",
        json={"reason": "越权审批"},
        headers=_auth_headers(fin_tok, g1),
    )
    assert fin_appr.status_code == 403, fin_appr.text

    # 3. Cross-group notification isolation
    sf = get_session_factory()
    with sf() as db:
        db.add(
            Notification(
                group_id=g2,
                user_id=pi_id,
                category="SYSTEM",
                title="Beta组机密通知",
                content="不应在Alpha组可见",
                is_read=0,
            )
        )
        db.commit()

    notifs_g1 = client.get("/api/v1/notifications", headers=_auth_headers(pi_tok, g1))
    assert notifs_g1.status_code == 200
    titles = [n["title"] for n in notifs_g1.json()["data"]]
    assert "Beta组机密通知" not in titles

    # 4. Project handover reject endpoint
    proj = client.post(
        "/api/v1/projects",
        json={"projectCode": "PRJ-HO-1", "name": "测试交接课题", "ownerId": stu_id},
        headers=_auth_headers(pi_tok, g1),
    )
    assert proj.status_code == 200, proj.text
    proj_id = proj.json()["data"]["id"]

    ho = client.post(
        f"/api/v1/projects/{proj_id}/handover",
        json={"toUserId": pi_id, "summary": "交接实验记录"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert ho.status_code == 200, ho.text
    ho_id = ho.json()["data"]["id"]

    rej = client.post(
        f"/api/v1/project-handovers/{ho_id}/reject",
        json={"reason": "交接材料不完整"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert rej.status_code == 200, rej.text
    assert rej.json()["data"]["status"] == "REJECTED"


def test_s1_3_block_blind_user_id_add_and_password_reset_group_audit(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    pi_alpha_id = test_env["ids"]["pi_alpha_id"]
    stu_alpha_id = test_env["ids"]["member_alpha_id"]
    pi_beta_id = test_env["ids"]["pi_beta_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    sa_tok = login_as(client, "superadmin", "SuperAdmin#2026!")["accessToken"]

    # 1. Raw userId blind add is blocked
    r1 = client.post(
        f"/api/v1/groups/{g1}/members",
        json={"userId": pi_beta_id, "roleCode": "MEMBER"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert r1.status_code == 400, r1.text

    # 2. Username with mismatched realName is blocked
    r2 = client.post(
        f"/api/v1/groups/{g1}/members",
        json={"username": "pi_beta", "realName": "假姓名", "roleCode": "MEMBER"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert r2.status_code == 400, r2.text

    # 3. Superadmin password reset logs group-scoped audit + notifies group PI
    rst = client.post(
        f"/api/v1/admin/users/{stu_alpha_id}/reset-password",
        json={"newPassword": "ResetStu#2026!"},
        headers=_auth_headers(sa_tok),
    )
    assert rst.status_code == 200, rst.text

    sf = get_session_factory()
    with sf() as db:
        audits = db.scalars(
            select(SysAuditLog).where(
                SysAuditLog.group_id == g1,
                SysAuditLog.action == "ADMIN_RESET_PASSWORD",
                SysAuditLog.resource_id == str(stu_alpha_id),
            )
        ).all()
        assert len(audits) >= 1

        sec_notifs = db.scalars(
            select(Notification).where(
                Notification.group_id == g1,
                Notification.user_id == pi_alpha_id,
                Notification.category == "SECURITY",
            )
        ).all()
        assert len(sec_notifs) >= 1


def test_s1_4_invoice_normalization_purchase_ceiling_and_reversal_refill(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    fund_r = client.post(
        "/api/v1/funds",
        json={"fundCode": "F-S1-4", "name": "测试经费", "sourceType": "VERTICAL", "totalAmount": 100000},
        headers=_auth_headers(pi_tok, g1),
    )
    assert fund_r.status_code == 200, fund_r.text
    fund_id = fund_r.json()["data"]["id"]

    bi_r = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund_id, "category": "材料费", "budgetAmount": 50000},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bi_r.status_code == 200, bi_r.text
    bi_id = bi_r.json()["data"]["id"]

    # 1. Invoice normalization dedup
    re1 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "NO. INV-2026 001", "amount": 500},
        headers=_auth_headers(stu_tok, g1),
    )
    assert re1.status_code == 200, re1.text

    re_dup = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "inv2026001", "amount": 500},
        headers=_auth_headers(stu_tok, g1),
    )
    assert re_dup.status_code in (400, 409), re_dup.text

    # 2. Purchase ceiling & 3-quote guard
    pr_r = client.post(
        "/api/v1/purchases",
        json={
            "budgetItemId": bi_id,
            "purchaseType": "CONSUMABLE",
            "estimatedAmount": 3000,
            "supplierName": "供应商A",
        },
        headers=_auth_headers(stu_tok, g1),
    )
    assert pr_r.status_code == 200, pr_r.text
    pr_id = pr_r.json()["data"]["id"]

    assert client.post(
        f"/api/v1/purchases/{pr_id}/approve", headers=_auth_headers(pi_tok, g1)
    ).status_code == 200

    # Transition with actualAmount > estimatedAmount (and >= 5000 without 3 quotes) blocked
    bad_tr = client.post(
        f"/api/v1/purchases/{pr_id}/status",
        json={"status": "ORDERED", "actualAmount": 5500},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bad_tr.status_code == 400, bad_tr.text

    # 3. Linked reimbursement exceeding estimated_amount blocked
    over_re = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pr_id, "invoiceNo": "INV-OVER-1", "amount": 3500},
        headers=_auth_headers(stu_tok, g1),
    )
    assert over_re.status_code == 400, over_re.text

    # 4. Linked reimbursement approval & reversal refill cap
    ok_re = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pr_id, "invoiceNo": "INV-LINK-1", "amount": 2000},
        headers=_auth_headers(stu_tok, g1),
    )
    assert ok_re.status_code == 200, ok_re.text
    ok_re_id = ok_re.json()["data"]["id"]

    assert client.post(
        f"/api/v1/reimbursements/{ok_re_id}/approve", headers=_auth_headers(pi_tok, g1)
    ).status_code == 200

    sf = get_session_factory()
    with sf() as db:
        pr = db.get(PurchaseRequest, pr_id)
        assert pr is not None
        assert float(pr.frozen_remaining) == 1000.0

    # Reverse 2000 -> frozen_remaining refills cleanly to 3000 (not exceeding estimated_amount)
    rev = client.post(
        f"/api/v1/reimbursements/{ok_re_id}/reverse",
        json={"reason": "财务退单"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert rev.status_code == 200, rev.text

    with sf() as db:
        pr = db.get(PurchaseRequest, pr_id)
        assert pr is not None
        assert float(pr.frozen_remaining) == 3000.0


def test_s1_5_group_enable_quota_and_license_module_prefix(test_env):
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    g2 = test_env["ids"]["g2_id"]

    sa_tok = login_as(client, "superadmin", "SuperAdmin#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # Upload license with maxGroups=2 and modules=["M1", "M5"] (M3 excluded)
    expire_at = (datetime.now(timezone.utc) + timedelta(days=365)).isoformat()
    payload = {
        "licenseId": "LIC-S1-5-QUOTA",
        "institutionName": "配额测试学院",
        "maxGroups": 2,
        "maxUsers": 100,
        "modules": ["M1", "M5"],
        "expireAt": expire_at,
        "hardwareFingerprint": {
            "dmiUuidHash": test_env["host_fp"]["dmiUuidHash"],
            "nicMacHash": test_env["host_fp"]["nicMacHash"],
            "diskUuidHash": test_env["host_fp"]["diskUuidHash"],
        },
    }
    doc = sign_license_payload(test_env["private_key"], payload)
    up = client.post("/api/v1/admin/license/upload", json=doc, headers=_auth_headers(sa_tok))
    assert up.status_code == 200, up.text

    # Disable g2 -> active groups = 1
    dis = client.post(f"/api/v1/admin/groups/{g2}/status", json={"status": 0}, headers=_auth_headers(sa_tok))
    assert dis.status_code == 200, dis.text

    # Create g3 -> active groups = 2 (reaches maxGroups)
    c3 = client.post(
        "/api/v1/admin/groups",
        json={"groupCode": "GRP-GAMMA", "name": "伽马课题组", "piUserId": test_env["ids"]["pi_beta_id"]},
        headers=_auth_headers(sa_tok),
    )
    assert c3.status_code == 200, c3.text

    # Re-enabling g2 MUST be blocked by maxGroups quota
    en = client.post(f"/api/v1/admin/groups/{g2}/status", json={"status": 1}, headers=_auth_headers(sa_tok))
    assert en.status_code in (400, 403), en.text

    # M3 is not in licensed modules -> POST /leave-requests MUST be blocked
    lv = client.post(
        "/api/v1/leave-requests",
        json={"leaveType": "PERSONAL", "startDate": "2027-02-01", "endDate": "2027-02-02", "reason": "测试"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert lv.status_code in (403, 423), lv.text

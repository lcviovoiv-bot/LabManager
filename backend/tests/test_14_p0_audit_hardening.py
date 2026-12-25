from __future__ import annotations

import base64
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select

from app.api.deps import get_license_service
from app.core.database import get_session_factory
from app.models.finance import BudgetLedger
from tests.conftest import install_active_license, login_as


# =========================================================================
# P0-1: Hardware fingerprint drift cannot bypass expiry or reset 7d grace
# =========================================================================
def test_p0_1_hardware_drift_cannot_bypass_expiry_or_reset_grace(test_env):
    install_active_license(test_env, days_valid=10)
    lic_service = get_license_service(test_env["settings"])
    fp_path = Path(test_env["settings"].HOST_FINGERPRINT_PATH)
    orig_fp = json.loads(fp_path.read_text(encoding="utf-8"))

    # 1. Drift 2 of 3 hardware factors while unexpired -> enters GRACE_PERIOD (read_only=False)
    drifted_fp = {
        "dmiUuidHash": "drifted_dmi_001",
        "nicMacHash": "drifted_nic_001",
        "diskUuidHash": orig_fp["diskUuidHash"],
    }
    fp_path.write_text(json.dumps(drifted_fp), encoding="utf-8")

    t0 = datetime.now(timezone.utc)
    with get_session_factory()() as db:
        s1 = lic_service.evaluate(db, now_utc=t0, force_refresh=True)
        assert s1.status == "GRACE_PERIOD"
        assert s1.read_only is False

    # 2. Briefly restore fingerprint at day 3 -> ACTIVE, but grace_started_at MUST NOT be cleared
    fp_path.write_text(json.dumps(orig_fp), encoding="utf-8")
    with get_session_factory()() as db:
        s2 = lic_service.evaluate(db, now_utc=t0 + timedelta(days=3), force_refresh=True)
        assert s2.status == "ACTIVE"
        assert s2.read_only is False

    # 3. Drift again at day 8 (past original 7-day grace window from t0) -> MUST be READ_ONLY!
    fp_path.write_text(json.dumps(drifted_fp), encoding="utf-8")
    with get_session_factory()() as db:
        s3 = lic_service.evaluate(db, now_utc=t0 + timedelta(days=8), force_refresh=True)
        assert s3.status == "READ_ONLY"
        assert s3.read_only is True

    # 4. After license expires (day 12), even drifted fingerprint MUST return READ_ONLY (never GRACE_PERIOD)
    with get_session_factory()() as db:
        s4 = lic_service.evaluate(db, now_utc=t0 + timedelta(days=12), force_refresh=True)
        assert s4.status == "READ_ONLY"
        assert s4.read_only is True


# =========================================================================
# P0-2: Split reimbursement partial unfreeze, reversal refill, CLOSED safe, manual refType=MANUAL
# =========================================================================
def test_p0_2_purchase_partial_unfreeze_reversal_refill_and_manual_ref_type(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # Create fund & budget item (2000.00)
    f = client.post(
        "/api/v1/funds",
        json={"fundCode": "F-P02-SPLIT", "name": "分批核销测试经费", "totalAmount": 2000},
        headers=pi_h,
    ).json()["data"]
    bi = client.post(
        "/api/v1/budget-items",
        json={"fundId": f["id"], "category": "材料费", "budgetAmount": 2000},
        headers=pi_h,
    ).json()["data"]
    bi_id = bi["id"]

    # Manual freeze trying to spoof refType="PURCHASE" MUST be forced to "MANUAL"
    mf = client.post(
        f"/api/v1/budget-items/{bi_id}/freeze",
        json={"amount": 100, "refType": "PURCHASE", "refId": 999, "remark": "尝试伪造"},
        headers=pi_h,
    )
    assert mf.status_code == 200
    with get_session_factory()() as db:
        led = db.execute(
            select(BudgetLedger).where(BudgetLedger.budget_item_id == bi_id).order_by(BudgetLedger.id.desc())
        ).scalars().first()
        assert led is not None and led.ref_type == "MANUAL"
    # Clean up manual freeze
    assert client.post(
        f"/api/v1/budget-items/{bi_id}/unfreeze",
        json={"amount": 100, "refType": "PURCHASE", "refId": 999, "remark": "清理"},
        headers=pi_h,
    ).status_code == 200

    # Create & approve purchase for 1000.00 -> frozen = 1000, frozenRemaining = 1000
    pr = client.post(
        "/api/v1/purchases",
        json={"budgetItemId": bi_id, "purchaseType": "CONSUMABLE", "estimatedAmount": 1000},
        headers=stu_h,
    ).json()["data"]
    pr_id = pr["id"]
    appr = client.post(f"/api/v1/purchases/{pr_id}/approve", headers=pi_h)
    assert appr.status_code == 200
    assert appr.json()["data"]["frozenRemaining"] == 1000.0

    # Split reimbursement #1: 300.00 -> releases ONLY 300.00 freeze (frozen=700, used=300)
    r1 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pr_id, "invoiceNo": "INV-P02-001", "amount": 300},
        headers=stu_h,
    ).json()["data"]
    assert client.post(f"/api/v1/reimbursements/{r1['id']}/approve", headers=pi_h).status_code == 200

    item_after_r1 = next(it for it in client.get("/api/v1/budget-items", headers=pi_h).json()["data"] if it["id"] == bi_id)
    assert item_after_r1["frozenAmount"] == 700.0
    assert item_after_r1["usedAmount"] == 300.0

    # Reverse r1 by 200.00 -> used drops to 100.0, frozen refills by 200.0 back to 900.0!
    rev = client.post(
        f"/api/v1/reimbursements/{r1['id']}/reverse",
        json={"reverseAmount": 200, "reason": "退票200"},
        headers=pi_h,
    )
    assert rev.status_code == 200
    item_after_rev = next(it for it in client.get("/api/v1/budget-items", headers=pi_h).json()["data"] if it["id"] == bi_id)
    assert item_after_rev["usedAmount"] == 100.0
    assert item_after_rev["frozenAmount"] == 900.0

    # Transition purchase through ORDERED -> ARRIVED -> ACCEPTED -> CLOSED -> releases remaining 900.00 ONCE, frozen == 0.0
    assert client.post(f"/api/v1/purchases/{pr_id}/status", json={"status": "ORDERED"}, headers=pi_h).status_code == 200
    assert client.post(f"/api/v1/purchases/{pr_id}/status", json={"status": "ARRIVED"}, headers=pi_h).status_code == 200
    assert client.post(f"/api/v1/purchases/{pr_id}/status", json={"status": "ACCEPTED"}, headers=pi_h).status_code == 200
    assert client.post(f"/api/v1/purchases/{pr_id}/status", json={"status": "CLOSED"}, headers=pi_h).status_code == 200

    item_closed = next(it for it in client.get("/api/v1/budget-items", headers=pi_h).json()["data"] if it["id"] == bi_id)
    assert item_closed["frozenAmount"] == 0.0
    assert item_closed["usedAmount"] == 100.0
    assert item_closed["availableAmount"] == 1900.0


# =========================================================================
# P0-3 & P0-4: Approval flow hardening (skipSelf, roles, RESERVATION/HANDOVER/STOCK_CLAIM)
# =========================================================================
def test_p0_3_and_p0_4_approval_flow_hardening_and_unified_workflows(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # 1. Configuring skipSelf=False is rejected (400)
    bad_skip = client.put(
        "/api/v1/approval-flows/PURCHASE",
        json={"flowName": "允许自审非法流", "nodes": [{"roleCodes": ["PI"], "skipSelf": False}]},
        headers=pi_h,
    )
    assert bad_skip.status_code == 400

    # 2. Configuring unprivileged MEMBER role is rejected (400)
    bad_role = client.put(
        "/api/v1/approval-flows/PURCHASE",
        json={"flowName": "普通成员审批流", "nodes": [{"roleCodes": ["MEMBER"], "skipSelf": True}]},
        headers=pi_h,
    )
    assert bad_role.status_code == 400

    # 3. RESERVATION wired to ApprovalService + reject endpoint works
    inst = client.post(
        "/api/v1/instruments",
        json={"assetCode": "INST-P03-01", "name": "透射电镜", "needApproval": True},
        headers=pi_h,
    ).json()["data"]
    st = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat()
    et = (datetime.now(timezone.utc) + timedelta(hours=4)).isoformat()
    resv = client.post(
        "/api/v1/reservations",
        json={"instrumentId": inst["id"], "startTime": st, "endTime": et},
        headers=stu_h,
    ).json()["data"]
    assert resv["status"] == "PENDING"
    rej = client.post(f"/api/v1/reservations/{resv['id']}/reject", json={"reason": "设备检修"}, headers=pi_h)
    assert rej.status_code == 200
    assert rej.json()["data"]["status"] == "REJECTED"

    # 4. STOCK_CLAIM wired to ApprovalService (controlled reagent claim -> reject -> 0 deducted)
    m_ctrl = client.post(
        "/api/v1/materials",
        json={"name": "浓硫酸（管控）", "baseUnit": "mL", "casNo": "7664-93-9", "hazardLevel": 2},
        headers=pi_h,
    ).json()["data"]
    client.post(
        "/api/v1/stock-batches",
        json={"materialId": m_ctrl["id"], "initialQty": 50, "expireDate": (date.today() + timedelta(days=90)).isoformat()},
        headers=pi_h,
    )
    claim_res = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": m_ctrl["id"], "quantity": 10},
        headers=stu_h,
    ).json()["data"]
    assert claim_res["status"] == "PENDING_APPROVAL"
    pending_claims = client.get("/api/v1/stock-usages/pending-approval", headers=pi_h).json()["data"]
    assert any(c["id"] == claim_res["usageId"] for c in pending_claims)
    rej_claim = client.post(
        f"/api/v1/stock-usages/{claim_res['usageId']}/reject",
        json={"reason": "未附实验方案"},
        headers=pi_h,
    )
    assert rej_claim.status_code == 200
    assert rej_claim.json()["data"]["status"] == "REJECTED"


# =========================================================================
# P0-5: /api/v1/files/preview-auth blocks unauthenticated & SSRF, allows valid preview token
# =========================================================================
def test_p0_5_preview_auth_blocks_ssrf_and_allows_valid_token(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # 1. Unauthenticated without X-Original-URI -> 401
    r_no_auth = client.get("/api/v1/files/preview-auth")
    assert r_no_auth.status_code == 401

    # 2. SSRF attempt targeting internal service (minio) -> 403
    ssrf_url = base64.b64encode(b"http://minio:9000/labmanager-files/secret.pdf").decode("ascii")
    r_ssrf = client.get(
        "/api/v1/files/preview-auth",
        headers={"X-Original-URI": f"/preview/onlinePreview?url={ssrf_url}"},
    )
    assert r_ssrf.status_code == 403

    # 3. Valid uploaded file preview token -> 204 No Content
    up = client.post(
        "/api/v1/files/upload",
        files={"file": ("protocol.txt", b"SOP content", "text/plain")},
        headers=pi_h,
    )
    assert up.status_code == 200
    file_id = up.json()["data"]["id"]

    pt = client.get(f"/api/v1/files/{file_id}/preview-token", headers=pi_h).json()["data"]
    r_ok = client.get(
        "/api/v1/files/preview-auth",
        headers={"X-Original-URI": pt["previewUrl"]},
    )
    assert r_ok.status_code == 204

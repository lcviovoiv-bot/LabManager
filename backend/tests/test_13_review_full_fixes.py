from __future__ import annotations

import io
import json
import zipfile
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path

from sqlalchemy import select, text

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.models.finance import BudgetItem, BudgetLedger, PurchaseRequest
from app.models.lab import StockBatch
from tests.conftest import install_active_license, login_as, sign_license_payload


def _auth(client, username: str, password: str, group_id: int) -> dict[str, str]:
    tok = login_as(client, username, password)["accessToken"]
    return {"Authorization": f"Bearer {tok}", "X-Group-Id": str(group_id)}


def _make_budget(client, pi_h: dict[str, str], code: str, total: float = 100000.0) -> tuple[int, int]:
    f = client.post(
        "/api/v1/funds",
        json={"fundCode": code, "name": f"经费{code}", "totalAmount": total},
        headers=pi_h,
    ).json()["data"]
    bi = client.post(
        "/api/v1/budget-items",
        json={"fundId": f["id"], "category": "材料费", "budgetAmount": total},
        headers=pi_h,
    ).json()["data"]
    return f["id"], bi["id"]


def _make_purchase_body(bi_id: int, amount: float = 6000.0) -> dict:
    quotes = []
    if amount >= 5000:
        quotes = [
            {"supplierName": "供应商甲", "quoteAmount": amount, "isSelected": True},
            {"supplierName": "供应商乙", "quoteAmount": amount + 100, "isSelected": False},
            {"supplierName": "供应商丙", "quoteAmount": amount + 200, "isSelected": False},
        ]
    return {
        "budgetItemId": bi_id,
        "purchaseType": "CONSUMABLE",
        "estimatedAmount": amount,
        "supplierName": "供应商甲",
        "quotes": quotes,
    }


# =========================================================================
# 1. Tenant bootstrap: super admin creates groups/users, quotas enforced, roles
# =========================================================================
def test_super_admin_bootstrap_and_license_quota(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    sa_h = {"Authorization": f"Bearer {login_as(client, 'superadmin', 'SuperAdmin#2026!')['accessToken']}"}

    assert client.get("/api/v1/admin/groups", headers=sa_h).status_code == 200
    # PI cannot call super admin endpoints
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", ids["g1_id"])
    assert client.get("/api/v1/admin/users", headers=pi_h).status_code == 403

    g3 = client.post(
        "/api/v1/admin/groups",
        json={
            "groupCode": "GRP-GAMMA",
            "name": "伽马课题组",
            "department": "材料学院",
            "piUsername": "pi_gamma",
            "piRealName": "赵导师",
            "piPassword": "PiGamma#2026!",
        },
        headers=sa_h,
    )
    assert g3.status_code == 200, g3.text
    g3_id = g3.json()["data"]["id"]

    # Duplicate group code -> 409; weak password -> 400
    assert client.post(
        "/api/v1/admin/groups",
        json={"groupCode": "GRP-GAMMA", "name": "重复编号", "piUserId": ids["pi_alpha_id"]},
        headers=sa_h,
    ).status_code == 409
    assert client.post(
        "/api/v1/admin/users",
        json={"username": "weak_user", "password": "1234567890", "realName": "弱口令"},
        headers=sa_h,
    ).status_code == 400

    u_new = client.post(
        "/api/v1/admin/users",
        json={"username": "fin_gamma", "password": "FinGamma#2026!", "realName": "钱财务"},
        headers=sa_h,
    )
    assert u_new.status_code == 200
    fin_uid = u_new.json()["data"]["id"]

    # New PI can log in and create members inside GRP-GAMMA
    pi_gamma_h = _auth(client, "pi_gamma", "PiGamma#2026!", g3_id)
    add_m = client.post(
        f"/api/v1/groups/{g3_id}/members",
        json={"username": "stu_gamma", "password": "StuGamma#2026!", "realName": "孙同学", "roleCode": "MEMBER"},
        headers=pi_gamma_h,
    )
    assert add_m.status_code == 200, add_m.text

    # Add fin_gamma to GRP-GAMMA as FINANCE_ADMIN by userId, then adjust role to GROUP_ADMIN
    add_fin = client.post(
        f"/api/v1/groups/{g3_id}/members",
        json={"userId": fin_uid, "roleCode": "FINANCE_ADMIN"},
        headers=pi_gamma_h,
    )
    assert add_fin.status_code == 200, add_fin.text
    chg = client.post(
        f"/api/v1/groups/{g3_id}/members/{fin_uid}/role",
        json={"roleCode": "GROUP_ADMIN"},
        headers=pi_gamma_h,
    )
    assert chg.status_code == 200, chg.text

    # License maxGroups quota enforcement
    payload = {
        "licenseId": "LIC-QUOTA-TINY",
        "institutionName": "配额测试",
        "maxGroups": 3,
        "maxUsers": 50,
        "expireAt": (datetime.now(timezone.utc) + timedelta(days=30)).isoformat(),
        "hardwareFingerprint": {
            "dmiUuidHash": test_env["host_fp"]["dmiUuidHash"],
            "nicMacHash": test_env["host_fp"]["nicMacHash"],
            "diskUuidHash": test_env["host_fp"]["diskUuidHash"],
        },
    }
    up = client.post("/api/v1/admin/license/upload", json=sign_license_payload(test_env["private_key"], payload), headers=sa_h)
    assert up.status_code == 200
    over_g = client.post(
        "/api/v1/admin/groups",
        json={"groupCode": "GRP-OVER", "name": "超额组", "piUserId": ids["pi_beta_id"]},
        headers=sa_h,
    )
    assert over_g.status_code in (400, 409), over_g.text
    assert "maxGroups" in over_g.text


# =========================================================================
# 2. Purchase anti-self-approve, concurrent approval single-freeze, multi-level flow & status machine
# =========================================================================
def test_purchase_approval_security_multilevel_and_lifecycle(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)

    # Add a GROUP_ADMIN so default flow (or custom multi-level) has extra approver
    add_ga = client.post(
        f"/api/v1/groups/{g1}/members",
        json={"username": "ga_alpha", "password": "GaAlpha#2026!", "realName": "陈助管", "roleCode": "GROUP_ADMIN"},
        headers=pi_h,
    )
    assert add_ga.status_code == 200

    _, bi_id = _make_budget(client, pi_h, "NSFC-2026-A", total=200000.0)

    # Configure 2-step approval flow for PURCHASE: GROUP_ADMIN step then PI step
    cfg = client.put(
        "/api/v1/approval-flows/PURCHASE",
        json={
            "flowName": "采购两级审批",
            "nodes": [
                {"roleCodes": ["GROUP_ADMIN"], "skipSelf": True},
                {"roleCodes": ["PI"], "skipSelf": True},
            ],
        },
        headers=pi_h,
    )
    assert cfg.status_code == 200, cfg.text

    # Student applies -> student cannot self-approve (403); PI cannot approve at step 1 (needs GROUP_ADMIN)
    p1 = client.post("/api/v1/purchases", json=_make_purchase_body(bi_id, 8000.0), headers=stu_h).json()["data"]
    p1_id = p1["id"]
    assert client.post(f"/api/v1/purchases/{p1_id}/approve", json={}, headers=stu_h).status_code == 403
    step_early = client.post(f"/api/v1/purchases/{p1_id}/approve", json={}, headers=pi_h)
    assert step_early.status_code in (403, 409), step_early.text

    ga_h = _auth(client, "ga_alpha", "GaAlpha#2026!", g1)
    s1 = client.post(f"/api/v1/purchases/{p1_id}/approve", json={}, headers=ga_h)
    assert s1.status_code == 200, s1.text
    assert s1.json()["data"]["status"] == "PENDING"  # still pending PI final step

    # Concurrent final approvals by 5 PI-role calls (or GA re-entry) -> strict CAS, freeze exactly once
    # First test self-approval block on a PI-created purchase:
    pi_self = client.post("/api/v1/purchases", json=_make_purchase_body(bi_id, 6500.0), headers=pi_h).json()["data"]
    assert client.post(f"/api/v1/purchases/{pi_self['id']}/approve", json={}, headers=pi_h).status_code == 403

    def _final():
        return client.post(f"/api/v1/purchases/{p1_id}/approve", json={}, headers=pi_h).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(lambda _: _final(), range(5)))
    assert codes.count(200) == 1, f"expected exactly one 200 final approval, got {codes}"

    sf = get_session_factory()
    with sf() as db:
        bi = db.get(BudgetItem, bi_id)
        freezes = db.execute(
            select(BudgetLedger).where(
                BudgetLedger.biz_type == "FREEZE",
                BudgetLedger.ref_type == "PURCHASE",
                BudgetLedger.ref_id == p1_id,
            )
        ).scalars().all()
        assert len(freezes) == 1
        assert float(bi.frozen_amount) == 8000.0

    # Reimbursement linked to PENDING purchase must be rejected (40901)
    pend_pr = client.post("/api/v1/purchases", json=_make_purchase_body(bi_id, 1000.0), headers=stu_h).json()["data"]
    r_pending = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pend_pr["id"], "invoiceNo": "INV-TEST-10001", "amount": 500.0},
        headers=stu_h,
    )
    assert r_pending.status_code == 409 and r_pending.json()["code"] == 40901

    # Reimbursement linked to APPROVED purchase consumes part of freeze, then CLOSED releases the remainder
    r1 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": p1_id, "invoiceNo": "INV-TEST-10002", "amount": 3000.0},
        headers=stu_h,
    )
    assert r1.status_code == 200, r1.text
    r1_id = r1.json()["data"]["id"]
    assert client.post(f"/api/v1/reimbursements/{r1_id}/approve", headers=pi_h).status_code == 200
    with sf() as db:
        bi = db.get(BudgetItem, bi_id)
        # Per test_07 contract: first linked reimbursement on an APPROVED purchase releases that purchase's
        # entire unreleased freeze pool (8000), leaving unrelated freezes untouched.
        assert float(bi.frozen_amount) == 0.0
        assert float(bi.used_amount) == 3000.0

    # A second reimbursement linked to the same purchase must NOT release freeze again (freeze_released CAS guard)
    r2 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": p1_id, "invoiceNo": "INV-TEST-10003", "amount": 500.0},
        headers=stu_h,
    )
    assert r2.status_code == 200, r2.text
    assert client.post(f"/api/v1/reimbursements/{r2.json()['data']['id']}/approve", headers=pi_h).status_code == 200
    with sf() as db:
        bi = db.get(BudgetItem, bi_id)
        assert float(bi.frozen_amount) == 0.0
        assert float(bi.used_amount) == 3500.0

    # Invalid transition APPROVED -> CLOSED is not allowed; must progress ORDERED -> ARRIVED -> ACCEPTED -> CLOSED
    assert client.post(f"/api/v1/purchases/{p1_id}/status", json={"status": "CLOSED"}, headers=pi_h).status_code == 409
    for st in ("ORDERED", "ARRIVED", "ACCEPTED"):
        r_st = client.post(f"/api/v1/purchases/{p1_id}/status", json={"status": st}, headers=pi_h)
        assert r_st.status_code == 200, r_st.text
    closed = client.post(
        f"/api/v1/purchases/{p1_id}/status",
        json={"status": "CLOSED", "actualAmount": 3000.0},
        headers=pi_h,
    )
    assert closed.status_code == 200, closed.text
    with sf() as db:
        bi = db.get(BudgetItem, bi_id)
        assert float(bi.frozen_amount) == 0.0

    # Reset PURCHASE flow back to single node for subsequent tests
    client.put(
        "/api/v1/approval-flows/PURCHASE",
        json={"flowName": "默认单级", "nodes": [{"roleCodes": ["PI"], "skipSelf": True}]},
        headers=pi_h,
    )


# =========================================================================
# 3. Permission matrix, manual unfreeze, member archive forbidden & manifest
# =========================================================================
def test_permission_matrix_unfreeze_and_archive_security(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)

    _, bi_id = _make_budget(client, pi_h, "FUND-PERM-01", total=10000.0)
    # Student lacks budget:manage permission -> 403
    assert client.post(
        f"/api/v1/budget-items/{bi_id}/freeze",
        json={"amount": 500.0, "refType": "PURCHASE", "refId": 1},
        headers=stu_h,
    ).status_code == 403
    # Unfreeze with non-existent refId 999 (manual freeze/unfreeze works via budget ledger)
    client.post(f"/api/v1/budget-items/{bi_id}/freeze", json={"amount": 500.0, "refType": "PURCHASE", "refId": 999}, headers=pi_h)
    un = client.post(
        f"/api/v1/budget-items/{bi_id}/unfreeze",
        json={"amount": 200.0, "refType": "PURCHASE", "refId": 999},
        headers=pi_h,
    )
    assert un.status_code == 200 and un.json()["data"]["frozenAmount"] == 300.0

    # Audit logs: PI can view, MEMBER cannot (audit:group_view is PI-only)
    assert client.get("/api/v1/audit-logs", headers=pi_h).status_code == 200
    assert client.get("/api/v1/audit-logs", headers=stu_h).status_code == 403

    # Upload a file so archive files/ directory is non-empty
    up = client.post(
        "/api/v1/files/upload",
        files={"file": ("readme_archive.txt", b"archive binary payload", "text/plain")},
        headers=pi_h,
    )
    assert up.status_code == 200

    # MEMBER cannot export full group archive; PI can with manifest.json + files/ + audit entry
    assert client.get("/api/v1/group/export-archive", headers=stu_h).status_code == 403
    z_resp = client.get("/api/v1/group/export-archive", headers=pi_h)
    assert z_resp.status_code == 200, z_resp.text
    with zipfile.ZipFile(io.BytesIO(z_resp.content)) as zf:
        names = zf.namelist()
        assert "manifest.json" in names
        assert "experiment_data.csv" in names
        assert any(n.startswith("files/") and n.endswith("readme_archive.txt") for n in names)
        manifest = json.loads(zf.read("manifest.json").decode("utf-8"))
        assert manifest  # non-empty manifest


# =========================================================================
# 4. Project experiment payload persistence, duplicate period protection & handover rules
# =========================================================================
def test_project_payload_period_uniqueness_and_handover_guard(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)

    proj = client.post(
        "/api/v1/projects",
        json={"projectCode": "PROJ-R13-1", "name": "审查修复课题", "sourceType": "SELF", "ownerId": ids["member_alpha_id"]},
        headers=pi_h,
    ).json()["data"]
    pid = proj["id"]

    ed = client.post(
        f"/api/v1/projects/{pid}/experiment-data",
        json={"batchLabel": "BATCH-R13", "payloadText": "Raman shift 1580 cm-1 raw table..."},
        headers=pi_h,
    )
    assert ed.status_code == 200
    assert ed.json()["data"]["payloadText"] == "Raman shift 1580 cm-1 raw table..."
    lst = client.get(f"/api/v1/projects/{pid}/experiment-data", headers=pi_h).json()["data"]
    assert len(lst) >= 1 and lst[0]["payloadText"] == "Raman shift 1580 cm-1 raw table..."

    # Normal consumable stock for report deductions
    m = client.post(
        "/api/v1/materials",
        json={"name": "滤膜R13", "baseUnit": "片", "safetyStock": 0, "hazardLevel": 0},
        headers=pi_h,
    ).json()["data"]
    client.post(
        "/api/v1/stock-batches",
        json={"materialId": m["id"], "initialQty": 100, "expireDate": (datetime.now() + timedelta(days=60)).date().isoformat()},
        headers=pi_h,
    )
    body = {
        "projectId": pid,
        "period": "2026-W52",
        "content": "本周完成表征",
        "usages": [{"materialId": m["id"], "quantity": 10}],
    }
    r_ok = client.post("/api/v1/progress-reports", json=body, headers=stu_h)
    assert r_ok.status_code == 200, r_ok.text
    r_dup = client.post("/api/v1/progress-reports", json=body, headers=stu_h)
    assert r_dup.status_code == 409 and r_dup.json()["code"] == 40901

    batches = client.get(f"/api/v1/stock-batches?materialId={m['id']}", headers=pi_h).json()["data"]
    assert batches[0]["remainingQty"] == 90.0  # not double-deducted!

    # Mentor reviews report
    rep_id = r_ok.json()["data"]["id"]
    rev = client.post(
        f"/api/v1/progress-reports/{rep_id}/review",
        json={"mentorComment": "数据扎实", "score": 92},
        headers=pi_h,
    )
    assert rev.status_code == 200

    # Handover: stu is owner of pid, initiates handover to pi_alpha; duplicate PENDING rejected; approve transfers owner
    ho = client.post(
        f"/api/v1/projects/{pid}/handover",
        json={"toUserId": ids["pi_alpha_id"], "checklist": {"keys": 1}},
        headers=stu_h,
    )
    assert ho.status_code == 200, ho.text
    ho_id = ho.json()["data"]["id"]
    dup_ho = client.post(
        f"/api/v1/projects/{pid}/handover",
        json={"toUserId": ids["pi_alpha_id"], "checklist": {}},
        headers=stu_h,
    )
    assert dup_ho.status_code == 409
    ap_ho = client.post(f"/api/v1/project-handovers/{ho_id}/approve", json={}, headers=pi_h)
    assert ap_ho.status_code == 200, ap_ho.text
    projs = client.get("/api/v1/projects", headers=pi_h).json()["data"]
    cur_proj = next(p for p in projs if p["id"] == pid)
    assert cur_proj["ownerId"] == ids["pi_alpha_id"]


# =========================================================================
# 5. Stock real QR label, batch list & expired status, reconcile modes & idempotent claim
# =========================================================================
def test_stock_qr_idempotency_and_reconcile_modes(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)
    today = datetime.now().date()

    m = client.post("/api/v1/materials", json={"name": "标准样品R13", "baseUnit": "g", "hazardLevel": 0}, headers=pi_h).json()["data"]
    b_exp = client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": m["id"],
            "initialQty": 50,
            "expireDate": (today - timedelta(days=3)).isoformat(),
            "inDate": (today - timedelta(days=10)).isoformat(),
            "batchCode": "QR-EXP-R13",
        },
        headers=pi_h,
    )
    assert b_exp.status_code == 200 and b_exp.json()["data"]["status"] == 3

    # inDate > expireDate -> 400
    assert client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": m["id"],
            "initialQty": 10,
            "expireDate": (today - timedelta(days=1)).isoformat(),
            "inDate": today.isoformat(),
        },
        headers=pi_h,
    ).status_code == 400

    b_ok = client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": m["id"],
            "initialQty": 20,
            "expireDate": (today + timedelta(days=30)).isoformat(),
            "batchCode": "QR-OK-R13",
        },
        headers=pi_h,
    ).json()["data"]
    svg = client.get(f"/api/v1/stock-batches/{b_ok['id']}/label.svg", headers=stu_h)
    assert svg.status_code == 200
    assert "image/svg+xml" in svg.headers["content-type"]
    assert "<path" in svg.text and "QR-OK-R13" in svg.text
    assert 'data-batch-code="QR-OK-R13"' in svg.text

    # Idempotent direct claim: 2 requests with same key -> stock deducted once
    h_idem = {**stu_h, "Idempotency-Key": "claim-unique-key-r13"}
    c1 = client.post("/api/v1/stock-usages/claim", json={"materialId": m["id"], "quantity": 5}, headers=h_idem)
    c2 = client.post("/api/v1/stock-usages/claim", json={"materialId": m["id"], "quantity": 5}, headers=h_idem)
    assert c1.status_code == 200 and c2.status_code == 200
    assert c2.json()["data"].get("idempotentReplay") is True
    batch_after = client.get(f"/api/v1/stock-batches?materialId={m['id']}", headers=pi_h).json()["data"]
    ok_row = next(b for b in batch_after if b["id"] == b_ok["id"])
    assert ok_row["remainingQty"] == 15.0

    # Trigger soft-block shortage 30 (only 15 available) -> PENDING_RECONCILE
    over = client.post("/api/v1/stock-usages/claim", json={"materialId": m["id"], "quantity": 30}, headers=stu_h)
    assert over.status_code == 200 and over.json()["data"]["status"] == "PENDING_RECONCILE"
    # Replenish 40 into stock, then reconcile with adjustStock=True to deduct 15 of remaining shortage
    client.post(
        "/api/v1/stock-batches",
        json={"materialId": m["id"], "initialQty": 40, "expireDate": (today + timedelta(days=60)).isoformat()},
        headers=pi_h,
    )
    pend = client.get("/api/v1/stock-usages/pending-reconcile", headers=pi_h).json()["data"]
    u_id = pend[0]["id"]
    rec = client.post(
        f"/api/v1/stock-usages/{u_id}/reconcile",
        json={"adjustStock": True, "mode": "DEDUCT_STOCK", "remark": "补货后补扣"},
        headers=pi_h,
    )
    assert rec.status_code == 200 and rec.json()["data"]["supplementDeductedQty"] == 15.0
    assert client.get("/api/v1/stock-usages/pending-reconcile", headers=pi_h).json()["data"] == []


# =========================================================================
# 6. Instrument naive timezone conversion, idempotent check-in & status maintenance
# =========================================================================
def test_instrument_timezone_checkin_and_maintenance(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)

    inst = client.post(
        "/api/v1/instruments",
        json={"assetCode": "HPLC-R13", "name": "液相色谱R13", "visibility": "GROUP", "needApproval": True, "maxHoursOnce": 4},
        headers=pi_h,
    ).json()["data"]

    # Naive datetime interpreted in Asia/Shanghai (+8h) -> stored UTC = naive - 8h
    local_start = (datetime.now() + timedelta(days=2)).replace(hour=14, minute=0, second=0, microsecond=0)
    # Ensure start is in future UTC regardless of current wall clock
    if local_start <= datetime.now():
        local_start += timedelta(days=1)
    r = client.post(
        "/api/v1/reservations",
        json={
            "instrumentId": inst["id"],
            "startTime": local_start.isoformat(),  # naive
            "endTime": (local_start + timedelta(hours=2)).isoformat(),
        },
        headers=stu_h,
    )
    assert r.status_code == 200, r.text
    resv_id = r.json()["data"]["id"]
    expected_utc = (local_start - timedelta(hours=8)).replace(tzinfo=timezone.utc)
    assert r.json()["data"]["startTime"].startswith(expected_utc.strftime("%Y-%m-%dT%H:%M"))

    # Manager booking own needApproval instrument auto-confirms (no self-approval deadlock)
    own_book_start = local_start + timedelta(hours=4)
    own_book = client.post(
        "/api/v1/reservations",
        json={
            "instrumentId": inst["id"],
            "startTime": own_book_start.isoformat(),
            "endTime": (own_book_start + timedelta(hours=1)).isoformat(),
        },
        headers=pi_h,
    )
    assert own_book.status_code == 200 and own_book.json()["data"]["status"] == "CONFIRMED"

    # Complete before check-in must 409
    assert client.post(f"/api/v1/reservations/{resv_id}/complete", headers=stu_h).status_code == 409

    assert client.post(f"/api/v1/reservations/{resv_id}/approve", headers=pi_h).status_code == 200
    ci1 = client.post(f"/api/v1/reservations/{resv_id}/check-in", headers=stu_h).json()["data"]["checkedInAt"]
    import time
    time.sleep(0.05)
    ci2 = client.post(f"/api/v1/reservations/{resv_id}/check-in", headers=stu_h).json()["data"]["checkedInAt"]
    assert ci1 == ci2  # not overwritten

    assert client.post(f"/api/v1/reservations/{resv_id}/complete", headers=stu_h).status_code == 200

    # Put instrument into MAINTENANCE -> new reservations rejected
    ms = client.post(f"/api/v1/instruments/{inst['id']}/status", json={"status": "MAINTENANCE"}, headers=pi_h)
    assert ms.status_code == 200 and ms.json()["data"]["status"] == "MAINTENANCE"
    t_next = local_start + timedelta(days=2)
    assert client.post(
        "/api/v1/reservations",
        json={"instrumentId": inst["id"], "startTime": t_next.isoformat(), "endTime": (t_next + timedelta(hours=1)).isoformat()},
        headers=stu_h,
    ).status_code == 409


# =========================================================================
# 7. File concurrent same-name upload, versions, rollback, recycle bin & audit
# =========================================================================
def test_file_concurrency_versions_recycle_and_audit(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)
    stu_h = _auth(client, "stu_alpha", "StuAlpha#2026!", g1)

    # Same-level duplicate folder name -> 409
    f1 = client.post("/api/v1/files/folders", json={"name": "并发测试目录R13"}, headers=pi_h)
    assert f1.status_code == 200
    assert client.post("/api/v1/files/folders", json={"name": "并发测试目录R13"}, headers=pi_h).status_code == 409

    # Concurrent uploads with distinct names or same root name -> all 200, same id, consecutive versions
    def _up(i: int):
        return client.post(
            "/api/v1/files/upload",
            files={"file": ("concurrent_spec.txt", f"content-version-{i}".encode(), "text/plain")},
            headers=pi_h,
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        resps = list(pool.map(_up, range(5)))
    assert all(r.status_code == 200 for r in resps), [r.text for r in resps if r.status_code != 200]
    ids_set = {r.json()["data"]["id"] for r in resps}
    vers = sorted(r.json()["data"]["currentVersion"] for r in resps)
    assert len(ids_set) == 1 and vers == [1, 2, 3, 4, 5]
    fid = ids_set.pop()

    # Root listing has exactly 1 file named concurrent_spec.txt with currentVersion 5
    listed = [x for x in client.get("/api/v1/files", headers=pi_h).json()["data"] if x["fileName"] == "concurrent_spec.txt"]
    assert len(listed) == 1 and listed[0]["currentVersion"] == 5

    # Version history, download version 2, restore version 2 -> creates version 6
    vlist = client.get(f"/api/v1/files/{fid}/versions", headers=stu_h).json()["data"]
    assert len(vlist) == 5
    dl_v2 = client.get(f"/api/v1/files/{fid}/versions/2/download", headers=stu_h)
    assert dl_v2.status_code == 200
    assert dl_v2.content in {f"content-version-{i}".encode() for i in range(5)}
    v2_bytes = dl_v2.content
    restored = client.post(f"/api/v1/files/{fid}/versions/2/restore", headers=stu_h)
    assert restored.status_code == 200 and restored.json()["data"]["currentVersion"] == 6
    assert client.get(f"/api/v1/files/{fid}/download", headers=stu_h).content == v2_bytes

    # Preview response carries inlinePreviewUrl; download writes audit log
    prev = client.get(f"/api/v1/files/{fid}/preview-token", headers=stu_h).json()["data"]
    assert "inlinePreviewUrl" in prev
    dl_tok = client.get(f"/api/v1/files/{fid}/download?token={prev['previewToken']}")
    assert dl_tok.status_code == 200
    logs = client.get("/api/v1/audit-logs?action=FILE_DOWNLOAD", headers=pi_h).json()["data"]
    assert any(l["resourceId"] == str(fid) for l in logs)

    # Soft delete -> removed from list, original name freed for new upload, restore blocked while name occupied
    stu_del = client.post(f"/api/v1/files/{fid}/delete", headers=stu_h)
    assert stu_del.status_code == 200  # stu uploaded restored version (uploadedBy=stu), so stu can delete
    assert all(x["id"] != fid for x in client.get("/api/v1/files", headers=pi_h).json()["data"])
    bin_list = client.get("/api/v1/files/recycle-bin", headers=pi_h).json()["data"]
    assert any(x["id"] == fid for x in bin_list)

    new_up = client.post(
        "/api/v1/files/upload",
        files={"file": ("concurrent_spec.txt", b"brand-new-file", "text/plain")},
        headers=pi_h,
    ).json()["data"]
    assert new_up["id"] != fid

    # Restore while name occupied -> 409; delete occupying file then restore succeeds
    assert client.post(f"/api/v1/files/{fid}/restore", headers=pi_h).status_code == 409
    assert client.post(f"/api/v1/files/{new_up['id']}/delete", headers=pi_h).status_code == 200
    re_ok = client.post(f"/api/v1/files/{fid}/restore", headers=pi_h)
    assert re_ok.status_code == 200 and re_ok.json()["data"]["fileName"] == "concurrent_spec.txt"


# =========================================================================
# 8. License hardening: invalid dates 400, module write scope 40302, validFrom NOT_YET_VALID, corrupt fp JSON
# =========================================================================
def test_license_hardening_modules_dates_and_fingerprint(test_env):
    client = test_env["client"]
    ids = test_env["ids"]
    sa_h = {"Authorization": f"Bearer {login_as(client, 'superadmin', 'SuperAdmin#2026!')['accessToken']}"}
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", ids["g1_id"])
    base_fp = {
        "dmiUuidHash": test_env["host_fp"]["dmiUuidHash"],
        "nicMacHash": test_env["host_fp"]["nicMacHash"],
        "diskUuidHash": test_env["host_fp"]["diskUuidHash"],
    }

    # Invalid expireAt -> 400 not 500
    bad_date = {
        "licenseId": "LIC-BAD-DATE",
        "institutionName": "测试",
        "maxGroups": 10,
        "maxUsers": 100,
        "expireAt": "not-a-date",
        "hardwareFingerprint": base_fp,
    }
    r_bad = client.post("/api/v1/admin/license/upload", json=sign_license_payload(test_env["private_key"], bad_date), headers=sa_h)
    assert r_bad.status_code == 400

    # validFrom > expireAt -> 400
    inv_range = dict(bad_date, expireAt=(datetime.now(timezone.utc) + timedelta(days=30)).isoformat(), validFrom="2099-01-01")
    assert client.post("/api/v1/admin/license/upload", json=sign_license_payload(test_env["private_key"], inv_range), headers=sa_h).status_code == 400

    # Future validFrom -> status NOT_YET_VALID and read_only
    future_lic = {
        "licenseId": "LIC-FUTURE",
        "institutionName": "未来授权",
        "maxGroups": 10,
        "maxUsers": 100,
        "validFrom": (datetime.now(timezone.utc) + timedelta(days=10)).date().isoformat(),
        "expireAt": (datetime.now(timezone.utc) + timedelta(days=100)).isoformat(),
        "hardwareFingerprint": base_fp,
    }
    r_fut = client.post("/api/v1/admin/license/upload", json=sign_license_payload(test_env["private_key"], future_lic), headers=sa_h)
    assert r_fut.status_code == 200, r_fut.text
    st_fut = client.get("/api/v1/admin/license/status", headers=pi_h).json()["data"]
    assert st_fut["status"] == "NOT_YET_VALID" and st_fut["readOnly"] is True

    # Module restriction: modules=["M5"] allows reimbursement write but blocks purchase write with 40302
    mod_lic = dict(
        future_lic,
        licenseId="LIC-MOD-M5",
        validFrom=(datetime.now(timezone.utc) - timedelta(days=1)).date().isoformat(),
        modules=["M5"],
    )
    assert client.post("/api/v1/admin/license/upload", json=sign_license_payload(test_env["private_key"], mod_lic), headers=sa_h).status_code == 200
    blocked = client.post(
        "/api/v1/materials",
        json={"name": "被模块限制拦截的耗材", "baseUnit": "瓶"},
        headers=pi_h,
    )
    assert blocked.status_code == 403 and blocked.json()["code"] == 40302, blocked.text

    # Restore full license & verify corrupt fingerprint file does not cause 500 on status read
    install_active_license(test_env)
    from app.api.deps import get_license_service

    fp_path = Path(get_settings().HOST_FINGERPRINT_PATH)
    original_fp_text = fp_path.read_text(encoding="utf-8")
    try:
        fp_path.write_text("{corrupted-json", encoding="utf-8")
        get_license_service().invalidate_cache()
        st_resp = client.get("/api/v1/admin/license/status", headers=pi_h)
        assert st_resp.status_code == 200
        assert st_resp.json()["data"]["status"] in ("GRACE_PERIOD", "READ_ONLY", "DRIFT_READONLY")
    finally:
        fp_path.write_text(original_fp_text, encoding="utf-8")
        get_license_service().invalidate_cache()


# =========================================================================
# 9. Auth hardening: logout with expired refresh token revokes access token; change-password & leave flow; bad task id 400
# =========================================================================
def test_auth_logout_change_password_leave_and_task_id(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]
    g1 = ids["g1_id"]
    pi_h = _auth(client, "pi_alpha", "PiAlpha#2026!", g1)

    # Bad task suffix returns 400 not 500
    r_bad_task = client.post("/api/v1/approvals/tasks/REIMB-abc/approve", json={}, headers=pi_h)
    assert r_bad_task.status_code == 400, r_bad_task.text

    # Logout with garbage/expired refreshToken still succeeds and invalidates access token
    tok_data = login_as(client, "stu_alpha", "StuAlpha#2026!")
    stu_at = tok_data["accessToken"]
    stu_rt = tok_data["refreshToken"]
    h_stu = {"Authorization": f"Bearer {stu_at}", "X-Group-Id": str(g1)}
    assert client.get("/api/v1/auth/me", headers=h_stu).status_code == 200
    out = client.post("/api/v1/auth/logout", json={"refreshToken": "garbage.invalid.token"}, headers=h_stu)
    assert out.status_code == 200, out.text
    assert client.get("/api/v1/auth/me", headers=h_stu).status_code == 401
    # Relogin works
    tok_data = login_as(client, "stu_alpha", "StuAlpha#2026!")
    h_stu = {"Authorization": f"Bearer {tok_data['accessToken']}", "X-Group-Id": str(g1)}

    # Leave request & approval flow
    lv = client.post(
        "/api/v1/leave-requests",
        json={
            "leaveType": "PERSONAL",
            "startTime": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat(),
            "endTime": (datetime.now(timezone.utc) + timedelta(days=2)).isoformat(),
            "reason": "家中有事请假两天",
        },
        headers=h_stu,
    )
    assert lv.status_code == 200, lv.text
    lv_id = lv.json()["data"]["id"]
    ap = client.post(f"/api/v1/leave-requests/{lv_id}/approve", json={"reason": "同意"}, headers=pi_h)
    assert ap.status_code == 200, ap.text

    # Notifications exist and can be marked read-all
    notifs = client.get("/api/v1/notifications", headers=h_stu)
    assert notifs.status_code == 200
    assert client.post("/api/v1/notifications/read-all", headers=h_stu).status_code == 200

    # Change password revokes previous access token; old password login fails; restore password
    old_pw = "StuAlpha#2026!"
    new_pw = "StuAlpha#Changed99"
    cp = client.post("/api/v1/auth/change-password", json={"oldPassword": old_pw, "newPassword": new_pw}, headers=h_stu)
    assert cp.status_code == 200, cp.text
    # The response issues new token pair; the old access token must now be rejected
    assert client.get("/api/v1/auth/me", headers=h_stu).status_code == 401
    new_data = cp.json()["data"]
    h_stu_new = {"Authorization": f"Bearer {new_data['accessToken']}", "X-Group-Id": str(g1)}
    assert client.get("/api/v1/auth/me", headers=h_stu_new).status_code == 200
    assert client.post("/api/v1/auth/login", json={"username": "stu_alpha", "password": old_pw}).status_code in (400, 401)
    # Restore original password for other tests
    restore_cp = client.post(
        "/api/v1/auth/change-password",
        json={"oldPassword": new_pw, "newPassword": old_pw},
        headers=h_stu_new,
    )
    assert restore_cp.status_code == 200

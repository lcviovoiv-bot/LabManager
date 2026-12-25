from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta, timezone

from sqlalchemy import select, text

from app.core.database import get_session_factory
from app.models.lab import Notification, Reservation, StockBatch
from tests.conftest import install_active_license, login_as


# =========================================================================
# Slice 2 Hardening Regression: concurrent double-approve & export RBAC
# =========================================================================
def test_slice2_concurrent_double_approve_deducts_budget_only_once_and_export_rbac(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # Member cannot export shadow financial ledger CSV (403)
    exp_forbidden = client.get("/api/v1/reimbursements/reconcile-export", headers=stu_h)
    assert exp_forbidden.status_code == 403
    assert exp_forbidden.json()["code"] == 40301

    # Setup fund + budget item (1000.00) + student submits 300.00 reimbursement
    f = client.post(
        "/api/v1/funds",
        json={"fundCode": "F-CONC-APPR", "name": "并发审批测试经费", "totalAmount": 1000},
        headers=pi_h,
    )
    assert f.status_code == 200
    bi = client.post(
        "/api/v1/budget-items",
        json={"fundId": f.json()["data"]["id"], "category": "测试费", "budgetAmount": 1000},
        headers=pi_h,
    )
    assert bi.status_code == 200
    bi_id = bi.json()["data"]["id"]

    reimb = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "26432000000009998888", "amount": 300},
        headers=stu_h,
    )
    assert reimb.status_code == 200
    reimb_id = reimb.json()["data"]["id"]

    # Fire 4 concurrent approve requests for the SAME reimbursement -> strictly 1 succeeds
    def _approve():
        return client.post(f"/api/v1/reimbursements/{reimb_id}/approve", headers=pi_h).status_code

    with ThreadPoolExecutor(max_workers=4) as pool:
        statuses = list(pool.map(lambda _: _approve(), range(4)))
    assert statuses.count(200) == 1
    assert statuses.count(409) == 3

    # Budget must be deducted ONCE (used == 300.00, available == 700.00)
    items = client.get("/api/v1/budget-items", headers=pi_h).json()["data"]
    target = next(it for it in items if it["id"] == bi_id)
    assert target["usedAmount"] == 300.0
    assert target["availableAmount"] == 700.0


# =========================================================================
# Slice 3-1: FEFO Cross-Batch Deduction, Soft-Block vs Controlled Hard-Block
# =========================================================================
def test_slice3_fefo_cross_batch_soft_block_and_controlled_hard_block(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # 1. Invalid CAS check digit is rejected
    bad_cas = client.post(
        "/api/v1/materials",
        json={"name": "无水乙醇", "baseUnit": "mL", "casNo": "64-17-6"},
        headers=pi_h,
    )
    assert bad_cas.status_code == 400

    # 2. Normal consumable (hazardLevel=0, valid CAS 64-17-5)
    m_norm = client.post(
        "/api/v1/materials",
        json={"name": "无水乙醇", "baseUnit": "mL", "casNo": "64-17-5", "safetyStock": 500, "hazardLevel": 0},
        headers=pi_h,
    )
    assert m_norm.status_code == 200
    norm_id = m_norm.json()["data"]["id"]

    today = date.today()
    # Expired batch (must be skipped by FEFO)
    b_exp = client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": norm_id,
            "initialQty": 200,
            "expireDate": (today - timedelta(days=5)).isoformat(),
            "batchCode": "ETH-EXPIRED",
        },
        headers=pi_h,
    )
    assert b_exp.status_code == 200

    # Earlier expiring batch (100 mL) and later expiring batch (150 mL)
    b1 = client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": norm_id,
            "initialQty": 100,
            "expireDate": (today + timedelta(days=30)).isoformat(),
            "batchCode": "ETH-SOON",
            "location": "A柜-1层",
        },
        headers=pi_h,
    ).json()["data"]
    b2 = client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": norm_id,
            "initialQty": 150,
            "expireDate": (today + timedelta(days=180)).isoformat(),
            "batchCode": "ETH-LATER",
        },
        headers=pi_h,
    ).json()["data"]

    # SVG label generation works
    svg_resp = client.get(f"/api/v1/stock-batches/{b1['id']}/label.svg", headers=stu_h)
    assert svg_resp.status_code == 200
    assert "image/svg+xml" in svg_resp.headers["content-type"]
    assert "ETH-SOON" in svg_resp.text

    # FEFO cross-batch deduction: request 140 mL -> 100 from b1 (status=2), 40 from b2 (remain=110)
    c1 = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": norm_id, "quantity": 140},
        headers=stu_h,
    )
    assert c1.status_code == 200
    d1 = c1.json()["data"]
    assert d1["status"] == "DEDUCTED"
    assert d1["batches"][0]["batchCode"] == "ETH-SOON" and d1["batches"][0]["taken"] == 100.0
    assert d1["batches"][1]["batchCode"] == "ETH-LATER" and d1["batches"][1]["taken"] == 40.0

    # Normal consumable shortage -> soft-block (110 deducted, 90 PENDING_RECONCILE + PI notified)
    c2 = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": norm_id, "quantity": 200},
        headers=stu_h,
    )
    assert c2.status_code == 200
    d2 = c2.json()["data"]
    assert d2["status"] == "PENDING_RECONCILE"
    assert d2["deducted"] == 110.0
    assert d2["shortage"] == 90.0

    pending_list = client.get("/api/v1/stock-usages/pending-reconcile", headers=pi_h).json()["data"]
    assert len(pending_list) == 1 and pending_list[0]["shortageQty"] == 90.0

    with get_session_factory()() as db:
        notifs = db.execute(select(Notification).where(Notification.group_id == ids["g1_id"])).scalars().all()
        assert len(notifs) >= 1

    # 3. Controlled reagent (hazardLevel=2) -> hard-block when insufficient + concurrent safety
    m_ctrl = client.post(
        "/api/v1/materials",
        json={"name": "浓硝酸（管控）", "baseUnit": "mL", "casNo": "7697-37-2", "hazardLevel": 2},
        headers=pi_h,
    ).json()["data"]
    client.post(
        "/api/v1/stock-batches",
        json={
            "materialId": m_ctrl["id"],
            "initialQty": 100,
            "expireDate": (today + timedelta(days=90)).isoformat(),
            "batchCode": "HNO3-01",
        },
        headers=pi_h,
    )

    # Hard block when requesting > 100
    too_much = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": m_ctrl["id"], "quantity": 120},
        headers=stu_h,
    )
    assert too_much.status_code == 409
    assert too_much.json()["code"] == 40902

    # P0-4: Controlled reagent direct claim enters PENDING_APPROVAL (0 deducted until approved)
    claim_ids = []
    for _ in range(5):
        c_req = client.post(
            "/api/v1/stock-usages/claim",
            json={"materialId": m_ctrl["id"], "quantity": 40},
            headers=stu_h,
        )
        assert c_req.status_code == 200
        cdata = c_req.json()["data"]
        assert cdata["status"] == "PENDING_APPROVAL"
        assert cdata["deducted"] == 0.0
        claim_ids.append(cdata["usageId"])

    # Stock is still untouched (100.0) before PI approval
    with get_session_factory()() as db:
        b = db.execute(select(StockBatch).where(StockBatch.batch_code == "HNO3-01")).scalar_one()
        assert float(b.remaining_qty) == 100.0

    # Concurrent stress on approval: 5 threads approving 40 mL each from 100 mL -> strictly 2 succeed (80 mL), 3 blocked (409)
    def _approve_ctrl(uid: int):
        return client.post(f"/api/v1/stock-usages/{uid}/approve", headers=pi_h).status_code

    with ThreadPoolExecutor(max_workers=5) as pool:
        codes = list(pool.map(_approve_ctrl, claim_ids))
    assert codes.count(200) == 2
    assert codes.count(409) == 3

    with get_session_factory()() as db:
        b = db.execute(select(StockBatch).where(StockBatch.batch_code == "HNO3-01")).scalar_one()
        assert float(b.remaining_qty) == 20.0


# =========================================================================
# Slice 3-2: Project + Progress Report FEFO + Handover + Offboard 4-Item Gate
# =========================================================================
def test_slice3_project_progress_report_handover_and_offboard_4item_checklist(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = {"Authorization": f"Bearer {pi['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_h = {"Authorization": f"Bearer {stu['accessToken']}", "X-Group-Id": str(ids["g1_id"])}

    # Cross-group user cannot be assigned as project owner
    bad_owner = client.post(
        "/api/v1/projects",
        json={"projectCode": "P-BAD", "name": "非法跨组课题", "ownerId": ids["pi_beta_id"]},
        headers=pi_h,
    )
    assert bad_owner.status_code == 400

    # Create active project owned by stu_alpha
    proj = client.post(
        "/api/v1/projects",
        json={"projectCode": "P-2026-01", "name": "钙钛矿光电催化", "ownerId": ids["member_alpha_id"]},
        headers=pi_h,
    ).json()["data"]
    proj_id = proj["id"]

    # Lock experiment data with SHA-256
    exp = client.post(
        f"/api/v1/projects/{proj_id}/experiment-data",
        json={"batchLabel": "RUN-01", "payloadText": "XRD peak 2theta=14.1 deg"},
        headers=stu_h,
    )
    assert exp.status_code == 200
    assert exp.json()["data"]["contentHash"].startswith("sha256:")

    # Create normal consumable + controlled reagent for progress report test
    norm_id = client.post(
        "/api/v1/materials",
        json={"name": "离心管", "baseUnit": "支", "hazardLevel": 0},
        headers=pi_h,
    ).json()["data"]["id"]
    ctrl_id = client.post(
        "/api/v1/materials",
        json={"name": "丙酮（管控）", "baseUnit": "mL", "hazardLevel": 2},
        headers=pi_h,
    ).json()["data"]["id"]
    client.post(
        "/api/v1/stock-batches",
        json={"materialId": norm_id, "initialQty": 50, "expireDate": (date.today() + timedelta(days=60)).isoformat()},
        headers=pi_h,
    )

    # Progress report with controlled reagent MUST be rejected (400)
    bad_pr = client.post(
        "/api/v1/progress-reports",
        json={
            "projectId": proj_id,
            "period": "2026-W51",
            "content": "完成第一轮合成",
            "usages": [{"materialId": ctrl_id, "quantity": 10}],
        },
        headers=stu_h,
    )
    assert bad_pr.status_code == 400

    # Progress report with normal consumable triggers FEFO deduction
    ok_pr = client.post(
        "/api/v1/progress-reports",
        json={
            "projectId": proj_id,
            "period": "2026-W51",
            "content": "完成第一轮合成",
            "usages": [{"materialId": norm_id, "quantity": 15}],
        },
        headers=stu_h,
    )
    assert ok_pr.status_code == 200
    assert ok_pr.json()["data"]["stockDeduction"][0]["deducted"] == 15.0

    # Also add an active instrument reservation for stu_alpha to verify multi-blocker offboard gate
    with get_session_factory()() as db:
        db.execute(
            text(
                "INSERT INTO instrument (group_id, asset_code, name, manager_id, status) "
                "VALUES (:gid, 'INST-OFFBOARD-01', 'XRD', :mid, 'AVAILABLE')"
            ),
            {"gid": ids["g1_id"], "mid": ids["pi_alpha_id"]},
        )
        inst_id = db.execute(
            text("SELECT id FROM instrument WHERE group_id = :gid AND asset_code = 'INST-OFFBOARD-01'"),
            {"gid": ids["g1_id"]},
        ).scalar_one()
        resv = Reservation(
            group_id=ids["g1_id"],
            instrument_id=inst_id,
            user_id=ids["member_alpha_id"],
            start_time=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=1),
            end_time=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(hours=2),
            status="CONFIRMED",
        )
        db.add(resv)
        db.commit()
        resv_id = resv.id

    # Offboard checklist shows 2 blockers: activeProjects(1) and activeReservations(1)
    chk = client.get(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard-checklist",
        headers=pi_h,
    )
    assert chk.status_code == 200
    assert chk.json()["data"]["canOffboard"] is False
    items_by_key = {it["key"]: it for it in chk.json()["data"]["items"]}
    assert items_by_key["activeProjects"]["blockingCount"] == 1
    assert items_by_key["activeReservations"]["blockingCount"] == 1

    # Offboard attempt MUST be blocked with 409 / 40903
    blocked = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard",
        headers=pi_h,
    )
    assert blocked.status_code == 409
    assert blocked.json()["code"] == 40903

    # Clear blocker 1: stu_alpha hands over project to pi_alpha, pi_alpha approves
    ho = client.post(
        f"/api/v1/projects/{proj_id}/handover",
        json={"toUserId": ids["pi_alpha_id"]},
        headers=stu_h,
    ).json()["data"]
    ho_appr = client.post(f"/api/v1/project-handovers/{ho['id']}/approve", headers=pi_h)
    assert ho_appr.status_code == 200
    assert ho_appr.json()["data"]["newOwnerId"] == ids["pi_alpha_id"]

    # Clear blocker 2: complete reservation
    with get_session_factory()() as db:
        r_obj = db.get(Reservation, resv_id)
        r_obj.status = "COMPLETED"
        db.commit()

    # Now checklist passes -> offboard succeeds & kicks out stu_alpha's JWT immediately!
    chk2 = client.get(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard-checklist",
        headers=pi_h,
    )
    assert chk2.json()["data"]["canOffboard"] is True

    off = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard",
        headers=pi_h,
    )
    assert off.status_code == 200

    # Old student JWT is instantly rejected with 401
    kicked = client.get("/api/v1/projects", headers=stu_h)
    assert kicked.status_code == 401

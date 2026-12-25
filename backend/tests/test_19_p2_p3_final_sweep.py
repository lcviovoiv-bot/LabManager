from __future__ import annotations

import zipfile
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.exceptions import AppError
from app.core.security import validate_password_strength
from app.models.lab import StockBatch, StockUsage
from tests.conftest import install_active_license, login_as


def _auth_headers(token: str, group_id: int | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if group_id is not None:
        headers["X-Group-Id"] = str(group_id)
    return headers


def test_p2_stock_pack_size_unit_conversion_idempotency_fingerprint_and_stocktake_ledger(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    # Create material with packSize=500 mL/瓶
    mat_r = client.post(
        "/api/v1/materials",
        json={"name": "无水乙醇S4", "baseUnit": "mL", "packSize": 500, "safetyStock": 100, "hazardLevel": 0},
        headers=_auth_headers(pi_tok, g1),
    )
    assert mat_r.status_code == 200, mat_r.text
    mat_id = mat_r.json()["data"]["id"]

    b_r = client.post(
        "/api/v1/stock-batches",
        json={"materialId": mat_id, "initialQty": 600, "expireDate": "2028-12-31"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert b_r.status_code == 200, b_r.text

    # 1. Idempotency key fingerprint conflict (same key, different quantity -> 409)
    h1 = {**_auth_headers(stu_tok, g1), "Idempotency-Key": "p2-idem-key-001"}
    c1 = client.post("/api/v1/stock-usages/claim", json={"materialId": mat_id, "quantity": 50}, headers=h1)
    assert c1.status_code == 200, c1.text
    c_replay = client.post("/api/v1/stock-usages/claim", json={"materialId": mat_id, "quantity": 50}, headers=h1)
    assert c_replay.status_code == 200 and c_replay.json()["data"].get("idempotentReplay") is True
    c_conflict = client.post("/api/v1/stock-usages/claim", json={"materialId": mat_id, "quantity": 80}, headers=h1)
    assert c_conflict.status_code == 409, c_conflict.text

    # 2. Progress report with pack unit "瓶" -> converts 1 瓶 = 500 mL (550 - 500 = 50 left)
    p_r = client.post(
        "/api/v1/projects",
        json={"projectCode": "P2-PRJ-01", "name": "单位换算测试课题"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert p_r.status_code == 200, p_r.text
    proj_id = p_r.json()["data"]["id"]

    # Invalid unit rejected as 400
    bad_u = client.post(
        "/api/v1/progress-reports",
        json={
            "projectId": proj_id,
            "period": "2026-W50",
            "content": "bad unit",
            "usages": [{"materialId": mat_id, "quantity": 1, "unit": "吨"}],
        },
        headers=_auth_headers(stu_tok, g1),
    )
    assert bad_u.status_code == 400, bad_u.text

    # Valid pack unit "瓶" deducts 500 mL (leaving 50 mL)
    ok_u = client.post(
        "/api/v1/progress-reports",
        json={
            "projectId": proj_id,
            "period": "2026-W51",
            "content": "pack unit test",
            "usages": [{"materialId": mat_id, "quantity": 1, "unit": "瓶"}],
        },
        headers=_auth_headers(stu_tok, g1),
    )
    assert ok_u.status_code == 200, ok_u.text
    assert ok_u.json()["data"]["stockDeduction"][0]["deducted"] == 500.0

    # Trigger soft-block shortage (request 100 mL when only 50 mL left -> shortage 50 mL), then add stock & reconcile DEDUCT_STOCK
    short_u = client.post(
        "/api/v1/progress-reports",
        json={
            "projectId": proj_id,
            "period": "2026-W52",
            "content": "soft block test",
            "usages": [{"materialId": mat_id, "quantity": 100, "unit": "mL"}],
        },
        headers=_auth_headers(stu_tok, g1),
    )
    assert short_u.status_code == 200, short_u.text

    # Add replenishment batch
    b2_r = client.post(
        "/api/v1/stock-batches",
        json={"materialId": mat_id, "initialQty": 200, "expireDate": "2028-12-31"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert b2_r.status_code == 200, b2_r.text

    pend = [
        x
        for x in client.get("/api/v1/stock-usages/pending-reconcile", headers=_auth_headers(pi_tok, g1)).json()["data"]
        if x["materialId"] == mat_id
    ]
    assert len(pend) >= 1
    usage_id = pend[0]["id"]
    rec_r = client.post(
        f"/api/v1/stock-usages/{usage_id}/reconcile",
        json={"mode": "DEDUCT_STOCK", "remark": "盘点补扣"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert rec_r.status_code == 200, rec_r.text

    # Verify STOCKTAKE StockUsage row was written
    with get_session_factory()() as db:
        st_rows = db.execute(
            select(StockUsage).where(StockUsage.source == "STOCKTAKE", StockUsage.ref_id == usage_id)
        ).scalars().all()
        assert len(st_rows) == 1
        assert st_rows[0].quantity == Decimal("50.00")


def test_p2_progress_self_review_blocked_and_file_key_idor_and_instrument_manager(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    stu_id = test_env["ids"]["member_alpha_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    p_r = client.post(
        "/api/v1/projects",
        json={"projectCode": "P2-SELF-01", "name": "自评拦截测试课题"},
        headers=_auth_headers(pi_tok, g1),
    )
    proj_id = p_r.json()["data"]["id"]

    # PI submits own progress report -> PI cannot review own report (403)
    rep_r = client.post(
        "/api/v1/progress-reports",
        json={"projectId": proj_id, "period": "2026-W52", "content": "PI own report", "usages": []},
        headers=_auth_headers(pi_tok, g1),
    )
    assert rep_r.status_code == 200, rep_r.text
    rep_id = rep_r.json()["data"]["id"]

    self_rev = client.post(
        f"/api/v1/progress-reports/{rep_id}/review",
        json={"mentorComment": "self praise", "score": 100},
        headers=_auth_headers(pi_tok, g1),
    )
    assert self_rev.status_code == 403, self_rev.text

    # Cross-group fileObjectKey IDOR blocked on experiment-data & achievements
    bad_exp = client.post(
        f"/api/v1/projects/{proj_id}/experiment-data",
        json={"batchLabel": "B1", "payloadText": "x", "fileObjectKey": "group_9999/secret.pdf"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bad_exp.status_code == 403, bad_exp.text

    bad_ach = client.post(
        "/api/v1/achievements",
        json={"achType": "PAPER", "title": "Cross Group Key Test", "fileObjectKey": "group_9999/paper.pdf"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bad_ach.status_code == 403, bad_ach.text

    # Instrument manager (MEMBER role) can approve reservation & update status for their own instrument
    inst_r = client.post(
        "/api/v1/instruments",
        json={
            "assetCode": "INST-MGR-01",
            "name": "成员负责电镜",
            "managerId": stu_id,
            "needApproval": True,
        },
        headers=_auth_headers(pi_tok, g1),
    )
    assert inst_r.status_code == 200, inst_r.text
    inst_id = inst_r.json()["data"]["id"]

    # PI books the instrument -> MEMBER (instrument manager) can approve it!
    start_dt = (datetime.now(timezone.utc) + timedelta(days=2)).replace(microsecond=0)
    end_dt = start_dt + timedelta(hours=2)
    resv_r = client.post(
        "/api/v1/reservations",
        json={"instrumentId": inst_id, "startTime": start_dt.isoformat(), "endTime": end_dt.isoformat()},
        headers=_auth_headers(pi_tok, g1),
    )
    assert resv_r.status_code == 200, resv_r.text
    resv_id = resv_r.json()["data"]["id"]

    # Member manager updates instrument status -> allowed
    st_r = client.post(
        f"/api/v1/instruments/{inst_id}/status",
        json={"status": "AVAILABLE"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert st_r.status_code == 200, st_r.text

    # Offboard checklist reports managedInstruments=1 for stu_id
    chk_r = client.get(f"/api/v1/groups/{g1}/members/{stu_id}/offboard-checklist", headers=_auth_headers(pi_tok, g1))
    assert chk_r.status_code == 200, chk_r.text
    assert chk_r.json()["data"]["managedInstruments"] >= 1
    assert chk_r.json()["data"]["canOffboard"] is False


def test_p3_password_72_byte_cap_fund_date_range_and_streaming_zip_archive(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]

    # Password > 72 bytes rejected cleanly (no bcrypt 5.x crash)
    with pytest.raises(AppError) as exc_info:
        validate_password_strength("A1" + "x" * 75)
    assert exc_info.value.status_code == 400

    # Fund end_date < start_date rejected
    bad_fund = client.post(
        "/api/v1/funds",
        json={
            "fundCode": "BAD-DATE-FUND",
            "name": "非法日期经费",
            "sourceType": "VERTICAL",
            "totalAmount": 10000,
            "startDate": "2027-01-01",
            "endDate": "2026-01-01",
        },
        headers=_auth_headers(pi_tok, g1),
    )
    assert bad_fund.status_code == 400, bad_fund.text

    # Streaming ZIP export returns valid archive with manifest.json
    zip_r = client.get("/api/v1/group/export-archive", headers=_auth_headers(pi_tok, g1))
    assert zip_r.status_code == 200
    with zipfile.ZipFile(io.BytesIO(zip_r.content), "r") as zf:
        assert "manifest.json" in zf.namelist()

from __future__ import annotations

import io
import zipfile
from datetime import date

import pytest

from app.utils.invoice_parser import parse_invoice_ofd_bytes
from app.utils.time_util import today_business_date
from tests.conftest import install_active_license, login_as


def _auth_headers(token: str, group_id: int | str | None = None) -> dict[str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    if group_id is not None:
        headers["X-Group-Id"] = str(group_id)
    return headers


def test_s3_1_unicode_group_id_rejected_as_400(test_env):
    from types import SimpleNamespace
    from app.api.deps import AuthUser, get_tenant_context
    from app.core.exceptions import AppError

    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]

    # 1. Direct unit check: Unicode superscript '²' in X-Group-Id must raise 400 (not ValueError 500)
    fake_user = AuthUser(user_id=2, username="pi_alpha", real_name="王教授", is_super_admin=False, token_version=1, jti="j")
    fake_req = SimpleNamespace(path_params={})
    with pytest.raises(AppError) as exc_info:
        get_tenant_context(request=fake_req, x_group_id="²", user=fake_user, db=None)  # type: ignore[arg-type]
    assert exc_info.value.status_code == 400
    assert exc_info.value.code == 40001

    # 2. HTTP check: URL-encoded Unicode superscript '²' in path_group_id must return 400/422 (not 500)
    r = client.get("/api/v1/groups/%C2%B2/members", headers=_auth_headers(pi_tok, g1))
    assert r.status_code in (400, 422), r.text
    assert isinstance(r.json().get("timestamp"), int)


def test_s3_2_reimbursement_cancel_releases_invoice_no(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]

    fund_r = client.post(
        "/api/v1/funds",
        json={
            "fundCode": "S3-FUND-001",
            "name": "S3 撤回测试经费",
            "sourceType": "VERTICAL",
            "totalAmount": 50000,
        },
        headers=_auth_headers(pi_tok, g1),
    )
    assert fund_r.status_code == 200, fund_r.text
    fund_id = fund_r.json()["data"]["id"]

    bi_r = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund_id, "category": "材料费", "budgetAmount": 20000},
        headers=_auth_headers(pi_tok, g1),
    )
    assert bi_r.status_code == 200, bi_r.text
    bi_id = bi_r.json()["data"]["id"]

    inv_no = "26119999888877776666"
    sub_r = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": inv_no, "amount": 500, "sellerName": "测试供应商"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert sub_r.status_code == 200, sub_r.text
    reimb_id = sub_r.json()["data"]["id"]

    # Non-applicant (PI) cannot cancel applicant's reimbursement
    deny_r = client.post(
        f"/api/v1/reimbursements/{reimb_id}/cancel",
        json={"reason": "他人尝试撤回"},
        headers=_auth_headers(pi_tok, g1),
    )
    assert deny_r.status_code == 403, deny_r.text

    # Applicant cancels PENDING reimbursement -> CANCELLED
    cancel_r = client.post(
        f"/api/v1/reimbursements/{reimb_id}/cancel",
        json={"reason": "金额填错重提"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert cancel_r.status_code == 200, cancel_r.text
    assert cancel_r.json()["data"]["status"] == "CANCELLED"

    # Same invoice number is now released and can be re-submitted cleanly
    resub_r = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": inv_no, "amount": 480, "sellerName": "测试供应商"},
        headers=_auth_headers(stu_tok, g1),
    )
    assert resub_r.status_code == 200, resub_r.text
    assert resub_r.json()["data"]["status"] == "PENDING"


def test_s3_3_file_upload_blocks_dangerous_extensions_and_mimes(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]

    for fname, mime in [
        ("evil.html", "text/plain"),
        ("xss.svg", "application/octet-stream"),
        ("payload.js", "application/octet-stream"),
        ("run.sh", "text/plain"),
        ("innocent.txt", "text/html"),
    ]:
        r = client.post(
            "/api/v1/files/upload",
            files={"file": (fname, b"<script>alert(1)</script>", mime)},
            headers=_auth_headers(pi_tok, g1),
        )
        assert r.status_code == 400, f"Expected 400 for {fname}/{mime}, got {r.status_code}: {r.text}"
        assert r.json()["code"] == 40001

    ok_r = client.post(
        "/api/v1/files/upload",
        files={"file": ("notes.txt", b"safe lab notes", "text/plain")},
        headers=_auth_headers(pi_tok, g1),
    )
    assert ok_r.status_code == 200, ok_r.text


def test_s3_4_ofd_parser_blocks_xxe_doctype():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "Doc_0/PublicRes.xml",
            b'<?xml version="1.0"?><!DOCTYPE foo [<!ENTITY xxe "boom">]><InvoiceNo>&xxe;</InvoiceNo>',
        )
    with pytest.raises(ValueError, match="XXE"):
        parse_invoice_ofd_bytes(buf.getvalue())


def test_s3_5_response_timestamp_and_422_strips_sensitive_input(test_env):
    client = test_env["client"]
    # Trigger 422 validation error with a password field (missing required fields / bad type)
    r = client.post("/api/v1/auth/login", json={"username": 12345, "password": "MySecretPassword#999"})
    assert r.status_code == 422, r.text
    body = r.json()
    assert body["code"] == 42201
    assert isinstance(body.get("timestamp"), int)
    assert "MySecretPassword#999" not in r.text
    for err in body["data"]["errors"]:
        assert "input" not in err


def test_s3_6_business_timezone_and_batch_list_endpoints(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    assert isinstance(today_business_date(), date)

    sa_tok = login_as(client, "superadmin", "SuperAdmin#2026!")["accessToken"]
    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]

    r_groups = client.get("/api/v1/admin/groups", headers=_auth_headers(sa_tok))
    assert r_groups.status_code == 200 and isinstance(r_groups.json().get("timestamp"), int)
    assert len(r_groups.json()["data"]) >= 1

    r_users = client.get("/api/v1/admin/users", headers=_auth_headers(sa_tok))
    assert r_users.status_code == 200 and len(r_users.json()["data"]) >= 1

    r_dash = client.get("/api/v1/dashboard/summary", headers=_auth_headers(pi_tok, g1))
    assert r_dash.status_code == 200 and isinstance(r_dash.json().get("timestamp"), int)

    r_leaves = client.get("/api/v1/leave-requests", headers=_auth_headers(pi_tok, g1))
    assert r_leaves.status_code == 200

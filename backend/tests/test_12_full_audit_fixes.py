from __future__ import annotations

import base64
import io
import zipfile

from app.core.database import get_session_factory
from app.models.core import StudentProfile
from tests.conftest import install_active_license, login_as


def _headers(token: str, group_id: int) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}", "X-Group-Id": str(group_id)}


def test_dashboard_purchases_approvals_and_archive_in_readonly_mode(test_env):
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    member_id = test_env["ids"]["member_alpha_id"]

    # Seed student_profile to verify members list LEFT JOIN (P1-4)
    with get_session_factory()() as db:
        db.add(
            StudentProfile(
                group_id=g1,
                user_id=member_id,
                student_no="2026001",
                grade="2026级博士",
                research_topic="固态电解质界面表征",
            )
        )
        db.commit()

    pi_auth = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_h = _headers(pi_auth["accessToken"], g1)

    # 1. Verify M12 export-archive works EVEN BEFORE license activation (READ_ONLY mode)
    arch_resp = client.get("/api/v1/group/export-archive", headers=pi_h)
    assert arch_resp.status_code == 200, arch_resp.text
    assert arch_resp.headers["content-type"].startswith("application/zip")
    with zipfile.ZipFile(io.BytesIO(arch_resp.content)) as zf:
        names = set(zf.namelist())
        assert {"members.csv", "projects.csv", "budget_items.csv", "reimbursements.csv", "purchases.csv"}.issubset(names)

    stu_auth = login_as(client, "stu_alpha", "StuAlpha#2026!")
    stu_h = _headers(stu_auth["accessToken"], g1)
    # 2. Verify members list returns grade & researchTopic from student_profile
    mem_resp = client.get(f"/api/v1/groups/{g1}/members", headers=pi_h)
    assert mem_resp.status_code == 200
    stu = next(m for m in mem_resp.json()["data"] if m["userId"] == member_id)
    assert stu["grade"] == "2026级博士"
    assert stu["researchTopic"] == "固态电解质界面表征"

    # Activate license for write operations
    install_active_license(test_env)

    # 3. Create fund + budget item
    f_resp = client.post(
        "/api/v1/funds",
        json={"fundCode": "NSFC-AUD-01", "name": "国家自然基金测试", "sourceType": "VERTICAL", "totalAmount": 50000},
        headers=pi_h,
    )
    assert f_resp.status_code == 200, f_resp.text
    fund_id = f_resp.json()["data"]["id"]

    funds_list = client.get("/api/v1/funds", headers=pi_h)
    assert funds_list.status_code == 200
    assert any(f["id"] == fund_id for f in funds_list.json()["data"])

    bi_resp = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund_id, "category": "材料费", "budgetAmount": 10000},
        headers=pi_h,
    )
    assert bi_resp.status_code == 200
    bi_id = bi_resp.json()["data"]["id"]

    # 4. Purchase >= 5000 without 3 quotes must be rejected
    bad_pr = client.post(
        "/api/v1/purchases",
        json={
            "budgetItemId": bi_id,
            "purchaseType": "EQUIPMENT",
            "estimatedAmount": 6000,
            "quotes": [{"supplierName": "A公司", "quoteAmount": 6000, "isSelected": True}],
        },
        headers=pi_h,
    )
    assert bad_pr.status_code == 400

    # 5. Purchase >= 5000 with 3 quotes succeeds
    good_pr = client.post(
        "/api/v1/purchases",
        json={
            "budgetItemId": bi_id,
            "purchaseType": "EQUIPMENT",
            "estimatedAmount": 8500,
            "quotes": [
                {"supplierName": "A公司", "quoteAmount": 8500, "isSelected": True},
                {"supplierName": "B公司", "quoteAmount": 8800, "isSelected": False},
                {"supplierName": "C公司", "quoteAmount": 9000, "isSelected": False},
            ],
        },
        headers=stu_h,  # Student initiates purchase; PI approves (no self-approval)
    )
    assert good_pr.status_code == 200, good_pr.text
    pr_id = good_pr.json()["data"]["id"]

    # 6. Dashboard summary lists pending approval
    dash_resp = client.get("/api/v1/dashboard/summary", headers=pi_h)
    assert dash_resp.status_code == 200, dash_resp.text
    dash = dash_resp.json()["data"]
    assert any(it["taskId"] == f"PURCHASE-{pr_id}" for it in dash["pendingApprovals"])

    # 7. Approve via unified /approvals/tasks/{taskId}/approve (H5 endpoint) -> freezes 8500 (85% >= 80% alert!)
    app_resp = client.post(f"/api/v1/approvals/tasks/PURCHASE-{pr_id}/approve", json={}, headers=pi_h)
    assert app_resp.status_code == 200, app_resp.text
    assert app_resp.json()["data"]["status"] == "APPROVED"

    dash2 = client.get("/api/v1/dashboard/summary", headers=pi_h).json()["data"]
    assert not any(it["taskId"] == f"PURCHASE-{pr_id}" for it in dash2["pendingApprovals"])
    assert len(dash2["budgetAlerts"]) == 1


def test_kkfileview_preview_token_download_without_bearer_headers(test_env):
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    install_active_license(test_env)

    pi_auth = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_h = _headers(pi_auth["accessToken"], g1)

    up = client.post(
        "/api/v1/files/upload",
        files={"file": ("sop_v1.txt", b"LabManager SOP confidential content", "text/plain")},
        headers=pi_h,
    )
    assert up.status_code == 200, up.text
    file_id = up.json()["data"]["id"]

    prev = client.get(f"/api/v1/files/{file_id}/preview-token", headers=pi_h)
    assert prev.status_code == 200, prev.text
    pdata = prev.json()["data"]
    token = pdata["previewToken"]

    # Verify previewUrl encodes internal backend URL (reachable by kkfileview container)
    encoded_part = pdata["previewUrl"].split("url=", 1)[1]
    decoded_url = base64.urlsafe_b64decode(encoded_part.encode("ascii")).decode("utf-8")
    assert decoded_url.startswith("http://backend:8000/api/v1/files/")
    assert f"token={token}" in decoded_url

    # kkFileView fetches download endpoint using ONLY ?token=... (no Authorization / X-Group-Id)
    dl = client.get(f"/api/v1/files/{file_id}/download?token={token}")
    assert dl.status_code == 200, dl.text
    assert dl.content == b"LabManager SOP confidential content"

    # Wrong file_id with same token must be rejected with 403
    wrong_id = client.get(f"/api/v1/files/{file_id + 999}/download?token={token}")
    assert wrong_id.status_code == 403

    # Tampered token must be rejected with 401
    bad_tok = client.get(f"/api/v1/files/{file_id}/download?token=invalid.jwt.token")
    assert bad_tok.status_code == 401


def test_group_notices_crud_rbac_isolation_and_license_guard(test_env):
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    g2 = test_env["ids"]["g2_id"]

    pi_alpha = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu_alpha = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_beta = login_as(client, "pi_beta", "PiBeta#2026!")

    pi1_h = _headers(pi_alpha["accessToken"], g1)
    stu1_h = _headers(stu_alpha["accessToken"], g1)
    pi2_h = _headers(pi_beta["accessToken"], g2)

    # License READ_ONLY mode blocks notice creation (423)
    ro_resp = client.post(
        "/api/v1/notices",
        json={"title": "只读期测试", "content": "应当拦截", "pinned": False},
        headers=pi1_h,
    )
    assert ro_resp.status_code == 423

    install_active_license(test_env)

    # Student (MEMBER) cannot publish notice (403)
    stu_post = client.post(
        "/api/v1/notices",
        json={"title": "学生越权发公告", "content": "不应成功", "pinned": False},
        headers=stu1_h,
    )
    assert stu_post.status_code == 403

    # PI creates pinned and normal notices
    n1 = client.post(
        "/api/v1/notices",
        json={"title": "普通通知", "content": "本周五下午组会", "pinned": False},
        headers=pi1_h,
    )
    assert n1.status_code == 200, n1.text
    n1_id = n1.json()["data"]["id"]

    n2 = client.post(
        "/api/v1/notices",
        json={"title": "安全置顶公告", "content": "危化品柜双人双锁", "pinned": True},
        headers=pi1_h,
    )
    assert n2.status_code == 200, n2.text

    # Student can read notices; pinned comes first
    list_resp = client.get("/api/v1/notices", headers=stu1_h)
    assert list_resp.status_code == 200
    items = list_resp.json()["data"]
    assert len(items) == 2
    assert items[0]["title"] == "安全置顶公告"
    assert items[0]["pinned"] is True

    # Cross-group isolation: Beta PI sees 0 notices and cannot delete Alpha's notice
    beta_list = client.get("/api/v1/notices", headers=pi2_h)
    assert beta_list.status_code == 200
    assert beta_list.json()["data"] == []

    beta_del = client.delete(f"/api/v1/notices/{n1_id}", headers=pi2_h)
    assert beta_del.status_code == 404

    # Alpha PI deletes notice
    del_resp = client.delete(f"/api/v1/notices/{n1_id}", headers=pi1_h)
    assert del_resp.status_code == 200
    assert len(client.get("/api/v1/notices", headers=pi1_h).json()["data"]) == 1


def test_pending_reconcile_closeout_csv_formula_escaping_and_archive_report_content(test_env):
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    install_active_license(test_env)

    pi_auth = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu_auth = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_h = _headers(pi_auth["accessToken"], g1)
    stu_h = _headers(stu_auth["accessToken"], g1)

    # 1. Trigger soft-block PENDING_RECONCILE on normal consumable & close it out via /reconcile
    m_resp = client.post(
        "/api/v1/materials",
        json={"name": "无水乙醇", "baseUnit": "mL", "safetyStock": 50, "hazardLevel": 0},
        headers=pi_h,
    )
    assert m_resp.status_code == 200, m_resp.text
    mat_id = m_resp.json()["data"]["id"]

    claim = client.post(
        "/api/v1/stock-usages/claim",
        json={"materialId": mat_id, "quantity": 25},
        headers=stu_h,
    )
    assert claim.status_code == 200
    assert claim.json()["data"]["status"] == "PENDING_RECONCILE"

    pending = client.get("/api/v1/stock-usages/pending-reconcile", headers=pi_h).json()["data"]
    assert len(pending) == 1
    usage_id = pending[0]["id"]

    # Student cannot close reconcile (403)
    assert client.post(f"/api/v1/stock-usages/{usage_id}/reconcile", json={}, headers=stu_h).status_code == 403

    # PI closes reconcile -> status becomes RECONCILED & disappears from pending queue
    rec_resp = client.post(
        f"/api/v1/stock-usages/{usage_id}/reconcile",
        json={"remark": "已盘点补录"},
        headers=pi_h,
    )
    assert rec_resp.status_code == 200, rec_resp.text
    assert rec_resp.json()["data"]["status"] == "RECONCILED"
    assert client.get("/api/v1/stock-usages/pending-reconcile", headers=pi_h).json()["data"] == []

    # Repeat reconcile must fail with 409
    assert client.post(f"/api/v1/stock-usages/{usage_id}/reconcile", json={}, headers=pi_h).status_code == 409

    # 2. CSV formula injection escaping (achievements CSV + group archive ZIP) & progress report content in archive
    ach_resp = client.post(
        "/api/v1/achievements",
        json={
            "type": "PAPER",
            "title": "=HYPERLINK(\"http://evil.test\",\"click\")",
            "identifier": "10.1000/formula-test",
            "authors": "+cmd|' /C calc'!A0",
            "venue": "@Nature",
        },
        headers=pi_h,
    )
    assert ach_resp.status_code == 200, ach_resp.text

    ach_csv = client.get("/api/v1/achievements/export", headers=pi_h)
    assert ach_csv.status_code == 200
    ach_text = ach_csv.content.decode("utf-8-sig")
    assert "'=HYPERLINK(" in ach_text
    assert "'+cmd|" in ach_text
    assert "'@Nature" in ach_text

    # Create project + progress report with formula-like content and verify archive progress_reports.csv includes content
    p_resp = client.post(
        "/api/v1/projects",
        json={"projectCode": "PRJ-ARCH-01", "name": "归档测试课题", "sourceType": "VERTICAL"},
        headers=pi_h,
    )
    assert p_resp.status_code == 200, p_resp.text
    proj_id = p_resp.json()["data"]["id"]

    rep_resp = client.post(
        "/api/v1/progress-reports",
        json={"projectId": proj_id, "period": "2026-W51", "content": "=SUM(A1:A10) 本周完成电镜表征测试", "usages": []},
        headers=pi_h,
    )
    assert rep_resp.status_code == 200, rep_resp.text

    arch_resp = client.get("/api/v1/group/export-archive", headers=pi_h)
    assert arch_resp.status_code == 200
    with zipfile.ZipFile(io.BytesIO(arch_resp.content)) as zf:
        rep_csv = zf.read("progress_reports.csv").decode("utf-8-sig")
        assert "content" in rep_csv.splitlines()[0]
        assert "'=SUM(A1:A10) 本周完成电镜表征测试" in rep_csv
        arch_ach_csv = zf.read("achievements.csv").decode("utf-8-sig")
        assert "'=HYPERLINK(" in arch_ach_csv

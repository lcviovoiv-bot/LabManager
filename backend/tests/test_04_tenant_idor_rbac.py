from __future__ import annotations

from tests.conftest import install_active_license, login_as


def test_cross_tenant_idor_is_blocked(test_env):
    client = test_env["client"]
    ids = test_env["ids"]

    pi_alpha = login_as(client, "pi_alpha", "PiAlpha#2026!")
    headers_forged = {
        "Authorization": f"Bearer {pi_alpha['accessToken']}",
        "X-Group-Id": str(ids["g2_id"]),  # Forging Group Beta header
    }
    resp = client.get(f"/api/v1/groups/{ids['g2_id']}/members", headers=headers_forged)
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301

    # Mismatched path group_id vs X-Group-Id header also blocked
    headers_mismatch = {
        "Authorization": f"Bearer {pi_alpha['accessToken']}",
        "X-Group-Id": str(ids["g1_id"]),
    }
    resp2 = client.get(f"/api/v1/groups/{ids['g2_id']}/members", headers=headers_mismatch)
    assert resp2.status_code == 403


def test_super_admin_cannot_read_group_business_data(test_env):
    client = test_env["client"]
    ids = test_env["ids"]

    sa = login_as(client, "superadmin", "SuperAdmin#2026!")
    resp = client.get(
        f"/api/v1/groups/{ids['g1_id']}/members",
        headers={
            "Authorization": f"Bearer {sa['accessToken']}",
            "X-Group-Id": str(ids["g1_id"]),
        },
    )
    assert resp.status_code == 403
    assert "超级管理员禁止越权" in resp.json()["message"]


def test_rbac_blocks_member_from_pi_actions(test_env):
    client = test_env["client"]
    ids = test_env["ids"]
    install_active_license(test_env)

    stu = login_as(client, "stu_alpha", "StuAlpha#2026!")
    resp = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['pi_alpha_id']}/offboard",
        headers={
            "Authorization": f"Bearer {stu['accessToken']}",
            "X-Group-Id": str(ids["g1_id"]),
        },
    )
    assert resp.status_code == 403
    assert resp.json()["code"] == 40301

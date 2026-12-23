from __future__ import annotations

from tests.conftest import install_active_license, login_as


def test_login_refresh_and_logout_revocation(test_env):
    client = test_env["client"]
    auth = login_as(client, "pi_alpha", "PiAlpha#2026!")
    access = auth["accessToken"]
    refresh = auth["refreshToken"]

    # /me succeeds with access token
    me_resp = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {access}"})
    assert me_resp.status_code == 200
    assert me_resp.json()["data"]["username"] == "pi_alpha"

    # Refresh rotates tokens and revokes old refresh token
    ref_resp = client.post("/api/v1/auth/refresh", json={"refreshToken": refresh})
    assert ref_resp.status_code == 200
    new_access = ref_resp.json()["data"]["accessToken"]
    assert new_access != access

    # Reusing old refresh token must fail
    replay_resp = client.post("/api/v1/auth/refresh", json={"refreshToken": refresh})
    assert replay_resp.status_code == 401

    # Logout revokes current access token immediately
    out_resp = client.post(
        "/api/v1/auth/logout",
        json={"refreshToken": ref_resp.json()["data"]["refreshToken"]},
        headers={"Authorization": f"Bearer {new_access}"},
    )
    assert out_resp.status_code == 200

    after_out = client.get("/api/v1/auth/me", headers={"Authorization": f"Bearer {new_access}"})
    assert after_out.status_code == 401


def test_offboarding_instantly_kicks_out_member_tokens(test_env):
    client = test_env["client"]
    ids = test_env["ids"]
    install_active_license(test_env)

    # Member logs in and can access group members
    stu_auth = login_as(client, "stu_alpha", "StuAlpha#2026!")
    stu_headers = {
        "Authorization": f"Bearer {stu_auth['accessToken']}",
        "X-Group-Id": str(ids["g1_id"]),
    }
    before = client.get(f"/api/v1/groups/{ids['g1_id']}/members", headers=stu_headers)
    assert before.status_code == 200

    # PI offboards member
    pi_auth = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_headers = {
        "Authorization": f"Bearer {pi_auth['accessToken']}",
        "X-Group-Id": str(ids["g1_id"]),
    }
    off_resp = client.post(
        f"/api/v1/groups/{ids['g1_id']}/members/{ids['member_alpha_id']}/offboard",
        headers=pi_headers,
    )
    assert off_resp.status_code == 200

    # Member's existing JWT MUST fail immediately (401)
    after_access = client.get(f"/api/v1/groups/{ids['g1_id']}/members", headers=stu_headers)
    assert after_access.status_code == 401

    # Member's refresh token MUST also fail (401)
    after_refresh = client.post("/api/v1/auth/refresh", json={"refreshToken": stu_auth["refreshToken"]})
    assert after_refresh.status_code == 401

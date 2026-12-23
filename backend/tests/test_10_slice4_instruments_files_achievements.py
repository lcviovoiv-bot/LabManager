from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone

from tests.conftest import install_active_license, login_as


# =========================================================================
# Slice 4-1: Instrument Anti-Conflict Reservation (Concurrency + Cross-Group)
# =========================================================================
def test_slice4_instrument_concurrent_anti_conflict_and_visibility(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi_a = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu_a = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_b = login_as(client, "pi_beta", "PiBeta#2026!")

    pi_a_h = {"Authorization": f"Bearer {pi_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_a_h = {"Authorization": f"Bearer {stu_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    pi_b_h = {"Authorization": f"Bearer {pi_b['accessToken']}", "X-Group-Id": str(ids["g2_id"])}

    # 1. Group-private instrument (visibility=GROUP)
    priv_inst = client.post(
        "/api/v1/instruments",
        json={"assetCode": "SEM-01", "name": "扫描电镜", "visibility": "GROUP", "maxHoursOnce": 4},
        headers=pi_a_h,
    ).json()["data"]

    # Cross-group user (pi_beta) MUST be blocked from booking GROUP-private instrument
    t0 = (datetime.now(timezone.utc) + timedelta(days=1)).replace(minute=0, second=0, microsecond=0)
    cross_book = client.post(
        "/api/v1/reservations",
        json={
            "instrumentId": priv_inst["id"],
            "startTime": t0.isoformat(),
            "endTime": (t0 + timedelta(hours=2)).isoformat(),
        },
        headers=pi_b_h,
    )
    assert cross_book.status_code == 403
    assert cross_book.json()["code"] == 40301

    # 2. Instance-shared instrument (visibility=INSTANCE, needApproval=True)
    shared_inst = client.post(
        "/api/v1/instruments",
        json={
            "assetCode": "XRD-01",
            "name": "X射线衍射仪",
            "visibility": "INSTANCE",
            "needApproval": True,
            "maxHoursOnce": 4,
        },
        headers=pi_a_h,
    ).json()["data"]

    # Exceeding maxHoursOnce (5h > 4h) is rejected
    over_max = client.post(
        "/api/v1/reservations",
        json={
            "instrumentId": shared_inst["id"],
            "startTime": t0.isoformat(),
            "endTime": (t0 + timedelta(hours=5)).isoformat(),
        },
        headers=stu_a_h,
    )
    assert over_max.status_code == 400

    # Concurrent overlapping booking stress: 5 threads request same slot -> strictly 1 succeeds, 4 get 409/40902
    def _book_slot():
        return client.post(
            "/api/v1/reservations",
            json={
                "instrumentId": shared_inst["id"],
                "startTime": t0.isoformat(),
                "endTime": (t0 + timedelta(hours=2)).isoformat(),
                "note": "并发抢占测试",
            },
            headers=pi_b_h,
        )

    with ThreadPoolExecutor(max_workers=5) as pool:
        resps = list(pool.map(lambda _: _book_slot(), range(5)))

    codes = [r.status_code for r in resps]
    assert codes.count(200) == 1
    assert codes.count(409) == 4
    winner = next(r.json()["data"] for r in resps if r.status_code == 200)
    assert winner["status"] == "PENDING"

    # Adjacent non-overlapping slot [t0+2h, t0+4h] succeeds cleanly
    adj = client.post(
        "/api/v1/reservations",
        json={
            "instrumentId": shared_inst["id"],
            "startTime": (t0 + timedelta(hours=2)).isoformat(),
            "endTime": (t0 + timedelta(hours=4)).isoformat(),
        },
        headers=stu_a_h,
    )
    assert adj.status_code == 200

    # Owner group PI approves cross-group reservation -> CONFIRMED -> owner checks in & completes
    appr = client.post(f"/api/v1/reservations/{winner['id']}/approve", headers=pi_a_h)
    assert appr.status_code == 200 and appr.json()["data"]["status"] == "CONFIRMED"

    checkin = client.post(f"/api/v1/reservations/{winner['id']}/check-in", headers=pi_b_h)
    assert checkin.status_code == 200 and checkin.json()["data"]["checkedInAt"] is not None

    comp = client.post(f"/api/v1/reservations/{winner['id']}/complete", headers=pi_b_h)
    assert comp.status_code == 200 and comp.json()["data"]["status"] == "COMPLETED"


# =========================================================================
# Slice 4-2: Shared Files Versioning, Watermark Preview & Tenant Isolation
# =========================================================================
def test_slice4_shared_files_versioning_watermark_preview_and_idor(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi_a = login_as(client, "pi_alpha", "PiAlpha#2026!")
    pi_b = login_as(client, "pi_beta", "PiBeta#2026!")
    pi_a_h = {"Authorization": f"Bearer {pi_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    pi_b_h = {"Authorization": f"Bearer {pi_b['accessToken']}", "X-Group-Id": str(ids["g2_id"])}

    # Create folder & upload v1 then v2 of the same filename
    folder = client.post("/api/v1/files/folders", json={"name": "SOP手册"}, headers=pi_a_h).json()["data"]
    up1 = client.post(
        "/api/v1/files/upload",
        data={"folderId": str(folder["id"]), "watermarkEnabled": "true"},
        files={"file": ("xrd_sop.txt", b"SOP Version 1 Content", "text/plain")},
        headers=pi_a_h,
    )
    assert up1.status_code == 200
    f1 = up1.json()["data"]
    assert f1["currentVersion"] == 1

    up2 = client.post(
        "/api/v1/files/upload",
        data={"folderId": str(folder["id"]), "watermarkEnabled": "true"},
        files={"file": ("xrd_sop.txt", b"SOP Version 2 Updated", "text/plain")},
        headers=pi_a_h,
    )
    assert up2.status_code == 200
    f2 = up2.json()["data"]
    assert f2["id"] == f1["id"]
    assert f2["currentVersion"] == 2

    # Preview token includes dynamic user watermark & kkFileView URL
    prev = client.get(f"/api/v1/files/{f2['id']}/preview-token", headers=pi_a_h)
    assert prev.status_code == 200
    pdata = prev.json()["data"]
    assert "pi_alpha" in pdata["watermarkText"]
    assert pdata["previewUrl"].startswith("/preview/onlinePreview?url=")

    # Watermark SVG renders cleanly
    wm_svg = client.get(f"/api/v1/files/{f2['id']}/watermark.svg", headers=pi_a_h)
    assert wm_svg.status_code == 200
    assert "image/svg+xml" in wm_svg.headers["content-type"]
    assert "pi_alpha" in wm_svg.text

    # Download returns v2 bytes; cross-group user blocked with 404
    dl = client.get(f"/api/v1/files/{f2['id']}/download", headers=pi_a_h)
    assert dl.status_code == 200 and dl.content == b"SOP Version 2 Updated"

    idor = client.get(f"/api/v1/files/{f2['id']}/download", headers=pi_b_h)
    assert idor.status_code == 404


# =========================================================================
# Slice 4-3: Achievements Group-Scoped DOI/Title Dedup & CSV Export
# =========================================================================
def test_slice4_achievements_dedup_and_export(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    ids = test_env["ids"]

    pi_a = login_as(client, "pi_alpha", "PiAlpha#2026!")
    stu_a = login_as(client, "stu_alpha", "StuAlpha#2026!")
    pi_b = login_as(client, "pi_beta", "PiBeta#2026!")
    pi_a_h = {"Authorization": f"Bearer {pi_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    stu_a_h = {"Authorization": f"Bearer {stu_a['accessToken']}", "X-Group-Id": str(ids["g1_id"])}
    pi_b_h = {"Authorization": f"Bearer {pi_b['accessToken']}", "X-Group-Id": str(ids["g2_id"])}

    # Register paper with DOI
    a1 = client.post(
        "/api/v1/achievements",
        json={
            "type": "PAPER",
            "title": "High-Efficiency Perovskite Photocatalyst",
            "identifier": "https://doi.org/10.1038/s41586-026-00001-x",
            "authors": "Zhang, Li",
            "venue": "Nature",
            "publishDate": "2026-10-01",
        },
        headers=stu_a_h,
    )
    assert a1.status_code == 200
    assert a1.json()["data"]["identifier"] == "10.1038/s41586-026-00001-x"

    # Pre-check detects normalized DOI duplicate
    chk = client.get(
        "/api/v1/achievements/check-duplicate",
        params={"identifier": "DOI: 10.1038/S41586-026-00001-X"},
        headers=stu_a_h,
    )
    assert chk.status_code == 200 and chk.json()["data"]["duplicate"] is True

    # Same group duplicate DOI (different prefix/case) -> 409
    dup_doi = client.post(
        "/api/v1/achievements",
        json={
            "type": "PAPER",
            "title": "Another Title",
            "identifier": "doi:10.1038/S41586-026-00001-X",
        },
        headers=pi_a_h,
    )
    assert dup_doi.status_code == 409

    # Same group duplicate normalized title -> 409
    dup_title = client.post(
        "/api/v1/achievements",
        json={
            "type": "PAPER",
            "title": "  high-efficiency   perovskite photocatalyst ",
            "identifier": "10.1038/other-doi",
        },
        headers=pi_a_h,
    )
    assert dup_title.status_code == 409

    # Different group CAN register the same DOI (group-scoped dedup)
    other_grp = client.post(
        "/api/v1/achievements",
        json={
            "type": "PAPER",
            "title": "High-Efficiency Perovskite Photocatalyst",
            "identifier": "10.1038/s41586-026-00001-x",
        },
        headers=pi_b_h,
    )
    assert other_grp.status_code == 200

    # Export CSV restricted to PI/GROUP_ADMIN
    assert client.get("/api/v1/achievements/export", headers=stu_a_h).status_code == 403
    exp = client.get("/api/v1/achievements/export", headers=pi_a_h)
    assert exp.status_code == 200
    assert "text/csv" in exp.headers["content-type"]
    assert "10.1038/s41586-026-00001-x" in exp.text

from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import create_app
from app.utils.csv_safe import sanitize_csv_cell


def test_p2_1_production_disables_openapi_and_swagger_docs(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("DATABASE_URL", "sqlite:///:memory:")
    monkeypatch.setenv("JWT_SECRET", "ProdStrongSecretKey_9f8e7d6c5b4a3210_OK")
    monkeypatch.setenv("REDIS_URL", "redis://:Str0ngRedisPass#2026@localhost:6379/0")
    get_settings.cache_clear()
    try:
        app = create_app()
        assert app.openapi_url is None
        assert app.docs_url is None
        client = TestClient(app)
        assert client.get("/api/v1/openapi.json").status_code == 404
        assert client.get("/api/v1/docs").status_code == 404
    finally:
        get_settings.cache_clear()


def test_p2_2_health_endpoint_verifies_database(test_env):
    client = test_env["client"]
    resp = client.get("/api/v1/health")
    assert resp.status_code == 200
    body = resp.json()["data"]
    assert body["status"] == "UP"
    assert body["db"] == "UP"


def test_p2_4_login_rate_limit_isolates_by_x_real_ip(test_env):
    client = test_env["client"]
    # Trigger rate limit from IP A
    limit = test_env["settings"].LOGIN_RATE_LIMIT_ATTEMPTS
    for _ in range(limit):
        r = client.post(
            "/api/v1/auth/login",
            json={"username": "pi_alpha", "password": "WrongPassword#1"},
            headers={"X-Real-IP": "10.0.0.11"},
        )
        assert r.status_code == 401

    blocked = client.post(
        "/api/v1/auth/login",
        json={"username": "pi_alpha", "password": "PiAlpha#2026!"},
        headers={"X-Real-IP": "10.0.0.11"},
    )
    assert blocked.status_code == 429

    # Legitimate user from IP B is NOT blocked by IP A's failed attempts
    ok_other_ip = client.post(
        "/api/v1/auth/login",
        json={"username": "pi_alpha", "password": "PiAlpha#2026!"},
        headers={"X-Real-IP": "10.0.0.22"},
    )
    assert ok_other_ip.status_code == 200


def test_p2_5_csv_safe_blocks_leading_whitespace_formula_bypass():
    assert sanitize_csv_cell("=1+1") == "'=1+1"
    assert sanitize_csv_cell("  =CMD|'/C calc'!A0") == "'  =CMD|'/C calc'!A0"
    assert sanitize_csv_cell("\t+1+1") == "'\t+1+1"
    assert sanitize_csv_cell("  @SUM(A1:A2)") == "'  @SUM(A1:A2)"
    assert sanitize_csv_cell("normal text") == "normal text"
    assert sanitize_csv_cell(123.45) == 123.45

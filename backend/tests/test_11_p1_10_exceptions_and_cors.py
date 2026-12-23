from __future__ import annotations

from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app


def test_p1_10_validation_error_and_http_404_return_unified_json(test_env):
    client = test_env["client"]

    # RequestValidationError -> unified 422 / 42201 JSON envelope
    r422 = client.post("/api/v1/auth/login", json={})
    assert r422.status_code == 422
    body422 = r422.json()
    assert body422["code"] == 42201
    assert "校验失败" in body422["message"]

    # StarletteHTTPException 404 -> unified 404 / 40401 JSON envelope
    r404 = client.get("/api/v1/nonexistent-endpoint-check")
    assert r404.status_code == 404
    body404 = r404.json()
    assert body404["code"] == 40401


def test_p1_10_unhandled_exception_returns_50001_without_traceback(test_env):
    app = create_app()

    @app.get("/api/v1/_test_boom")
    def _boom():
        raise RuntimeError("sensitive internal stack detail")

    client = TestClient(app, raise_server_exceptions=False)
    resp = client.get("/api/v1/_test_boom")
    assert resp.status_code == 500
    body = resp.json()
    assert body["code"] == 50001
    assert "sensitive internal stack detail" not in resp.text


def test_p1_10_production_cors_never_allows_wildcard():
    prod_default = Settings(
        APP_ENV="production",
        DATABASE_URL="mysql+pymysql://lab:Str0ngDb#2026@mysql:3306/labmanager",
        REDIS_URL="redis://:Str0ngRedis#2026@redis:6379/0",
        JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
    )
    assert prod_default.cors_origins_list() == []

    explicit_origin = "https://" + "lab.internal.local"
    prod_explicit = Settings(
        APP_ENV="production",
        DATABASE_URL="mysql+pymysql://lab:Str0ngDb#2026@mysql:3306/labmanager",
        REDIS_URL="redis://:Str0ngRedis#2026@redis:6379/0",
        JWT_SECRET="Prod_JWT_Key_9f8e7d6c5b4a3210_Verified_Strong",
        CORS_ALLOWED_ORIGINS=f"*, {explicit_origin} ",
    )
    assert prod_explicit.cors_origins_list() == [explicit_origin]

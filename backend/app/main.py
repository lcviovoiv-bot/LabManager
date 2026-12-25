from __future__ import annotations

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1 import achievements, admin, auth, dashboard, files, finance, health, instruments, license, members, notices, projects, stock, system
from app.core.config import get_settings
from app.core.exceptions import register_exception_handlers


def create_app() -> FastAPI:
    settings = get_settings()

    is_prod = settings.APP_ENV == "production"
    app = FastAPI(
        title=settings.APP_NAME,
        version="2.0.0",
        openapi_url=None if is_prod else f"{settings.API_PREFIX}/openapi.json",
        docs_url=None if is_prod else f"{settings.API_PREFIX}/docs",
        redoc_url=None,
    )

    cors_origins = settings.cors_origins_list()
    if cors_origins:
        app.add_middleware(
            CORSMiddleware,
            allow_origins=cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
            allow_headers=["Authorization", "Content-Type", "X-Group-Id", "Idempotency-Key"],
        )

    register_exception_handlers(app)

    app.include_router(health.router, prefix=settings.API_PREFIX)
    app.include_router(auth.router, prefix=settings.API_PREFIX)
    app.include_router(license.router, prefix=settings.API_PREFIX)
    app.include_router(dashboard.router, prefix=settings.API_PREFIX)
    app.include_router(members.router, prefix=settings.API_PREFIX)
    app.include_router(notices.router, prefix=settings.API_PREFIX)
    app.include_router(finance.router, prefix=settings.API_PREFIX)
    app.include_router(stock.router, prefix=settings.API_PREFIX)
    app.include_router(projects.router, prefix=settings.API_PREFIX)
    app.include_router(instruments.router, prefix=settings.API_PREFIX)
    app.include_router(files.router, prefix=settings.API_PREFIX)
    app.include_router(achievements.router, prefix=settings.API_PREFIX)
    app.include_router(admin.router, prefix=settings.API_PREFIX)
    app.include_router(system.router, prefix=settings.API_PREFIX)

    return app

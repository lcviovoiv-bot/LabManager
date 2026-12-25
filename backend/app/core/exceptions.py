from __future__ import annotations

import logging
import time
from typing import Any

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger("labmanager.exceptions")


def _ts_ms() -> int:
    return int(time.time() * 1000)


class AppError(Exception):
    """Unified domain/HTTP error carrying LabManager business error codes."""

    def __init__(self, status_code: int, code: int, message: str, data: Any = None) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.data = data


def ok(data: Any = None, message: str = "OK") -> dict[str, Any]:
    return {"code": 0, "message": message, "data": data, "timestamp": _ts_ms()}


def _sanitize_validation_errors(errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    sanitized: list[dict[str, Any]] = []
    for err in errors:
        item = {k: v for k, v in err.items() if k != "input"}
        sanitized.append(item)
    return sanitized


def register_exception_handlers(app: FastAPI) -> None:
    @app.exception_handler(AppError)
    async def handle_app_error(_request: Request, exc: AppError) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={"code": exc.code, "message": exc.message, "data": exc.data, "timestamp": _ts_ms()},
        )

    @app.exception_handler(RequestValidationError)
    async def handle_validation_error(_request: Request, exc: RequestValidationError) -> JSONResponse:
        return JSONResponse(
            status_code=422,
            content={
                "code": 42201,
                "message": "请求参数校验失败",
                "data": {"errors": _sanitize_validation_errors(exc.errors())},
                "timestamp": _ts_ms(),
            },
        )

    @app.exception_handler(StarletteHTTPException)
    async def handle_http_exception(_request: Request, exc: StarletteHTTPException) -> JSONResponse:
        return JSONResponse(
            status_code=exc.status_code,
            content={
                "code": exc.status_code * 100 + 1,
                "message": str(exc.detail) if exc.detail else "HTTP 请求异常",
                "data": None,
                "timestamp": _ts_ms(),
            },
        )

    @app.exception_handler(Exception)
    async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
        logger.exception("Unhandled exception on %s %s", request.method, request.url.path, exc_info=exc)
        return JSONResponse(
            status_code=500,
            content={
                "code": 50001,
                "message": "服务器内部错误，请稍后重试",
                "data": None,
                "timestamp": _ts_ms(),
            },
        )

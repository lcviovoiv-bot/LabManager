from __future__ import annotations

from fastapi import APIRouter

from app.core.exceptions import ok

router = APIRouter(tags=["Health"])


@router.get("/health")
def health_check():
    return ok({"status": "UP", "service": "labmanager-backend"})

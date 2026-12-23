from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends
from sqlalchemy.orm import Session

from app.api.deps import AuthUser, get_current_user, get_license_service, require_super_admin
from app.core.database import get_db
from app.core.exceptions import ok
from app.services.license_service import LicenseService

router = APIRouter(prefix="/admin/license", tags=["License"])


@router.get("/status")
def license_status(
    _user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    lic_service: LicenseService = Depends(get_license_service),
):
    state = lic_service.evaluate(db)
    return ok(state.to_dict())


@router.get("/fingerprint")
def host_fingerprint(
    _admin: AuthUser = Depends(require_super_admin),
    lic_service: LicenseService = Depends(get_license_service),
):
    return ok(lic_service.read_host_fingerprint())


@router.post("/upload")
def upload_license(
    license_doc: dict[str, Any],
    _admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
    lic_service: LicenseService = Depends(get_license_service),
):
    state = lic_service.upload_license(db, license_doc)
    return ok(state.to_dict(), message="离线 License 导入成功")

from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import AuthUser, get_license_service, require_super_admin, require_writable_license
from app.core.database import get_db
from app.core.exceptions import ok
from app.services.license_service import LicenseService
from app.services.member_admin_service import AdminBootstrapService

router = APIRouter(prefix="/admin", tags=["Admin Tenant Provisioning"])


class CreateGroupBody(BaseModel):
    groupCode: str = Field(min_length=1, max_length=32)
    name: str = Field(min_length=1, max_length=128)
    department: str | None = Field(default=None, max_length=128)
    piUserId: int | None = None
    piUsername: str | None = Field(default=None, max_length=64)
    piRealName: str | None = Field(default=None, max_length=64)
    piPassword: str | None = Field(default=None, max_length=128)


class CreateUserBody(BaseModel):
    username: str = Field(min_length=1, max_length=64)
    password: str = Field(min_length=10, max_length=128)
    realName: str = Field(min_length=1, max_length=64)
    email: str | None = Field(default=None, max_length=128)
    phone: str | None = Field(default=None, max_length=32)


class ResetPasswordBody(BaseModel):
    newPassword: str = Field(min_length=10, max_length=128)


class GroupStatusBody(BaseModel):
    status: int = Field(ge=0, le=1)


@router.get("/groups")
def admin_list_groups(
    _admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    return ok(AdminBootstrapService.list_groups(db))


@router.post("/groups", dependencies=[Depends(require_writable_license)])
def admin_create_group(
    body: CreateGroupBody,
    admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    data = AdminBootstrapService.create_group(
        db=db,
        group_code=body.groupCode,
        name=body.name,
        department=body.department,
        pi_user_id=body.piUserId,
        pi_username=body.piUsername,
        pi_real_name=body.piRealName,
        pi_password=body.piPassword,
        operator_id=admin.user_id,
    )
    return ok(data, message="课题组及 PI 初始化成功")


@router.post("/groups/{group_id}/status", dependencies=[Depends(require_writable_license)])
def admin_set_group_status(
    group_id: int,
    body: GroupStatusBody,
    admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    return ok(AdminBootstrapService.set_group_status(db, group_id, body.status, admin.user_id), message="课题组状态已更新")


@router.get("/users")
def admin_list_users(
    _admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    return ok(AdminBootstrapService.list_users(db))


@router.post("/users", dependencies=[Depends(require_writable_license)])
def admin_create_user(
    body: CreateUserBody,
    admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    data = AdminBootstrapService.create_user(
        db=db,
        username=body.username,
        password=body.password,
        real_name=body.realName,
        email=body.email,
        phone=body.phone,
        operator_id=admin.user_id,
    )
    return ok(data, message="用户创建成功")


@router.post("/users/{user_id}/reset-password", dependencies=[Depends(require_writable_license)])
def admin_reset_password(
    user_id: int,
    body: ResetPasswordBody,
    admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
):
    return ok(
        AdminBootstrapService.reset_user_password(db, user_id, body.newPassword, admin.user_id),
        message="密码已重置，该用户旧会话已全部失效",
    )


@router.get("/quota")
def admin_quota(
    _admin: AuthUser = Depends(require_super_admin),
    db: Session = Depends(get_db),
    lic_service: LicenseService = Depends(get_license_service),
):
    state = lic_service.evaluate(db)
    groups, users = AdminBootstrapService.list_groups(db), AdminBootstrapService.list_users(db)
    return ok({"maxGroups": state.max_groups, "maxUsers": state.max_users, "currentGroups": len(groups), "currentUsers": len(users)})

from __future__ import annotations

import csv
import io
from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import (
    TenantContext,
    get_tenant_context,
    require_roles,
    require_writable_license,
)
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.core.redis_client import RedisStore, get_redis_store
from app.models.core import StudentProfile, SysGroupMember, SysRole, SysUser
from app.services.offboard_service import OffboardService
from app.utils.csv_safe import sanitize_csv_row

router = APIRouter(prefix="/groups/{group_id}/members", tags=["Members"])

_STATUS_LABEL = {1: "ACTIVE", 2: "SUSPENDED", 3: "LEFT"}


@router.get("")
def list_members(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(SysGroupMember, SysUser, SysRole, StudentProfile)
        .join(SysUser, SysUser.id == SysGroupMember.user_id)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .outerjoin(
            StudentProfile,
            (StudentProfile.group_id == SysGroupMember.group_id)
            & (StudentProfile.user_id == SysGroupMember.user_id),
        )
        .where(SysGroupMember.group_id == ctx.group_id)
        .order_by(SysGroupMember.id.asc())
    ).all()
    items = [
        {
            "userId": u.id,
            "username": u.username,
            "realName": u.real_name,
            "roleCode": r.role_code,
            "roleName": r.role_name,
            "studentNo": sp.student_no if sp else None,
            "grade": sp.grade if sp else "-",
            "researchTopic": sp.research_topic if sp else "-",
            "status": _STATUS_LABEL.get(m.status, str(m.status)),
        }
        for m, u, r, sp in rows
    ]
    return ok(items)


@router.get("/{member_user_id}/offboard-checklist")
def get_offboard_checklist(
    member_user_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    membership = db.execute(
        select(SysGroupMember).where(
            SysGroupMember.group_id == ctx.group_id,
            SysGroupMember.user_id == member_user_id,
        )
    ).scalar_one_or_none()
    if membership is None:
        raise AppError(404, 40401, "该成员不存在于本课题组")
    return ok(OffboardService.evaluate_checklist(db, ctx.group_id, member_user_id))


@router.post("/{member_user_id}/offboard", dependencies=[Depends(require_writable_license)])
def offboard_member(
    member_user_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
    redis_store: RedisStore = Depends(get_redis_store),
):
    if member_user_id == ctx.user.user_id:
        raise AppError(400, 40001, "严禁对自己执行离组清退操作")

    row = db.execute(
        select(SysGroupMember, SysRole)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .where(
            SysGroupMember.group_id == ctx.group_id,
            SysGroupMember.user_id == member_user_id,
            SysGroupMember.status == 1,
        )
    ).first()
    if row is None:
        raise AppError(404, 40401, "该成员不存在于本课题组或已离组")

    membership, target_role = row

    # P0-5: GROUP_ADMIN cannot offboard PI or peer GROUP_ADMIN
    if ctx.role_code == "GROUP_ADMIN" and target_role.role_code in ("PI", "GROUP_ADMIN"):
        raise AppError(403, 40301, "权限不足：课题组管理员无权清退导师（PI）或同级管理员")

    # Guard against offboarding the last active PI in a group
    if target_role.role_code == "PI":
        pi_count = db.execute(
            select(func.count(SysGroupMember.id))
            .join(SysRole, SysRole.id == SysGroupMember.role_id)
            .where(
                SysGroupMember.group_id == ctx.group_id,
                SysGroupMember.status == 1,
                SysRole.role_code == "PI",
            )
        ).scalar_one()
        if pi_count <= 1:
            raise AppError(409, 40901, "禁止清退课题组最后一位在组导师（PI）")

    # Slice 3: enforce 4-item mandatory offboarding checklist before kicking member out
    checklist = OffboardService.evaluate_checklist(db, ctx.group_id, member_user_id)
    if not checklist["canOffboard"]:
        blockers = [f"{it['label']}({it['blockingCount']})" for it in checklist["items"] if not it["passed"]]
        raise AppError(
            409,
            40903,
            f"离组清退校验未通过，存在未结清项：{'、'.join(blockers)}",
        )

    user = db.get(SysUser, member_user_id)
    if user is None:
        raise AppError(404, 40401, "目标用户不存在")

    membership.status = 3  # 已毕业离组
    membership.left_at = datetime.now(timezone.utc).replace(tzinfo=None)

    # Instant kickout: bump token_version in DB + Redis so all existing JWTs immediately fail
    user.token_version += 1
    db.commit()
    redis_store.set_token_version(user.id, user.token_version)

    return ok(
        {
            "groupId": ctx.group_id,
            "userId": user.id,
            "status": "LEFT",
            "tokenVersion": user.token_version,
        },
        message="成员已离组，旧令牌已秒级失效",
    )


@router.get("/export")
def export_members_csv(
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    """Authenticated CSV export (restricted to management roles). Remains available in License READ_ONLY mode."""
    rows = db.execute(
        select(SysGroupMember, SysUser, SysRole)
        .join(SysUser, SysUser.id == SysGroupMember.user_id)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .where(SysGroupMember.group_id == ctx.group_id)
        .order_by(SysGroupMember.id.asc())
    ).all()

    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["user_id", "username", "real_name", "role_code", "status"])
    for m, u, r in rows:
        writer.writerow(
            sanitize_csv_row([u.id, u.username, u.real_name, r.role_code, _STATUS_LABEL.get(m.status, str(m.status))])
        )

    content = ("\ufeff" + buf.getvalue()).encode("utf-8")
    return StreamingResponse(
        io.BytesIO(content),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="group-{ctx.group_id}-members.csv"'},
    )

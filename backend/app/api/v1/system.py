from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session

from app.api.deps import (
    TenantContext,
    get_tenant_context,
    require_permission,
    require_roles,
    require_writable_license,
)
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.models.core import SysAuditLog
from app.models.lab import Notification
from app.services.approval_service import ApprovalService
from app.services.member_admin_service import LeaveService

router = APIRouter(tags=["Notifications, Audit & Approval Flows"])


@router.get("/notifications")
def list_notifications(
    unreadOnly: bool = Query(default=False),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    stmt = select(Notification).where(
        Notification.user_id == ctx.user.user_id,
        or_(Notification.group_id == ctx.group_id, Notification.group_id.is_(None)),
    )
    if unreadOnly:
        stmt = stmt.where(Notification.is_read == 0)
    rows = db.execute(stmt.order_by(Notification.is_read.asc(), Notification.id.desc()).limit(100)).scalars().all()
    return ok(
        [
            {
                "id": n.id,
                "category": n.category,
                "title": n.title,
                "content": n.content,
                "isRead": bool(n.is_read),
                "createdAt": n.created_at.isoformat(sep=" ", timespec="seconds") if n.created_at else None,
            }
            for n in rows
        ]
    )


@router.post("/notifications/{notification_id}/read", dependencies=[Depends(require_writable_license)])
def mark_notification_read(
    notification_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    n = db.execute(
        select(Notification).where(
            Notification.id == notification_id,
            Notification.user_id == ctx.user.user_id,
            or_(Notification.group_id == ctx.group_id, Notification.group_id.is_(None)),
        )
    ).scalar_one_or_none()
    if n is None:
        raise AppError(404, 40401, "通知不存在")
    n.is_read = 1
    db.commit()
    return ok({"id": notification_id, "isRead": True})


@router.post("/notifications/read-all", dependencies=[Depends(require_writable_license)])
def mark_all_notifications_read(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    db.execute(
        update(Notification)
        .where(
            Notification.user_id == ctx.user.user_id,
            Notification.is_read == 0,
            or_(Notification.group_id == ctx.group_id, Notification.group_id.is_(None)),
        )
        .values(is_read=1)
    )
    db.commit()
    return ok({"readAll": True})


@router.get("/audit-logs")
def list_audit_logs(
    action: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    ctx: TenantContext = Depends(require_permission("audit:group_view")),
    db: Session = Depends(get_db),
):
    stmt = select(SysAuditLog).where(SysAuditLog.group_id == ctx.group_id)
    if action and action.strip():
        stmt = stmt.where(SysAuditLog.action == action.strip().upper())
    rows = db.execute(stmt.order_by(SysAuditLog.id.desc()).limit(limit)).scalars().all()
    return ok(
        [
            {
                "id": a.id,
                "operatorId": a.operator_id,
                "action": a.action,
                "resourceType": a.resource_type,
                "resourceId": a.resource_id,
                "detail": a.detail,
                "createdAt": a.created_at.isoformat(sep=" ", timespec="seconds") if a.created_at else None,
            }
            for a in rows
        ]
    )


@router.get("/approval-flows")
def list_approval_flows(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(ApprovalService.list_flows(db, ctx.group_id))


class ConfigureFlowBody(BaseModel):
    flowName: str = Field(default="", max_length=128)
    nodes: Any


@router.put("/approval-flows/{biz_type}", dependencies=[Depends(require_writable_license)])
def configure_approval_flow(
    biz_type: str,
    body: ConfigureFlowBody,
    ctx: TenantContext = Depends(require_roles("PI")),
    db: Session = Depends(get_db),
):
    data = ApprovalService.configure_flow(db, ctx.group_id, biz_type, body.flowName, body.nodes, ctx.user.user_id)
    db.add(
        SysAuditLog(
            group_id=ctx.group_id,
            operator_id=ctx.user.user_id,
            action="APPROVAL_FLOW_CONFIG",
            resource_type="APPROVAL_FLOW",
            resource_id=data["id"].__str__(),
            detail=json.dumps({"bizType": biz_type, "nodes": data["nodes"]}, ensure_ascii=False),
        )
    )
    db.commit()
    return ok(data, message=f"{biz_type.upper()} 审批流已保存，仅对后续提交的审批单生效")


class LeaveApplyBody(BaseModel):
    leaveType: str = Field(default="PERSONAL", max_length=32)
    startTime: datetime
    endTime: datetime
    reason: str = Field(min_length=1, max_length=512)


class LeaveReviewBody(BaseModel):
    reason: str = Field(default="", max_length=512)


@router.post("/leave-requests", dependencies=[Depends(require_writable_license)])
def apply_leave(
    body: LeaveApplyBody,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(
        LeaveService.create_leave(
            db, ctx.group_id, ctx.user.user_id, body.leaveType, body.startTime, body.endTime, body.reason
        ),
        message="请假申请已提交",
    )


@router.get("/leave-requests")
def list_leaves(
    mineOnly: bool = Query(default=False),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    uid = ctx.user.user_id if mineOnly or ctx.role_code == "MEMBER" else None
    return ok(LeaveService.list_leaves(db, ctx.group_id, user_id=uid))


@router.post("/leave-requests/{leave_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_leave(
    leave_id: int,
    body: LeaveReviewBody | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    return ok(
        LeaveService.review_leave(db, ctx.group_id, leave_id, ctx.user.user_id, True, (body.reason if body else "")),
        message="请假已批准",
    )


@router.post("/leave-requests/{leave_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_leave(
    leave_id: int,
    body: LeaveReviewBody | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    return ok(
        LeaveService.review_leave(db, ctx.group_id, leave_id, ctx.user.user_id, False, (body.reason if body else "")),
        message="请假已驳回",
    )

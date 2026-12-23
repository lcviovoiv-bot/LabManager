from __future__ import annotations

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import (
    TenantContext,
    get_tenant_context,
    require_roles,
    require_writable_license,
)
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.models.core import Notice, SysUser

router = APIRouter(prefix="/notices", tags=["Notices"])


class CreateNoticeRequest(BaseModel):
    title: str = Field(min_length=1, max_length=128)
    content: str = Field(min_length=1, max_length=5000)
    pinned: bool = False


@router.get("")
def list_notices(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    rows = db.execute(
        select(Notice, SysUser.real_name)
        .join(SysUser, SysUser.id == Notice.publisher_id)
        .where(Notice.group_id == ctx.group_id)
        .order_by(Notice.is_pinned.desc(), Notice.id.desc())
        .limit(50)
    ).all()
    return ok(
        [
            {
                "id": n.id,
                "title": n.title,
                "content": n.content,
                "pinned": bool(n.is_pinned),
                "publisherId": n.publisher_id,
                "publisherName": pub_name,
                "createdAt": n.created_at.isoformat(sep=" ", timespec="seconds") if n.created_at else "",
            }
            for n, pub_name in rows
        ]
    )


@router.post("", dependencies=[Depends(require_writable_license)])
def create_notice(
    req: CreateNoticeRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    notice = Notice(
        group_id=ctx.group_id,
        title=req.title.strip(),
        content=req.content.strip(),
        publisher_id=ctx.user.user_id,
        is_pinned=1 if req.pinned else 0,
    )
    db.add(notice)
    db.commit()
    db.refresh(notice)
    return ok(
        {
            "id": notice.id,
            "title": notice.title,
            "content": notice.content,
            "pinned": bool(notice.is_pinned),
            "publisherId": notice.publisher_id,
            "publisherName": ctx.user.real_name,
            "createdAt": notice.created_at.isoformat(sep=" ", timespec="seconds") if notice.created_at else "",
        },
        message="组内公告已发布",
    )


@router.delete("/{notice_id}", dependencies=[Depends(require_writable_license)])
def delete_notice(
    notice_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    notice = db.execute(
        select(Notice).where(Notice.id == notice_id, Notice.group_id == ctx.group_id)
    ).scalar_one_or_none()
    if notice is None:
        raise AppError(404, 40401, "公告不存在或不属于当前课题组")
    db.delete(notice)
    db.commit()
    return ok({"id": notice_id, "deleted": True}, message="公告已删除")

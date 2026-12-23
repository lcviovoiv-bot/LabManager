from __future__ import annotations

from datetime import date

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    TenantContext,
    get_tenant_context,
    require_roles,
    require_writable_license,
)
from app.core.database import get_db
from app.core.exceptions import ok
from app.services.achievement_service import AchievementService

router = APIRouter(prefix="/achievements", tags=["Achievements"])


class CreateAchievementRequest(BaseModel):
    type: str = Field(default="PAPER")
    title: str = Field(min_length=1, max_length=255)
    identifier: str | None = None
    authors: str | None = None
    venue: str | None = None
    publishDate: date | None = None
    projectId: int | None = None
    fileObjectKey: str | None = None


@router.post("", dependencies=[Depends(require_writable_license)])
def create_achievement(
    req: CreateAchievementRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = AchievementService.create_achievement(
        db=db,
        group_id=ctx.group_id,
        ach_type=req.type,
        title=req.title,
        identifier=req.identifier,
        authors=req.authors,
        venue=req.venue,
        publish_date=req.publishDate,
        project_id=req.projectId,
        file_object_key=req.fileObjectKey,
    )
    return ok(data)


@router.get("")
def list_achievements(
    type: str | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(AchievementService.list_achievements(db, ctx.group_id, ach_type=type))


@router.get("/check-duplicate")
def check_duplicate(
    identifier: str | None = None,
    title: str | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(AchievementService.check_duplicate(db, ctx.group_id, identifier=identifier, title=title))


@router.get("/export")
def export_achievements_csv(
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    csv_text = AchievementService.export_csv(db, ctx.group_id)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="achievements.csv"'},
    )

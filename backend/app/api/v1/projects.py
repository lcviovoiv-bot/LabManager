from __future__ import annotations

from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends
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
from app.services.project_service import ProjectService

router = APIRouter(tags=["Projects"])


class CreateProjectRequest(BaseModel):
    projectCode: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    sourceType: str = Field(default="VERTICAL")
    ownerId: int | None = None
    objective: str | None = None


class UpdateProjectStatusRequest(BaseModel):
    status: str


class LockExperimentDataRequest(BaseModel):
    batchLabel: str = Field(min_length=1, max_length=64)
    payloadText: str = Field(min_length=1)
    fileObjectKey: str | None = None


class UsageItem(BaseModel):
    materialId: int
    quantity: Decimal = Field(gt=0)
    unit: str | None = None


class SubmitProgressReportRequest(BaseModel):
    projectId: int
    period: str = Field(min_length=1, max_length=32)
    content: str = Field(min_length=1)
    usages: list[UsageItem] = Field(default_factory=list)


class CreateHandoverRequest(BaseModel):
    toUserId: int
    checklist: dict[str, Any] | None = None


@router.post("/projects", dependencies=[Depends(require_writable_license)])
def create_project(
    req: CreateProjectRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = ProjectService.create_project(
        db=db,
        group_id=ctx.group_id,
        owner_id=req.ownerId or ctx.user.user_id,
        project_code=req.projectCode,
        name=req.name,
        source_type=req.sourceType,
        objective=req.objective,
    )
    return ok(data)


@router.get("/projects")
def list_projects(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(ProjectService.list_projects(db, ctx.group_id))


@router.post("/projects/{project_id}/status", dependencies=[Depends(require_writable_license)])
def update_project_status(
    project_id: int,
    req: UpdateProjectStatusRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    return ok(ProjectService.transition_status(db, ctx.group_id, project_id, req.status))


@router.post("/projects/{project_id}/experiment-data", dependencies=[Depends(require_writable_license)])
def lock_experiment_data(
    project_id: int,
    req: LockExperimentDataRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(
        ProjectService.lock_experiment_data(
            db=db,
            group_id=ctx.group_id,
            project_id=project_id,
            uploader_id=ctx.user.user_id,
            batch_label=req.batchLabel,
            payload_text=req.payloadText,
            file_object_key=req.fileObjectKey,
        )
    )


@router.post("/progress-reports", dependencies=[Depends(require_writable_license)])
def submit_progress_report(
    req: SubmitProgressReportRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = ProjectService.submit_progress_report(
        db=db,
        group_id=ctx.group_id,
        author_id=ctx.user.user_id,
        project_id=req.projectId,
        period=req.period,
        content=req.content,
        usages=[{"materialId": u.materialId, "quantity": u.quantity} for u in req.usages],
    )
    return ok(data)


@router.post("/projects/{project_id}/handover", dependencies=[Depends(require_writable_license)])
def create_handover(
    project_id: int,
    req: CreateHandoverRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = ProjectService.create_handover(
        db=db,
        group_id=ctx.group_id,
        project_id=project_id,
        from_user_id=ctx.user.user_id,
        to_user_id=req.toUserId,
        checklist=req.checklist,
        actor_role=ctx.role_code,
    )
    return ok(data)


@router.post("/project-handovers/{handover_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_handover(
    handover_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    return ok(ProjectService.approve_handover(db, ctx.group_id, handover_id, ctx.user.user_id))

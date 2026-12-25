from __future__ import annotations

from datetime import date
from decimal import Decimal

from fastapi import APIRouter, Depends, Header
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
from app.services.stock_service import StockService

router = APIRouter(tags=["Stock"])


class CreateMaterialRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    baseUnit: str = Field(min_length=1, max_length=16)
    casNo: str | None = None
    brand: str | None = None
    specification: str | None = None
    packSize: Decimal = Field(default=Decimal("1.00"), gt=0)
    safetyStock: Decimal = Field(default=Decimal("0.00"), ge=0)
    hazardLevel: int = Field(default=0, ge=0, le=2)


class CreateBatchRequest(BaseModel):
    materialId: int
    initialQty: Decimal = Field(gt=0)
    expireDate: date
    location: str | None = None
    batchCode: str | None = None
    inDate: date | None = None


class DirectClaimRequest(BaseModel):
    materialId: int
    quantity: Decimal = Field(gt=0)
    idempotencyKey: str | None = Field(default=None, max_length=128)


@router.post("/materials", dependencies=[Depends(require_writable_license)])
def create_material(
    req: CreateMaterialRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = StockService.create_material(
        db=db,
        group_id=ctx.group_id,
        name=req.name,
        base_unit=req.baseUnit,
        cas_no=req.casNo,
        brand=req.brand,
        specification=req.specification,
        pack_size=req.packSize,
        safety_stock=req.safetyStock,
        hazard_level=req.hazardLevel,
    )
    return ok(data)


@router.get("/materials")
def list_materials(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(StockService.list_materials(db, ctx.group_id))


@router.post("/stock-batches", dependencies=[Depends(require_writable_license)])
def create_batch(
    req: CreateBatchRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = StockService.create_batch(
        db=db,
        group_id=ctx.group_id,
        material_id=req.materialId,
        initial_qty=req.initialQty,
        expire_date=req.expireDate,
        location=req.location,
        batch_code=req.batchCode,
        in_date=req.inDate,
    )
    return ok(data)


@router.get("/stock-batches")
def list_stock_batches(
    materialId: int | None = None,
    onlyAvailable: bool = False,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(StockService.list_batches(db, ctx.group_id, material_id=materialId, only_available=onlyAvailable))


@router.get("/stock-batches/{batch_id}/label.svg")
def get_batch_label_svg(
    batch_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    svg = StockService.render_label_svg(db, ctx.group_id, batch_id)
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")


@router.post("/stock-usages/claim", dependencies=[Depends(require_writable_license)])
def direct_claim(
    req: DirectClaimRequest,
    idempotency_key_header: str | None = Header(default=None, alias="Idempotency-Key"),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = StockService.claim_with_idempotency(
        db=db,
        group_id=ctx.group_id,
        material_id=req.materialId,
        quantity=req.quantity,
        operator_id=ctx.user.user_id,
        idempotency_key=idempotency_key_header or req.idempotencyKey,
    )
    return ok(data)


@router.get("/stock-usages/pending-reconcile")
def list_pending_reconcile(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(StockService.list_pending_reconcile(db, ctx.group_id))


class ReconcileUsageRequest(BaseModel):
    remark: str = Field(default="", max_length=255)
    adjustStock: bool = False
    mode: str | None = Field(default=None, max_length=32)


@router.post("/stock-usages/{usage_id}/reconcile", dependencies=[Depends(require_writable_license)])
def resolve_pending_reconcile(
    usage_id: int,
    req: ReconcileUsageRequest | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = StockService.resolve_pending_reconcile(
        db=db,
        group_id=ctx.group_id,
        usage_id=usage_id,
        operator_id=ctx.user.user_id,
        remark=(req.remark if req else ""),
        adjust_stock=(req.adjustStock if req else False),
        mode=(req.mode if req else None),
    )
    return ok(data, message="库存差异已盘点核销")


class ControlledClaimReviewRequest(BaseModel):
    reason: str = Field(default="", max_length=255)


@router.get("/stock-usages/pending-approval")
def list_pending_controlled_claims(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    op_filter = ctx.user.user_id if ctx.role_code == "MEMBER" else None
    return ok(StockService.list_pending_controlled_claims(db, ctx.group_id, operator_id=op_filter))


@router.post("/stock-usages/{usage_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_controlled_claim(
    usage_id: int,
    req: ControlledClaimReviewRequest | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = StockService.approve_controlled_claim(
        db=db,
        group_id=ctx.group_id,
        usage_id=usage_id,
        approver_id=ctx.user.user_id,
        comment=(req.reason if req else ""),
    )
    return ok(data, message="管控试剂领用审批已处理")


@router.post("/stock-usages/{usage_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_controlled_claim(
    usage_id: int,
    req: ControlledClaimReviewRequest | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = StockService.reject_controlled_claim(
        db=db,
        group_id=ctx.group_id,
        usage_id=usage_id,
        approver_id=ctx.user.user_id,
        reason=(req.reason if req else ""),
    )
    return ok(data, message="管控试剂领用已驳回")

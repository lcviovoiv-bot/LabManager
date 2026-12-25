from __future__ import annotations

from datetime import datetime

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
from app.core.exceptions import AppError, ok
from app.services.instrument_service import InstrumentService

router = APIRouter(tags=["Instruments"])


class CreateInstrumentRequest(BaseModel):
    assetCode: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=128)
    model: str | None = None
    location: str | None = None
    managerId: int | None = None
    visibility: str = Field(default="GROUP")
    needApproval: bool = Field(default=False)
    maxHoursOnce: int = Field(default=4, ge=1, le=72)


class CreateReservationRequest(BaseModel):
    instrumentId: int
    startTime: datetime
    endTime: datetime
    note: str | None = None


@router.post("/instruments", dependencies=[Depends(require_writable_license)])
def create_instrument(
    req: CreateInstrumentRequest,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    data = InstrumentService.create_instrument(
        db=db,
        group_id=ctx.group_id,
        manager_id=req.managerId or ctx.user.user_id,
        asset_code=req.assetCode,
        name=req.name,
        model=req.model,
        location=req.location,
        visibility=req.visibility,
        need_approval=req.needApproval,
        max_hours_once=req.maxHoursOnce,
    )
    return ok(data)


@router.get("/instruments")
def list_instruments(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(InstrumentService.list_visible_instruments(db, ctx.group_id))


class UpdateInstrumentStatusRequest(BaseModel):
    status: str = Field(min_length=1, max_length=24)


from app.models.ext import Instrument
from app.models.lab import Reservation


def _assert_instrument_manager_or_admin(db: Session, ctx: TenantContext, instrument_id: int) -> None:
    if ctx.role_code in ("PI", "GROUP_ADMIN"):
        return
    inst = db.get(Instrument, instrument_id)
    if inst is not None and inst.group_id == ctx.group_id and inst.manager_id == ctx.user.user_id:
        return
    raise AppError(403, 40301, "权限不足：仅课题组管理员或该仪器负责人可执行此操作")


def _assert_reservation_manager_or_admin(db: Session, ctx: TenantContext, resv_id: int) -> None:
    if ctx.role_code in ("PI", "GROUP_ADMIN"):
        return
    resv = db.get(Reservation, resv_id)
    if resv is not None:
        inst = db.get(Instrument, resv.instrument_id)
        if inst is not None and inst.group_id == ctx.group_id and inst.manager_id == ctx.user.user_id:
            return
    raise AppError(403, 40301, "权限不足：仅课题组管理员或该仪器负责人可审批预约")


@router.post("/instruments/{instrument_id}/status", dependencies=[Depends(require_writable_license)])
def update_instrument_status(
    instrument_id: int,
    req: UpdateInstrumentStatusRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    _assert_instrument_manager_or_admin(db, ctx, instrument_id)
    return ok(InstrumentService.update_instrument_status(db, ctx.group_id, instrument_id, req.status))


@router.post("/reservations", dependencies=[Depends(require_writable_license)])
def create_reservation(
    req: CreateReservationRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = InstrumentService.create_reservation(
        db=db,
        group_id=ctx.group_id,
        user_id=ctx.user.user_id,
        instrument_id=req.instrumentId,
        start_time=req.startTime,
        end_time=req.endTime,
        note=req.note,
    )
    return ok(data)


@router.get("/reservations")
def list_reservations(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(InstrumentService.list_reservations(db, ctx.group_id))


class RejectReservationRequest(BaseModel):
    reason: str = Field(default="")


@router.post("/reservations/{resv_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_reservation(
    resv_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    _assert_reservation_manager_or_admin(db, ctx, resv_id)
    return ok(InstrumentService.approve_reservation(db, ctx.group_id, resv_id, ctx.user.user_id))


@router.post("/reservations/{resv_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_reservation(
    resv_id: int,
    req: RejectReservationRequest | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    _assert_reservation_manager_or_admin(db, ctx, resv_id)
    return ok(
        InstrumentService.reject_reservation(
            db, ctx.group_id, resv_id, ctx.user.user_id, reason=(req.reason if req else "")
        )
    )


@router.post("/reservations/{resv_id}/check-in", dependencies=[Depends(require_writable_license)])
def check_in_reservation(
    resv_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(InstrumentService.check_in(db, ctx.group_id, resv_id, ctx.user.user_id))


@router.post("/reservations/{resv_id}/complete", dependencies=[Depends(require_writable_license)])
def complete_reservation(
    resv_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(
        InstrumentService.complete_or_cancel(
            db, ctx.group_id, resv_id, ctx.user.user_id, ctx.role_code, "COMPLETED"
        )
    )


@router.post("/reservations/{resv_id}/cancel", dependencies=[Depends(require_writable_license)])
def cancel_reservation(
    resv_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(
        InstrumentService.complete_or_cancel(
            db, ctx.group_id, resv_id, ctx.user.user_id, ctx.role_code, "CANCELLED"
        )
    )

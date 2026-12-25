from __future__ import annotations

import json
from datetime import date
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Depends, File, UploadFile
from fastapi.responses import Response
from pydantic import BaseModel, Field
from sqlalchemy import select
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
from app.models.finance import BudgetItem, Fund, PurchaseRequest
from app.services.budget_service import BudgetService
from app.services.finance_service import FinanceService
from app.services.purchase_service import PurchaseService, serialize_purchase

router = APIRouter(tags=["Finance"])


class CreateFundRequest(BaseModel):
    fundCode: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=255)
    sourceType: str = Field(default="VERTICAL")
    totalAmount: Decimal = Field(gt=0)
    startDate: date | None = None
    endDate: date | None = None


class CreateBudgetItemRequest(BaseModel):
    fundId: int
    category: str = Field(min_length=1, max_length=64)
    budgetAmount: Decimal = Field(gt=0)


class FreezeBudgetRequest(BaseModel):
    amount: Decimal = Field(gt=0)
    refType: str = Field(default="MANUAL")
    refId: int = Field(default=0)
    remark: str = Field(default="手动预算冻结")


class ApproveActionBody(BaseModel):
    reason: str = Field(default="")


class PurchaseStatusBody(BaseModel):
    status: str = Field(min_length=1, max_length=24)
    actualAmount: Decimal | None = Field(default=None, gt=0)
    reason: str = Field(default="")


class SubmitReimbursementRequest(BaseModel):
    budgetItemId: int
    purchaseId: int | None = None
    invoiceNo: str = Field(min_length=1, max_length=64)
    invoiceDate: date | None = None
    sellerName: str | None = None
    sourceChannel: str = Field(default="EINVOICE")
    amount: Decimal = Field(gt=0)


class RejectReimbursementRequest(BaseModel):
    reason: str = Field(default="")


class ReverseReimbursementRequest(BaseModel):
    reverseAmount: Decimal | None = Field(default=None, gt=0)
    reason: str = Field(default="学校财务退单/核减红字冲正")


class ReconcileMatchRequest(BaseModel):
    schoolRecords: list[dict[str, Any]]
    dayTolerance: int = Field(default=3, ge=0, le=30)


@router.post("/funds", dependencies=[Depends(require_writable_license)])
def create_fund(
    req: CreateFundRequest,
    ctx: TenantContext = Depends(require_permission("budget:manage")),
    db: Session = Depends(get_db),
):
    fund = FinanceService.create_fund(
        db=db,
        group_id=ctx.group_id,
        owner_id=ctx.user.user_id,
        fund_code=req.fundCode,
        name=req.name,
        source_type=req.sourceType,
        total_amount=req.totalAmount,
        start_date=req.startDate,
        end_date=req.endDate,
    )
    return ok(
        {
            "id": fund.id,
            "fundCode": fund.fund_code,
            "name": fund.name,
            "sourceType": fund.source_type,
            "totalAmount": float(fund.total_amount),
        }
    )


@router.get("/funds")
def list_funds(
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    rows = db.execute(select(Fund).where(Fund.group_id == ctx.group_id).order_by(Fund.id.desc())).scalars().all()
    return ok(
        [
            {
                "id": f.id,
                "fundCode": f.fund_code,
                "name": f.name,
                "sourceType": f.source_type,
                "totalAmount": float(f.total_amount),
            }
            for f in rows
        ]
    )


class PurchaseQuoteInput(BaseModel):
    supplierName: str = Field(min_length=1, max_length=255)
    quoteAmount: Decimal = Field(gt=0)
    isSelected: bool = False


class CreatePurchaseRequest(BaseModel):
    budgetItemId: int
    projectId: int | None = None
    purchaseType: str = Field(default="CONSUMABLE", min_length=1, max_length=32)
    estimatedAmount: Decimal = Field(gt=0)
    supplierName: str | None = Field(default=None, max_length=255)
    quotes: list[PurchaseQuoteInput] = Field(default_factory=list)


@router.post("/purchases", dependencies=[Depends(require_writable_license)])
def create_purchase(
    req: CreatePurchaseRequest,
    ctx: TenantContext = Depends(require_permission("purchase:apply")),
    db: Session = Depends(get_db),
):
    data = PurchaseService.create_purchase(
        db=db,
        group_id=ctx.group_id,
        applicant_id=ctx.user.user_id,
        budget_item_id=req.budgetItemId,
        project_id=req.projectId,
        purchase_type=req.purchaseType,
        estimated_amount=req.estimatedAmount,
        supplier_name=req.supplierName,
        quotes=[{"supplierName": q.supplierName, "quoteAmount": q.quoteAmount, "isSelected": q.isSelected} for q in req.quotes],
    )
    data["quoteCount"] = len(data["quotes"])
    return ok(data)


@router.get("/purchases")
def list_purchases(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    stmt = select(PurchaseRequest).where(PurchaseRequest.group_id == ctx.group_id)
    if ctx.role_code == "MEMBER":
        stmt = stmt.where(PurchaseRequest.applicant_id == ctx.user.user_id)
    rows = db.execute(stmt.order_by(PurchaseRequest.id.desc())).scalars().all()
    return ok([serialize_purchase(db, p) for p in rows])


@router.post("/purchases/{purchase_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_purchase(
    purchase_id: int,
    req: ApproveActionBody | None = None,
    ctx: TenantContext = Depends(require_permission("purchase:approve")),
    db: Session = Depends(get_db),
):
    return ok(
        PurchaseService.approve_purchase(
            db, ctx.group_id, purchase_id, ctx.user.user_id, comment=(req.reason if req else "")
        )
    )


@router.post("/purchases/{purchase_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_purchase(
    purchase_id: int,
    req: ApproveActionBody | None = None,
    ctx: TenantContext = Depends(require_permission("purchase:approve")),
    db: Session = Depends(get_db),
):
    return ok(
        PurchaseService.reject_purchase(
            db, ctx.group_id, purchase_id, ctx.user.user_id, reason=(req.reason if req else "")
        )
    )


@router.post("/purchases/{purchase_id}/status", dependencies=[Depends(require_writable_license)])
def transition_purchase_status(
    purchase_id: int,
    req: PurchaseStatusBody,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(
        PurchaseService.transition_status(
            db=db,
            group_id=ctx.group_id,
            purchase_id=purchase_id,
            target_status=req.status,
            operator_id=ctx.user.user_id,
            actor_role=ctx.role_code,
            applicant_id=ctx.user.user_id,
            actual_amount=req.actualAmount,
            reason=req.reason,
        ),
        message="采购状态已更新",
    )


@router.post("/budget-items", dependencies=[Depends(require_writable_license)])
def create_budget_item(
    req: CreateBudgetItemRequest,
    ctx: TenantContext = Depends(require_permission("budget:manage")),
    db: Session = Depends(get_db),
):
    data = FinanceService.create_budget_item(
        db=db,
        group_id=ctx.group_id,
        fund_id=req.fundId,
        category=req.category,
        budget_amount=req.budgetAmount,
    )
    return ok(data)


@router.get("/budget-items")
def list_budget_items(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    items = FinanceService.list_budget_items(db, ctx.group_id)
    if ctx.role_code == "MEMBER":
        return ok(
            [
                {"id": it["id"], "fundId": it["fundId"], "fundName": it["fundName"], "category": it["category"]}
                for it in items
            ]
        )
    return ok(items)


@router.get("/budget-items/{budget_item_id}/ledger")
def list_budget_ledger(
    budget_item_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    return ok(FinanceService.list_budget_ledger(db, ctx.group_id, budget_item_id))


@router.post("/budget-items/{budget_item_id}/freeze", dependencies=[Depends(require_writable_license)])
def freeze_budget(
    budget_item_id: int,
    req: FreezeBudgetRequest,
    ctx: TenantContext = Depends(require_permission("budget:manage")),
    db: Session = Depends(get_db),
):
    # Always force ref_type="MANUAL" to prevent forging PURCHASE ledger records
    item = BudgetService.freeze(
        db=db,
        group_id=ctx.group_id,
        budget_item_id=budget_item_id,
        amount=req.amount,
        ref_type="MANUAL",
        ref_id=req.refId,
        operator_id=ctx.user.user_id,
        remark=req.remark,
    )
    db.commit()
    return ok(
        {
            "id": item.id,
            "frozenAmount": float(item.frozen_amount),
            "usedAmount": float(item.used_amount),
            "version": item.version,
        }
    )


@router.post("/budget-items/{budget_item_id}/unfreeze", dependencies=[Depends(require_writable_license)])
def unfreeze_budget(
    budget_item_id: int,
    req: FreezeBudgetRequest,
    ctx: TenantContext = Depends(require_permission("budget:manage")),
    db: Session = Depends(get_db),
):
    # Always force ref_type="MANUAL" to prevent forging PURCHASE ledger records
    item = BudgetService.unfreeze(
        db=db,
        group_id=ctx.group_id,
        budget_item_id=budget_item_id,
        amount=req.amount,
        ref_type="MANUAL",
        ref_id=req.refId,
        operator_id=ctx.user.user_id,
        remark=req.remark or "手动解冻预算",
    )
    db.add(
        SysAuditLog(
            group_id=ctx.group_id,
            operator_id=ctx.user.user_id,
            action="BUDGET_MANUAL_UNFREEZE",
            resource_type="BUDGET_ITEM",
            resource_id=str(budget_item_id),
            detail=json.dumps({"amount": float(req.amount), "refType": "MANUAL", "refId": req.refId, "remark": req.remark}, ensure_ascii=False),
        )
    )
    db.commit()
    return ok(
        {
            "id": item.id,
            "frozenAmount": float(item.frozen_amount),
            "usedAmount": float(item.used_amount),
            "version": item.version,
        }
    )


@router.post("/reimbursements/parse-voucher", dependencies=[Depends(require_writable_license)])
async def parse_voucher(
    file: UploadFile = File(...),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    _ = ctx  # Ensures authenticated group member
    raw = await file.read()
    data = FinanceService.parse_voucher(db, file.filename or "", raw)
    return ok(data)


@router.post("/reimbursements", dependencies=[Depends(require_writable_license)])
def submit_reimbursement(
    req: SubmitReimbursementRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = FinanceService.submit_reimbursement(
        db=db,
        group_id=ctx.group_id,
        applicant_id=ctx.user.user_id,
        budget_item_id=req.budgetItemId,
        invoice_no=req.invoiceNo,
        amount=req.amount,
        seller_name=req.sellerName,
        invoice_date=req.invoiceDate,
        source_channel=req.sourceChannel,
        purchase_id=req.purchaseId,
    )
    return ok(data)


@router.get("/reimbursements")
def list_reimbursements(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    applicant_filter = ctx.user.user_id if ctx.role_code == "MEMBER" else None
    return ok(FinanceService.list_reimbursements(db, ctx.group_id, applicant_id=applicant_filter))


@router.post("/reimbursements/{reimb_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_reimbursement(
    reimb_id: int,
    ctx: TenantContext = Depends(require_permission("reimbursement:approve")),
    db: Session = Depends(get_db),
):
    data = FinanceService.approve_reimbursement(db, ctx.group_id, reimb_id, ctx.user.user_id)
    return ok(data)


@router.post("/reimbursements/{reimb_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_reimbursement(
    reimb_id: int,
    req: RejectReimbursementRequest,
    ctx: TenantContext = Depends(require_permission("reimbursement:approve")),
    db: Session = Depends(get_db),
):
    data = FinanceService.reject_reimbursement(db, ctx.group_id, reimb_id, ctx.user.user_id, req.reason)
    return ok(data)


@router.post("/reimbursements/{reimb_id}/cancel", dependencies=[Depends(require_writable_license)])
def cancel_reimbursement(
    reimb_id: int,
    req: RejectReimbursementRequest = RejectReimbursementRequest(),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = FinanceService.cancel_reimbursement(db, ctx.group_id, reimb_id, ctx.user.user_id, req.reason)
    return ok(data)


@router.post("/reimbursements/{reimb_id}/mark-paid", dependencies=[Depends(require_writable_license)])
def mark_reimbursement_paid(
    reimb_id: int,
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    data = FinanceService.mark_paid_by_school(db, ctx.group_id, reimb_id, ctx.user.user_id)
    return ok(data)


@router.post("/reimbursements/{reimb_id}/reverse", dependencies=[Depends(require_writable_license)])
def reverse_reimbursement(
    reimb_id: int,
    req: ReverseReimbursementRequest,
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    data = FinanceService.reverse_reimbursement(
        db=db,
        group_id=ctx.group_id,
        reimb_id=reimb_id,
        operator_id=ctx.user.user_id,
        reverse_amount=req.reverseAmount,
        reason=req.reason,
    )
    return ok(data)


@router.get("/reimbursements/reconcile-export")
def export_reconcile_csv(
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    db.add(
        SysAuditLog(
            group_id=ctx.group_id,
            operator_id=ctx.user.user_id,
            action="REIMBURSEMENT_RECONCILE_EXPORT",
            resource_type="REIMBURSEMENT",
            detail=json.dumps({"exportBy": ctx.user.username}, ensure_ascii=False),
        )
    )
    db.commit()
    csv_text = FinanceService.export_shadow_ledger_csv(db, ctx.group_id)
    return Response(
        content=csv_text.encode("utf-8"),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": 'attachment; filename="shadow_reconcile.csv"'},
    )


@router.post("/reimbursements/reconcile-match")
def reconcile_match(
    req: ReconcileMatchRequest,
    ctx: TenantContext = Depends(require_roles("PI", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    data = FinanceService.reconcile_with_school(db, ctx.group_id, req.schoolRecords, req.dayTolerance)
    return ok(data)

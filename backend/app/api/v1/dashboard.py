from __future__ import annotations

import csv
import io
import zipfile
from datetime import date, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from fastapi.responses import Response
from pydantic import BaseModel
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
from app.models.core import SysGroupMember, SysRole, SysUser
from app.models.ext import Achievement
from app.models.finance import BudgetItem, BudgetLedger, Fund, PurchaseRequest, Reimbursement
from app.models.lab import Material, ProgressReport, Project, StockBatch, StockUsage
from app.services.budget_service import BudgetService
from app.services.finance_service import FinanceService
from app.utils.csv_safe import sanitize_csv_row

router = APIRouter(tags=["Dashboard & Archive"])


class ApprovalActionRequest(BaseModel):
    reason: str = ""


@router.get("/dashboard/summary")
def dashboard_summary(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    gid = ctx.group_id
    pending_approvals: list[dict] = []

    reimb_rows = db.execute(
        select(Reimbursement, SysUser)
        .join(SysUser, SysUser.id == Reimbursement.applicant_id)
        .where(Reimbursement.group_id == gid, Reimbursement.status == "PENDING")
        .order_by(Reimbursement.id.desc())
        .limit(20)
    ).all()
    for r, u in reimb_rows:
        pending_approvals.append(
            {
                "taskId": f"REIMB-{r.id}",
                "bizType": "REIMBURSEMENT",
                "refId": r.id,
                "applicantName": u.real_name,
                "amount": float(r.amount),
                "createdAt": r.created_at.isoformat(sep=" ", timespec="seconds") if r.created_at else "",
            }
        )

    pr_rows = db.execute(
        select(PurchaseRequest, SysUser)
        .join(SysUser, SysUser.id == PurchaseRequest.applicant_id)
        .where(PurchaseRequest.group_id == gid, PurchaseRequest.status == "PENDING")
        .order_by(PurchaseRequest.id.desc())
        .limit(20)
    ).all()
    for p, u in pr_rows:
        pending_approvals.append(
            {
                "taskId": f"PURCHASE-{p.id}",
                "bizType": "PURCHASE",
                "refId": p.id,
                "applicantName": u.real_name,
                "amount": float(p.estimated_amount),
                "createdAt": p.created_at.isoformat(sep=" ", timespec="seconds") if p.created_at else "",
            }
        )

    budget_alerts = [
        item for item in FinanceService.list_budget_items(db, gid) if float(item.get("executionRatePct") or 0) >= 80.0
    ]

    mat_rows = db.execute(select(Material).where(Material.group_id == gid)).scalars().all()
    low_stock_alerts: list[dict] = []
    for m in mat_rows:
        rem = db.execute(
            select(func.coalesce(func.sum(StockBatch.remaining_qty), 0)).where(
                StockBatch.group_id == gid,
                StockBatch.material_id == m.id,
                StockBatch.status == 1,
            )
        ).scalar_one()
        if Decimal(str(rem)) < Decimal(str(m.safety_stock or 0)):
            low_stock_alerts.append(
                {
                    "materialId": m.id,
                    "name": m.name,
                    "remaining": float(rem),
                    "safetyStock": float(m.safety_stock or 0),
                    "baseUnit": m.base_unit,
                }
            )

    cutoff = date.today() + timedelta(days=30)
    exp_rows = db.execute(
        select(StockBatch, Material)
        .join(Material, Material.id == StockBatch.material_id)
        .where(
            StockBatch.group_id == gid,
            StockBatch.status == 1,
            StockBatch.remaining_qty > 0,
            StockBatch.expire_date <= cutoff,
        )
        .order_by(StockBatch.expire_date.asc())
        .limit(20)
    ).all()
    expiring_batches = [
        {
            "batchId": b.id,
            "batchCode": b.batch_code,
            "materialName": m.name,
            "remainingQty": float(b.remaining_qty),
            "expireDate": b.expire_date.isoformat(),
        }
        for b, m in exp_rows
    ]

    pending_reconcile_count = int(
        db.execute(
            select(func.count(StockUsage.id)).where(
                StockUsage.group_id == gid,
                StockUsage.usage_status == "PENDING_RECONCILE",
            )
        ).scalar_one()
    )

    rep_rows = db.execute(
        select(ProgressReport, Project, SysUser)
        .join(Project, Project.id == ProgressReport.project_id)
        .join(SysUser, SysUser.id == ProgressReport.author_id)
        .where(ProgressReport.group_id == gid)
        .order_by(ProgressReport.id.desc())
        .limit(10)
    ).all()
    recent_reports = [
        {
            "id": rep.id,
            "projectId": proj.id,
            "projectName": proj.name,
            "authorName": u.real_name,
            "period": rep.period,
        }
        for rep, proj, u in rep_rows
    ]

    return ok(
        {
            "pendingApprovals": pending_approvals,
            "budgetAlerts": budget_alerts,
            "lowStockAlerts": low_stock_alerts,
            "expiringBatches": expiring_batches,
            "pendingReconcileCount": pending_reconcile_count,
            "recentReports": recent_reports,
        }
    )


def _dispatch_approval(
    db: Session,
    ctx: TenantContext,
    task_id: str,
    approve: bool,
    reason: str = "",
) -> dict:
    raw = str(task_id).strip().upper()
    if raw.startswith("REIMB-"):
        rid = int(raw.split("-", 1)[1])
        if approve:
            return FinanceService.approve_reimbursement(db, ctx.group_id, rid, ctx.user.user_id)
        return FinanceService.reject_reimbursement(db, ctx.group_id, rid, ctx.user.user_id, reason)
    if raw.startswith("PURCHASE-"):
        pid = int(raw.split("-", 1)[1])
        pr = db.execute(
            select(PurchaseRequest).where(PurchaseRequest.id == pid, PurchaseRequest.group_id == ctx.group_id)
        ).scalar_one_or_none()
        if pr is None:
            raise AppError(404, 40401, "采购申请不存在或不属于当前课题组")
        if pr.status != "PENDING":
            raise AppError(409, 40901, f"当前采购单状态为 {pr.status}，无法重复审批")
        if approve:
            BudgetService.freeze(
                db=db,
                group_id=ctx.group_id,
                budget_item_id=pr.budget_item_id,
                amount=Decimal(str(pr.estimated_amount)),
                ref_type="PURCHASE",
                ref_id=pr.id,
                operator_id=ctx.user.user_id,
                remark=f"采购单 #{pr.id} 审批冻结",
            )
            pr.status = "APPROVED"
        else:
            pr.status = "REJECTED"
        db.commit()
        return {"id": pr.id, "status": pr.status}
    if raw.isdigit():
        rid = int(raw)
        if approve:
            return FinanceService.approve_reimbursement(db, ctx.group_id, rid, ctx.user.user_id)
        return FinanceService.reject_reimbursement(db, ctx.group_id, rid, ctx.user.user_id, reason)
    raise AppError(400, 40001, f"无法识别的审批任务编号: {task_id}")


@router.post("/approvals/tasks/{task_id}/approve", dependencies=[Depends(require_writable_license)])
def approve_task(
    task_id: str,
    req: ApprovalActionRequest | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    data = _dispatch_approval(db, ctx, task_id, True, (req.reason if req else ""))
    return ok(data, message="审批通过")


@router.post("/approvals/tasks/{task_id}/reject", dependencies=[Depends(require_writable_license)])
def reject_task(
    task_id: str,
    req: ApprovalActionRequest | None = None,
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN", "FINANCE_ADMIN")),
    db: Session = Depends(get_db),
):
    data = _dispatch_approval(db, ctx, task_id, False, (req.reason if req else ""))
    return ok(data, message="已驳回")


def _to_csv_bytes(headers: list[str], rows: list[list]) -> bytes:
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(headers)
    for row in rows:
        writer.writerow(sanitize_csv_row(row))
    return ("\ufeff" + buf.getvalue()).encode("utf-8")


@router.get("/group/export-archive")
def export_group_archive(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    """M12 课题组全量数据归档导出 ZIP（License 只读模式下永久开放，防数据锁定）."""
    gid = ctx.group_id
    mem_rows = db.execute(
        select(SysGroupMember, SysUser, SysRole)
        .join(SysUser, SysUser.id == SysGroupMember.user_id)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .where(SysGroupMember.group_id == gid)
    ).all()
    projects = db.execute(select(Project).where(Project.group_id == gid)).scalars().all()
    reports = db.execute(select(ProgressReport).where(ProgressReport.group_id == gid)).scalars().all()
    funds = db.execute(select(Fund).where(Fund.group_id == gid)).scalars().all()
    budgets = db.execute(select(BudgetItem).where(BudgetItem.group_id == gid)).scalars().all()
    ledgers = db.execute(select(BudgetLedger).where(BudgetLedger.group_id == gid)).scalars().all()
    reimbs = db.execute(select(Reimbursement).where(Reimbursement.group_id == gid)).scalars().all()
    purchases = db.execute(select(PurchaseRequest).where(PurchaseRequest.group_id == gid)).scalars().all()
    materials = db.execute(select(Material).where(Material.group_id == gid)).scalars().all()
    batches = db.execute(select(StockBatch).where(StockBatch.group_id == gid)).scalars().all()
    achievements = db.execute(select(Achievement).where(Achievement.group_id == gid)).scalars().all()

    zip_buf = io.BytesIO()
    with zipfile.ZipFile(zip_buf, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
        zf.writestr(
            "members.csv",
            _to_csv_bytes(
                ["user_id", "username", "real_name", "role_code", "status"],
                [[u.id, u.username, u.real_name, r.role_code, m.status] for m, u, r in mem_rows],
            ),
        )
        zf.writestr(
            "projects.csv",
            _to_csv_bytes(
                ["id", "project_code", "name", "source_type", "status", "owner_id"],
                [[p.id, p.project_code, p.name, p.source_type, p.status, p.owner_id] for p in projects],
            ),
        )
        zf.writestr(
            "progress_reports.csv",
            _to_csv_bytes(
                ["id", "project_id", "author_id", "period", "content", "content_hash"],
                [[r.id, r.project_id, r.author_id, r.period, r.content, r.content_hash] for r in reports],
            ),
        )
        zf.writestr(
            "funds.csv",
            _to_csv_bytes(
                ["id", "fund_code", "name", "source_type", "total_amount"],
                [[f.id, f.fund_code, f.name, f.source_type, f.total_amount] for f in funds],
            ),
        )
        zf.writestr(
            "budget_items.csv",
            _to_csv_bytes(
                ["id", "fund_id", "category", "budget_amount", "frozen_amount", "used_amount"],
                [[b.id, b.fund_id, b.category, b.budget_amount, b.frozen_amount, b.used_amount] for b in budgets],
            ),
        )
        zf.writestr(
            "budget_ledger.csv",
            _to_csv_bytes(
                ["id", "budget_item_id", "biz_type", "ref_type", "ref_id", "amount", "balance_after", "remark"],
                [
                    [l.id, l.budget_item_id, l.biz_type, l.ref_type, l.ref_id, l.amount, l.balance_after, l.remark or ""]
                    for l in ledgers
                ],
            ),
        )
        zf.writestr(
            "reimbursements.csv",
            _to_csv_bytes(
                ["id", "budget_item_id", "invoice_no", "seller_name", "amount", "reversed_amount", "status"],
                [
                    [r.id, r.budget_item_id, r.invoice_no, r.seller_name or "", r.amount, r.reversed_amount, r.status]
                    for r in reimbs
                ],
            ),
        )
        zf.writestr(
            "purchases.csv",
            _to_csv_bytes(
                ["id", "budget_item_id", "purchase_type", "supplier_name", "estimated_amount", "actual_amount", "status"],
                [
                    [p.id, p.budget_item_id, p.purchase_type, p.supplier_name or "", p.estimated_amount, p.actual_amount or "", p.status]
                    for p in purchases
                ],
            ),
        )
        zf.writestr(
            "materials.csv",
            _to_csv_bytes(
                ["id", "name", "cas_no", "brand", "base_unit", "safety_stock", "hazard_level"],
                [[m.id, m.name, m.cas_no or "", m.brand or "", m.base_unit, m.safety_stock, m.hazard_level] for m in materials],
            ),
        )
        zf.writestr(
            "stock_batches.csv",
            _to_csv_bytes(
                ["id", "material_id", "batch_code", "initial_qty", "remaining_qty", "location", "expire_date", "status"],
                [
                    [b.id, b.material_id, b.batch_code, b.initial_qty, b.remaining_qty, b.location or "", b.expire_date, b.status]
                    for b in batches
                ],
            ),
        )
        zf.writestr(
            "achievements.csv",
            _to_csv_bytes(
                ["id", "type", "title", "identifier", "authors", "venue", "publish_date"],
                [
                    [a.id, a.type, a.title, a.identifier or "", a.authors or "", a.venue or "", a.publish_date or ""]
                    for a in achievements
                ],
            ),
        )

    return Response(
        content=zip_buf.getvalue(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="group-{gid}-archive.zip"'},
    )

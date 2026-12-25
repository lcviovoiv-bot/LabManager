from __future__ import annotations

import csv
import hashlib
import io
import json
import os
import tempfile
import zipfile
from datetime import date, datetime, timezone, timedelta
from decimal import Decimal

from fastapi import APIRouter, Depends
from fastapi.responses import FileResponse, Response
from starlette.background import BackgroundTask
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
from app.models.core import Notice, SysAuditLog, SysGroupMember, SysRole, SysUser
from app.models.ext import Achievement, FileObject, FileVersion, Instrument
from app.models.finance import BudgetItem, BudgetLedger, Fund, PurchaseQuote, PurchaseRequest, Reimbursement
from app.models.lab import ExperimentData, Material, ProgressReport, Project, ProjectHandover, Reservation, StockBatch, StockUsage
from app.services.approval_service import ApprovalService
from app.services.finance_service import FinanceService
from app.services.purchase_service import PurchaseService
from app.utils.csv_safe import sanitize_csv_row
from app.utils.time_util import today_business_date

router = APIRouter(tags=["Dashboard & Archive"])


class ApprovalActionRequest(BaseModel):
    reason: str = ""


@router.get("/dashboard/summary")
def dashboard_summary(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    gid = ctx.group_id
    today = today_business_date()
    pending_approvals: list[dict] = []

    # Management/approver roles only see OTHER applicants' pending items (never expose others' amounts to MEMBERs,
    # and never list an approver's own submissions because self-approval is forbidden)
    if ctx.role_code in ("PI", "GROUP_ADMIN", "FINANCE_ADMIN"):
        reimb_rows = db.execute(
            select(Reimbursement, SysUser)
            .join(SysUser, SysUser.id == Reimbursement.applicant_id)
            .where(
                Reimbursement.group_id == gid,
                Reimbursement.status == "PENDING",
                Reimbursement.applicant_id != ctx.user.user_id,
            )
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
            .where(
                PurchaseRequest.group_id == gid,
                PurchaseRequest.status == "PENDING",
                PurchaseRequest.applicant_id != ctx.user.user_id,
            )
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

    # Caller's own pending submissions (safe for all roles to view)
    my_reimbs = db.execute(
        select(Reimbursement).where(
            Reimbursement.group_id == gid,
            Reimbursement.applicant_id == ctx.user.user_id,
            Reimbursement.status.in_(("PENDING", "APPROVED")),
        ).limit(10)
    ).scalars().all()
    my_purchases = db.execute(
        select(PurchaseRequest).where(
            PurchaseRequest.group_id == gid,
            PurchaseRequest.applicant_id == ctx.user.user_id,
            PurchaseRequest.status.in_(("PENDING", "APPROVED", "ORDERED", "ARRIVED")),
        ).limit(10)
    ).scalars().all()
    my_submissions = [
        {"bizType": "REIMBURSEMENT", "refId": r.id, "amount": float(r.amount), "status": r.status}
        for r in my_reimbs
    ] + [
        {"bizType": "PURCHASE", "refId": p.id, "amount": float(p.estimated_amount), "status": p.status}
        for p in my_purchases
    ]

    # Budget alerts only expose sensitive financial figures to roles permitted to view budgets
    can_view_budget = ctx.role_code in ("PI", "FINANCE_ADMIN", "GROUP_ADMIN")
    budget_alerts = (
        [
            item
            for item in FinanceService.list_budget_items(db, gid)
            if float(item.get("executionRatePct") or 0) >= 80.0
        ]
        if can_view_budget
        else []
    )

    mat_rows = db.execute(select(Material).where(Material.group_id == gid)).scalars().all()
    rem_rows = db.execute(
        select(StockBatch.material_id, func.coalesce(func.sum(StockBatch.remaining_qty), 0))
        .where(
            StockBatch.group_id == gid,
            StockBatch.status == 1,
            StockBatch.expire_date >= today,
        )
        .group_by(StockBatch.material_id)
    ).all()
    rem_map = {int(mid): Decimal(str(total or 0)) for mid, total in rem_rows}
    low_stock_alerts: list[dict] = []
    for m in mat_rows:
        rem = rem_map.get(m.id, Decimal("0"))
        if rem < Decimal(str(m.safety_stock or 0)):
            low_stock_alerts.append(
                {
                    "materialId": m.id,
                    "name": m.name,
                    "remaining": float(rem),
                    "safetyStock": float(m.safety_stock or 0),
                    "baseUnit": m.base_unit,
                }
            )

    cutoff = today + timedelta(days=30)
    exp_rows = db.execute(
        select(StockBatch, Material)
        .join(Material, Material.id == StockBatch.material_id)
        .where(
            StockBatch.group_id == gid,
            StockBatch.status == 1,
            StockBatch.remaining_qty > 0,
            StockBatch.expire_date >= today,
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
            "mySubmissions": my_submissions,
            "budgetAlerts": budget_alerts,
            "lowStockAlerts": low_stock_alerts,
            "expiringBatches": expiring_batches,
            "pendingReconcileCount": pending_reconcile_count,
            "recentReports": recent_reports,
        }
    )


def _parse_id_suffix(raw: str, prefix: str, original: str) -> int:
    try:
        val = int(raw[len(prefix):])
        if val <= 0:
            raise ValueError("non-positive id")
        return val
    except (ValueError, IndexError):
        raise AppError(400, 40001, f"无法识别的审批任务编号: {original}")


def _dispatch_approval(
    db: Session,
    ctx: TenantContext,
    task_id: str,
    approve: bool,
    reason: str = "",
) -> dict:
    raw = str(task_id or "").strip().upper()
    if not raw:
        raise AppError(400, 40001, "审批任务编号不能为空")

    if raw.startswith("TASK-"):
        task_pk = _parse_id_suffix(raw, "TASK-", task_id)
        inst = ApprovalService.get_task_context(db, task_pk, ctx.group_id)
        raw = f"{inst.biz_type}-{inst.biz_id}"
        if inst.biz_type == "REIMBURSEMENT":
            raw = f"REIMB-{inst.biz_id}"
        elif inst.biz_type == "PURCHASE":
            raw = f"PURCHASE-{inst.biz_id}"

    if raw.startswith("REIMB-"):
        rid = _parse_id_suffix(raw, "REIMB-", task_id)
        if approve:
            return FinanceService.approve_reimbursement(db, ctx.group_id, rid, ctx.user.user_id)
        return FinanceService.reject_reimbursement(db, ctx.group_id, rid, ctx.user.user_id, reason)
    if raw.startswith("PURCHASE-"):
        pid = _parse_id_suffix(raw, "PURCHASE-", task_id)
        if approve:
            return PurchaseService.approve_purchase(db, ctx.group_id, pid, ctx.user.user_id, comment=reason)
        return PurchaseService.reject_purchase(db, ctx.group_id, pid, ctx.user.user_id, reason)
    if raw.startswith("LEAVE-"):
        if ctx.role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "无权审批请假单，仅 PI 或课题组管理员可操作")
        lid = _parse_id_suffix(raw, "LEAVE-", task_id)
        from app.services.member_admin_service import LeaveService

        return LeaveService.review_leave(db, ctx.group_id, lid, ctx.user.user_id, approve, reason)
    if raw.startswith("RESERVATION-"):
        if ctx.role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "无权审批仪器预约单，仅 PI 或课题组管理员可操作")
        rid = _parse_id_suffix(raw, "RESERVATION-", task_id)
        from app.services.instrument_service import InstrumentService

        if approve:
            return InstrumentService.approve_reservation(db, ctx.group_id, rid, ctx.user.user_id, comment=reason)
        return InstrumentService.reject_reservation(db, ctx.group_id, rid, ctx.user.user_id, reason=reason)
    if raw.startswith("HANDOVER-"):
        if ctx.role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "无权审批课题交接单，仅 PI 或课题组管理员可操作")
        hid = _parse_id_suffix(raw, "HANDOVER-", task_id)
        from app.services.project_service import ProjectService

        if approve:
            return ProjectService.approve_handover(db, ctx.group_id, hid, ctx.user.user_id, comment=reason)
        return ProjectService.reject_handover(db, ctx.group_id, hid, ctx.user.user_id, reason=reason)
    if raw.startswith("STOCK_CLAIM-"):
        if ctx.role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "无权审批管控试剂领用单，仅 PI 或课题组管理员可操作")
        uid = _parse_id_suffix(raw, "STOCK_CLAIM-", task_id)
        from app.services.stock_service import StockService

        if approve:
            return StockService.approve_controlled_claim(db, ctx.group_id, uid, ctx.user.user_id, comment=reason)
        return StockService.reject_controlled_claim(db, ctx.group_id, uid, ctx.user.user_id, reason=reason)
    if raw.isascii() and raw.isdigit():
        rid = int(raw)
        if rid <= 0:
            raise AppError(400, 40001, f"无法识别的审批任务编号: {task_id}")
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
    ctx: TenantContext = Depends(require_roles("PI", "GROUP_ADMIN")),
    db: Session = Depends(get_db),
):
    """M12 课题组全量数据归档导出 ZIP（仅 PI/GROUP_ADMIN；License 只读模式下永久开放，含二进制文件与完整性清单）."""
    gid = ctx.group_id
    mem_rows = db.execute(
        select(SysGroupMember, SysUser, SysRole)
        .join(SysUser, SysUser.id == SysGroupMember.user_id)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .where(SysGroupMember.group_id == gid)
    ).all()
    projects = db.execute(select(Project).where(Project.group_id == gid)).scalars().all()
    reports = db.execute(select(ProgressReport).where(ProgressReport.group_id == gid)).scalars().all()
    exp_data = db.execute(select(ExperimentData).where(ExperimentData.group_id == gid)).scalars().all()
    funds = db.execute(select(Fund).where(Fund.group_id == gid)).scalars().all()
    budgets = db.execute(select(BudgetItem).where(BudgetItem.group_id == gid)).scalars().all()
    ledgers = db.execute(select(BudgetLedger).where(BudgetLedger.group_id == gid)).scalars().all()
    reimbs = db.execute(select(Reimbursement).where(Reimbursement.group_id == gid)).scalars().all()
    purchases = db.execute(select(PurchaseRequest).where(PurchaseRequest.group_id == gid)).scalars().all()
    quotes = db.execute(
        select(PurchaseQuote).join(PurchaseRequest, PurchaseRequest.id == PurchaseQuote.purchase_id).where(
            PurchaseRequest.group_id == gid
        )
    ).scalars().all()
    materials = db.execute(select(Material).where(Material.group_id == gid)).scalars().all()
    batches = db.execute(select(StockBatch).where(StockBatch.group_id == gid)).scalars().all()
    usages = db.execute(select(StockUsage).where(StockUsage.group_id == gid)).scalars().all()
    achievements = db.execute(select(Achievement).where(Achievement.group_id == gid)).scalars().all()
    instruments = db.execute(select(Instrument).where(Instrument.group_id == gid)).scalars().all()
    reservations = db.execute(select(Reservation).where(Reservation.group_id == gid)).scalars().all()
    notices = db.execute(select(Notice).where(Notice.group_id == gid)).scalars().all()
    handovers = db.execute(select(ProjectHandover).where(ProjectHandover.group_id == gid)).scalars().all()
    audit_logs = db.execute(select(SysAuditLog).where(SysAuditLog.group_id == gid)).scalars().all()

    csv_entries: dict[str, bytes] = {
        "members.csv": _to_csv_bytes(
            ["user_id", "username", "real_name", "role_code", "status"],
            [[u.id, u.username, u.real_name, r.role_code, m.status] for m, u, r in mem_rows],
        ),
        "projects.csv": _to_csv_bytes(
            ["id", "project_code", "name", "source_type", "status", "owner_id"],
            [[p.id, p.project_code, p.name, p.source_type, p.status, p.owner_id] for p in projects],
        ),
        "progress_reports.csv": _to_csv_bytes(
            ["id", "project_id", "author_id", "period", "content", "content_hash", "mentor_comment", "score"],
            [
                [r.id, r.project_id, r.author_id, r.period, r.content, r.content_hash, r.mentor_comment or "", r.score or ""]
                for r in reports
            ],
        ),
        "experiment_data.csv": _to_csv_bytes(
            ["id", "project_id", "batch_label", "content_hash", "payload_text", "is_locked", "uploader_id"],
            [
                [e.id, e.project_id, e.batch_label, f"sha256:{e.content_hash}", e.payload_text or "", e.is_locked, e.uploader_id]
                for e in exp_data
            ],
        ),
        "funds.csv": _to_csv_bytes(
            ["id", "fund_code", "name", "source_type", "total_amount"],
            [[f.id, f.fund_code, f.name, f.source_type, f.total_amount] for f in funds],
        ),
        "budget_items.csv": _to_csv_bytes(
            ["id", "fund_id", "category", "budget_amount", "frozen_amount", "used_amount"],
            [[b.id, b.fund_id, b.category, b.budget_amount, b.frozen_amount, b.used_amount] for b in budgets],
        ),
        "budget_ledger.csv": _to_csv_bytes(
            ["id", "budget_item_id", "biz_type", "ref_type", "ref_id", "amount", "balance_after", "remark"],
            [[l.id, l.budget_item_id, l.biz_type, l.ref_type, l.ref_id, l.amount, l.balance_after, l.remark or ""] for l in ledgers],
        ),
        "reimbursements.csv": _to_csv_bytes(
            ["id", "budget_item_id", "purchase_id", "invoice_no", "seller_name", "amount", "reversed_amount", "status"],
            [
                [r.id, r.budget_item_id, r.purchase_id or "", r.invoice_no, r.seller_name or "", r.amount, r.reversed_amount, r.status]
                for r in reimbs
            ],
        ),
        "purchases.csv": _to_csv_bytes(
            ["id", "budget_item_id", "purchase_type", "supplier_name", "estimated_amount", "actual_amount", "status", "freeze_released"],
            [
                [
                    p.id,
                    p.budget_item_id,
                    p.purchase_type,
                    p.supplier_name or "",
                    p.estimated_amount,
                    p.actual_amount or "",
                    p.status,
                    p.freeze_released,
                ]
                for p in purchases
            ],
        ),
        "purchase_quotes.csv": _to_csv_bytes(
            ["id", "purchase_id", "supplier_name", "quote_amount", "is_selected"],
            [[q.id, q.purchase_id, q.supplier_name, q.quote_amount, q.is_selected] for q in quotes],
        ),
        "materials.csv": _to_csv_bytes(
            ["id", "name", "cas_no", "brand", "base_unit", "safety_stock", "hazard_level"],
            [[m.id, m.name, m.cas_no or "", m.brand or "", m.base_unit, m.safety_stock, m.hazard_level] for m in materials],
        ),
        "stock_batches.csv": _to_csv_bytes(
            ["id", "material_id", "batch_code", "initial_qty", "remaining_qty", "location", "expire_date", "status"],
            [
                [b.id, b.material_id, b.batch_code, b.initial_qty, b.remaining_qty, b.location or "", b.expire_date, b.status]
                for b in batches
            ],
        ),
        "stock_usages.csv": _to_csv_bytes(
            ["id", "material_id", "batch_id", "quantity", "source", "usage_status", "operator_id"],
            [[u.id, u.material_id, u.batch_id or "", u.quantity, u.source, u.usage_status, u.operator_id] for u in usages],
        ),
        "achievements.csv": _to_csv_bytes(
            ["id", "type", "title", "identifier", "authors", "venue", "publish_date"],
            [
                [a.id, a.type, a.title, a.identifier or "", a.authors or "", a.venue or "", a.publish_date or ""]
                for a in achievements
            ],
        ),
        "instruments.csv": _to_csv_bytes(
            ["id", "asset_code", "name", "model", "location", "visibility", "status"],
            [[i.id, i.asset_code, i.name, i.model or "", i.location or "", i.visibility, i.status] for i in instruments],
        ),
        "reservations.csv": _to_csv_bytes(
            ["id", "instrument_id", "user_id", "start_time", "end_time", "status"],
            [[r.id, r.instrument_id, r.user_id, r.start_time.isoformat(), r.end_time.isoformat(), r.status] for r in reservations],
        ),
        "notices.csv": _to_csv_bytes(
            ["id", "title", "content", "publisher_id", "created_at"],
            [[n.id, n.title, n.content, n.publisher_id, n.created_at.isoformat()] for n in notices],
        ),
        "project_handovers.csv": _to_csv_bytes(
            ["id", "project_id", "from_user_id", "to_user_id", "status"],
            [[h.id, h.project_id, h.from_user_id, h.to_user_id, h.status] for h in handovers],
        ),
        "audit_logs.csv": _to_csv_bytes(
            ["id", "operator_id", "action", "resource_type", "resource_id", "detail", "created_at"],
            [
                [a.id, a.operator_id or "", a.action, a.resource_type, a.resource_id or "", a.detail or "", a.created_at.isoformat()]
                for a in audit_logs
            ],
        ),
    }

    # Stream CSVs and current-version binary files directly into a temp ZIP file to avoid 500MB RAM OOM
    from app.services.file_service import _storage_root

    storage_root = _storage_root().resolve()
    total_bytes = 0
    files_included = 0
    max_archive_bytes = 500 * 1024 * 1024
    sha256_map: dict[str, str] = {
        name: hashlib.sha256(content).hexdigest() for name, content in csv_entries.items()
    }
    file_objs = db.execute(
        select(FileObject, FileVersion)
        .join(
            FileVersion,
            (FileVersion.file_id == FileObject.id) & (FileVersion.version_no == FileObject.current_version),
        )
        .where(FileObject.group_id == gid, FileObject.is_deleted == 0)
    ).all()

    fd, tmp_zip_path = tempfile.mkstemp(prefix=f"lm-archive-g{gid}-", suffix=".zip")
    os.close(fd)
    try:
        with zipfile.ZipFile(tmp_zip_path, mode="w", compression=zipfile.ZIP_DEFLATED) as zf:
            for name, content in csv_entries.items():
                zf.writestr(name, content)
            for fobj, ver in file_objs:
                if total_bytes >= max_archive_bytes:
                    break
                p = (storage_root / ver.object_key).resolve()
                if not p.is_relative_to(storage_root):
                    continue
                if p.exists() and p.is_file():
                    fsize = p.stat().st_size
                    if total_bytes + fsize > max_archive_bytes:
                        continue
                    safe_archive_name = f"files/{fobj.id}_v{fobj.current_version}_{PathName(fobj.file_name)}"
                    h = hashlib.sha256()
                    with p.open("rb") as fp:
                        while True:
                            chunk = fp.read(1024 * 1024)
                            if not chunk:
                                break
                            h.update(chunk)
                    zf.write(p, arcname=safe_archive_name)
                    sha256_map[safe_archive_name] = h.hexdigest()
                    total_bytes += fsize
                    files_included += 1

            manifest = {
                "groupId": gid,
                "exportedAt": datetime.now(timezone.utc).isoformat(),
                "exportedBy": ctx.user.username,
                "entryCount": len(sha256_map),
                "filesIncluded": files_included,
                "sha256": dict(sorted(sha256_map.items())),
            }
            zf.writestr("manifest.json", json.dumps(manifest, ensure_ascii=False, indent=2).encode("utf-8"))
    except Exception:
        try:
            os.unlink(tmp_zip_path)
        except OSError:
            pass
        raise

    db.add(
        SysAuditLog(
            group_id=gid,
            operator_id=ctx.user.user_id,
            action="GROUP_ARCHIVE_EXPORT",
            resource_type="GROUP_ARCHIVE",
            resource_id=str(gid),
            detail=json.dumps({"filesIncluded": files_included, "totalBytes": total_bytes}, ensure_ascii=False),
        )
    )
    db.commit()

    return FileResponse(
        path=tmp_zip_path,
        media_type="application/zip",
        filename=f"group-{gid}-archive.zip",
        background=BackgroundTask(lambda path=tmp_zip_path: os.path.exists(path) and os.unlink(path)),
    )


def PathName(name: str) -> str:
    import pathlib

    cleaned = pathlib.Path(name or "unnamed.bin").name.replace("\n", "").replace("\r", "")
    return cleaned[:120] or "unnamed.bin"

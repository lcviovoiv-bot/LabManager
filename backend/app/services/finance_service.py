from __future__ import annotations

import csv
import io
import json
import re
import unicodedata
from datetime import date, datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models.core import SysAuditLog
from app.models.finance import BudgetItem, BudgetLedger, Fund, PurchaseQuote, PurchaseRequest, Reimbursement
from app.services.approval_service import ApprovalService
from app.services.budget_service import BudgetService, compute_available, q2
from app.services.purchase_service import (
    PURCHASE_REIMB_LINKABLE_STATUSES,
    compute_unreleased_purchase_freeze,
)
from app.utils.csv_safe import sanitize_csv_row
from app.utils.invoice_parser import parse_invoice_ofd_bytes, parse_invoice_pdf_bytes
from app.utils.reconcile_matcher import match_shadow_vs_school
ACTIVE_EXCLUDED_STATUSES = ("REJECTED", "REVERSED", "CANCELLED")


def normalize_invoice_no(invoice_no: str | None) -> str:
    """Normalize invoice number (NFKC + uppercase + strip spaces/hyphens/NO./# prefixes) to block bypass variants."""
    if not invoice_no:
        return ""
    s = unicodedata.normalize("NFKC", str(invoice_no)).strip().upper()
    s = re.sub(r"^(?:NO\.?|#|发票号码[:：]?)\s*", "", s)
    s = re.sub(r"[\s\-_]+", "", s)
    return s


def is_invoice_active(db: Session, invoice_no: str) -> bool:
    norm = normalize_invoice_no(invoice_no)
    if not norm:
        return False
    exists = db.execute(
        select(Reimbursement.id)
        .where(
            Reimbursement.invoice_no == norm,
            Reimbursement.status.notin_(ACTIVE_EXCLUDED_STATUSES),
        )
        .limit(1)
    ).scalar_one_or_none()
    return exists is not None


def serialize_budget_item(item: BudgetItem, fund_name: str) -> dict[str, Any]:
    budget_amt = q2(item.budget_amount)
    frozen_amt = q2(item.frozen_amount)
    used_amt = q2(item.used_amount)
    avail_amt = compute_available(item)
    exec_rate = (
        float(((frozen_amt + used_amt) / budget_amt * Decimal("100")).quantize(Decimal("0.01")))
        if budget_amt > Decimal("0.00")
        else 0.0
    )
    return {
        "id": item.id,
        "fundId": item.fund_id,
        "fundName": fund_name,
        "category": item.category,
        "budgetAmount": float(budget_amt),
        "frozenAmount": float(frozen_amt),
        "usedAmount": float(used_amt),
        "availableAmount": float(avail_amt),
        "executionRatePct": exec_rate,
        "version": item.version,
    }


def serialize_reimbursement(r: Reimbursement) -> dict[str, Any]:
    amt = q2(r.amount)
    rev = q2(r.reversed_amount or Decimal("0.00"))
    return {
        "id": r.id,
        "groupId": r.group_id,
        "budgetItemId": r.budget_item_id,
        "purchaseId": r.purchase_id,
        "applicantId": r.applicant_id,
        "invoiceNo": r.invoice_no,
        "invoiceDate": r.invoice_date.isoformat() if r.invoice_date else None,
        "sellerName": r.seller_name,
        "sourceChannel": r.source_channel,
        "amount": float(amt),
        "reversedAmount": float(rev),
        "netAmount": float(q2(amt - rev)),
        "status": r.status,
        "createdAt": r.created_at.isoformat() if r.created_at else None,
    }


class FinanceService:
    @staticmethod
    def create_fund(
        db: Session,
        group_id: int,
        owner_id: int,
        fund_code: str,
        name: str,
        source_type: str,
        total_amount: Decimal,
        start_date: date | None = None,
        end_date: date | None = None,
    ) -> Fund:
        total = q2(total_amount)
        if total <= Decimal("0.00"):
            raise AppError(400, 40001, "经费总额必须大于 0")
        if start_date is not None and end_date is not None and end_date < start_date:
            raise AppError(400, 40001, "经费结束日期不能早于开始日期")
        fund = Fund(
            group_id=group_id,
            fund_code=fund_code.strip(),
            name=name.strip(),
            source_type=source_type.strip().upper(),
            total_amount=total,
            owner_id=owner_id,
            start_date=start_date,
            end_date=end_date,
        )
        db.add(fund)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"经费编号 {fund_code} 在本课题组已存在")
        db.refresh(fund)
        return fund

    @staticmethod
    def create_budget_item(
        db: Session,
        group_id: int,
        fund_id: int,
        category: str,
        budget_amount: Decimal,
    ) -> dict[str, Any]:
        stmt = select(Fund).where(Fund.id == fund_id, Fund.group_id == group_id)
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
        fund = db.execute(stmt).scalar_one_or_none()
        if fund is None:
            raise AppError(404, 40401, "所属经费不存在或不属于当前课题组")

        amt = q2(budget_amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "科目预算金额必须大于 0")

        allocated = db.execute(
            select(func.coalesce(func.sum(BudgetItem.budget_amount), 0)).where(
                BudgetItem.group_id == group_id,
                BudgetItem.fund_id == fund_id,
            )
        ).scalar_one()
        if q2(allocated) + amt > q2(fund.total_amount):
            raise AppError(400, 40001, "各科目预算总额之和不可超过所属经费总额")

        item = BudgetItem(
            group_id=group_id,
            fund_id=fund_id,
            category=category.strip(),
            budget_amount=amt,
            frozen_amount=Decimal("0.00"),
            used_amount=Decimal("0.00"),
            version=0,
        )
        db.add(item)
        db.commit()
        db.refresh(item)
        return serialize_budget_item(item, fund.name)

    @staticmethod
    def list_budget_items(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(BudgetItem, Fund.name)
            .join(Fund, Fund.id == BudgetItem.fund_id)
            .where(BudgetItem.group_id == group_id)
            .order_by(BudgetItem.id.asc())
        ).all()
        return [serialize_budget_item(item, fname) for item, fname in rows]

    @staticmethod
    def list_budget_ledger(db: Session, group_id: int, budget_item_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(BudgetLedger)
            .where(
                BudgetLedger.group_id == group_id,
                BudgetLedger.budget_item_id == budget_item_id,
            )
            .order_by(BudgetLedger.id.asc())
        ).scalars().all()
        return [
            {
                "id": r.id,
                "budgetItemId": r.budget_item_id,
                "bizType": r.biz_type,
                "refType": r.ref_type,
                "refId": r.ref_id,
                "amount": float(q2(r.amount)),
                "balanceAfter": float(q2(r.balance_after)),
                "remark": r.remark,
                "operatorId": r.operator_id,
                "createdAt": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    @staticmethod
    def parse_voucher(db: Session, filename: str, raw_bytes: bytes) -> dict[str, Any]:
        if not raw_bytes:
            raise AppError(400, 40001, "上传的凭证文件为空")
        max_mb = get_settings().MAX_UPLOAD_MB
        if len(raw_bytes) > max_mb * 1024 * 1024:
            raise AppError(400, 40001, f"凭证文件大小超过 {max_mb}MB 限制")

        ext = (filename or "").lower().rsplit(".", 1)[-1] if "." in (filename or "") else ""
        if ext == "ofd":
            try:
                parsed = parse_invoice_ofd_bytes(raw_bytes)
            except Exception as exc:
                raise AppError(400, 40001, f"OFD 数电票解析失败：{exc}")
        elif ext == "pdf":
            try:
                parsed = parse_invoice_pdf_bytes(raw_bytes)
            except ImportError:
                # Fallback if pdfplumber is absent in minimal environments
                parsed = {
                    "channel": "EINVOICE",
                    "invoiceNo": None,
                    "amount": None,
                    "date": None,
                    "sellerName": None,
                    "confidence": 0.0,
                }
            except Exception as exc:
                raise AppError(400, 40001, f"PDF 电子发票解析失败：{exc}")
        elif ext in ("jpg", "jpeg", "png"):
            parsed = {
                "channel": "OCR",
                "invoiceNo": None,
                "amount": None,
                "date": None,
                "sellerName": None,
                "confidence": 0.0,
            }
        else:
            raise AppError(400, 40001, "仅支持 PDF / OFD 电子发票或 JPG / PNG 凭证图片")

        inv_no = parsed.get("invoiceNo")
        parsed["duplicateWarning"] = is_invoice_active(db, inv_no) if inv_no else False
        return parsed

    @staticmethod
    def submit_reimbursement(
        db: Session,
        group_id: int,
        applicant_id: int,
        budget_item_id: int,
        invoice_no: str,
        amount: Decimal,
        seller_name: str | None = None,
        invoice_date: date | None = None,
        source_channel: str = "EINVOICE",
        purchase_id: int | None = None,
    ) -> dict[str, Any]:
        inv = normalize_invoice_no(invoice_no)
        if not inv:
            raise AppError(400, 40001, "发票号码不能为空")
        amt = q2(amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "报销金额必须大于 0")

        item = db.execute(
            select(BudgetItem).where(BudgetItem.id == budget_item_id, BudgetItem.group_id == group_id)
        ).scalar_one_or_none()
        if item is None:
            raise AppError(404, 40401, "预算科目不存在或不属于当前课题组")

        if purchase_id is not None:
            pr = db.execute(
                select(PurchaseRequest).where(
                    PurchaseRequest.id == purchase_id,
                    PurchaseRequest.group_id == group_id,
                )
            ).scalar_one_or_none()
            if pr is None:
                raise AppError(404, 40401, "关联采购单不存在或不属于当前课题组")
            if pr.budget_item_id != budget_item_id:
                raise AppError(400, 40001, "关联采购单与所选预算科目不一致")
            if pr.status not in PURCHASE_REIMB_LINKABLE_STATUSES:
                raise AppError(
                    409,
                    40901,
                    f"关联采购单当前状态为 {pr.status}，仅审批通过且处于执行中的采购单可关联报销（防止释放未冻结预算）",
                )
            # Enforce cumulative reimbursement ceiling & 5000-yuan 3-quote policy on linked purchase
            existing_reimbs = db.execute(
                select(Reimbursement.amount, Reimbursement.reversed_amount).where(
                    Reimbursement.group_id == group_id,
                    Reimbursement.purchase_id == purchase_id,
                    Reimbursement.status.notin_(ACTIVE_EXCLUDED_STATUSES),
                )
            ).all()
            cum_effective = sum(
                (q2(Decimal(r_amt) - Decimal(r_rev or Decimal("0.00"))) for r_amt, r_rev in existing_reimbs),
                Decimal("0.00"),
            )
            projected = q2(cum_effective + amt)
            if projected > q2(pr.estimated_amount):
                raise AppError(
                    400,
                    40001,
                    f"关联采购单 #{pr.id} 累计有效报销金额（{projected} 元）不可超过采购预估上限（{q2(pr.estimated_amount)} 元）",
                )
            if projected >= Decimal("5000"):
                quote_cnt = int(
                    db.execute(
                        select(func.count(PurchaseQuote.id)).where(PurchaseQuote.purchase_id == pr.id)
                    ).scalar_one()
                    or 0
                )
                if quote_cnt < 3:
                    raise AppError(
                        400,
                        40002,
                        "关联采购单累计有效报销金额 >= 5000 元时，该采购单必须已具备至少 3 家不同供应商的比价单",
                    )

        if is_invoice_active(db, inv):
            raise AppError(409, 40901, f"发票号码 {inv} 已被有效/在途报销单使用，禁止重复报销")

        reimb = Reimbursement(
            group_id=group_id,
            budget_item_id=budget_item_id,
            purchase_id=purchase_id,
            applicant_id=applicant_id,
            invoice_no=inv,
            invoice_date=invoice_date,
            seller_name=seller_name.strip() if seller_name else None,
            source_channel=(source_channel or "EINVOICE").upper(),
            amount=amt,
            reversed_amount=Decimal("0.00"),
            status="PENDING",
        )
        db.add(reimb)
        try:
            db.flush()
            try:
                ApprovalService.ensure_instance(db, group_id, "REIMBURSEMENT", reimb.id, applicant_id, amount=amt)
            except AppError:
                pass
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"发票号码 {inv} 并发重复提交，已被数据库唯一约束拦截")
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def list_reimbursements(db: Session, group_id: int, applicant_id: int | None = None) -> list[dict[str, Any]]:
        stmt = select(Reimbursement).where(Reimbursement.group_id == group_id)
        if applicant_id is not None:
            stmt = stmt.where(Reimbursement.applicant_id == applicant_id)
        rows = db.execute(stmt.order_by(Reimbursement.id.desc())).scalars().all()
        return [serialize_reimbursement(r) for r in rows]

    @staticmethod
    def approve_reimbursement(
        db: Session,
        group_id: int,
        reimb_id: int,
        approver_id: int,
    ) -> dict[str, Any]:
        reimb = db.execute(
            select(Reimbursement).where(
                Reimbursement.id == reimb_id,
                Reimbursement.group_id == group_id,
            )
        ).scalar_one_or_none()
        if reimb is None:
            raise AppError(404, 40401, "报销单不存在或不属于当前课题组")
        if reimb.status != "PENDING":
            raise AppError(409, 40901, f"报销单当前状态为 {reimb.status}，不可重复审批")
        if reimb.applicant_id == approver_id:
            raise AppError(403, 40301, "严禁自审：报销申请人不可审批本人单据")

        instance, is_final = ApprovalService.approve_step(
            db=db,
            group_id=group_id,
            biz_type="REIMBURSEMENT",
            biz_id=reimb.id,
            applicant_id=reimb.applicant_id,
            approver_id=approver_id,
            amount=q2(reimb.amount),
            comment="报销审批通过",
        )
        if not is_final:
            db.add(
                SysAuditLog(
                    group_id=group_id,
                    operator_id=approver_id,
                    action="REIMBURSEMENT_APPROVE_STEP",
                    resource_type="REIMBURSEMENT",
                    resource_id=str(reimb.id),
                    detail=json.dumps({"instanceId": instance.id}, ensure_ascii=False),
                )
            )
            ApprovalService.notify_user(
                db, group_id, reimb.applicant_id, "报销审批进展", f"报销单 #{reimb.id} 已通过一级审批，待下一级审批。"
            )
            db.commit()
            db.refresh(reimb)
            out = serialize_reimbursement(reimb)
            out["approvalInstanceId"] = instance.id
            out["approvalPendingNextStep"] = True
            return out

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        claim = db.execute(
            update(Reimbursement)
            .where(
                Reimbursement.id == reimb.id,
                Reimbursement.group_id == group_id,
                Reimbursement.status == "PENDING",
            )
            .values(status="APPROVED", updated_at=now_naive)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "报销单已被其他审批人处理，请刷新重试")

        release_freeze = Decimal("0.00")
        if reimb.purchase_id is not None:
            pr_stmt = select(PurchaseRequest).where(
                PurchaseRequest.id == reimb.purchase_id,
                PurchaseRequest.group_id == group_id,
            )
            if db.bind is not None and db.bind.dialect.name != "sqlite":
                pr_stmt = pr_stmt.with_for_update()
            pr = db.execute(pr_stmt).scalar_one_or_none()
            # Only release partial/full budget freeze up to min(frozen_remaining, reimb.amount)
            if pr is not None and pr.freeze_released == 0 and pr.status in PURCHASE_REIMB_LINKABLE_STATUSES:
                unreleased = compute_unreleased_purchase_freeze(db, group_id, pr)
                frozen_rem = q2(pr.frozen_remaining if pr.frozen_remaining is not None else Decimal("0.00"))
                to_release = min(frozen_rem, q2(reimb.amount), unreleased)
                if to_release > Decimal("0.00"):
                    new_rem = q2(frozen_rem - to_release)
                    res_pr = db.execute(
                        update(PurchaseRequest)
                        .where(
                            PurchaseRequest.id == pr.id,
                            PurchaseRequest.group_id == group_id,
                            PurchaseRequest.freeze_released == 0,
                            PurchaseRequest.frozen_remaining >= to_release,
                        )
                        .values(
                            frozen_remaining=PurchaseRequest.frozen_remaining - to_release,
                            freeze_released=1 if new_rem <= Decimal("0.00") else 0,
                        )
                    )
                    if res_pr.rowcount == 1:
                        release_freeze = to_release

        try:
            BudgetService.consume(
                db=db,
                group_id=group_id,
                budget_item_id=reimb.budget_item_id,
                amount=q2(reimb.amount),
                ref_type="REIMBURSEMENT",
                ref_id=reimb.id,
                operator_id=approver_id,
                release_freeze_amount=release_freeze,
                remark=f"报销单 #{reimb.id}（发票 {reimb.invoice_no}）审批核销",
            )
        except Exception:
            db.rollback()
            raise
        db.expire(reimb)
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="REIMBURSEMENT_APPROVE",
                resource_type="REIMBURSEMENT",
                resource_id=str(reimb.id),
                detail=json.dumps(
                    {
                        "invoiceNo": reimb.invoice_no,
                        "amount": float(q2(reimb.amount)),
                        "releasedFreeze": float(release_freeze),
                    },
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def reject_reimbursement(
        db: Session,
        group_id: int,
        reimb_id: int,
        approver_id: int,
        reason: str = "",
    ) -> dict[str, Any]:
        reimb = db.execute(
            select(Reimbursement).where(
                Reimbursement.id == reimb_id,
                Reimbursement.group_id == group_id,
            )
        ).scalar_one_or_none()
        if reimb is None:
            raise AppError(404, 40401, "报销单不存在或不属于当前课题组")
        if reimb.status != "PENDING":
            raise AppError(409, 40901, f"报销单当前状态为 {reimb.status}，不可驳回")
        if reimb.applicant_id == approver_id:
            raise AppError(403, 40301, "严禁自审：报销申请人不可审批本人单据")

        ApprovalService.reject_instance(
            db=db,
            group_id=group_id,
            biz_type="REIMBURSEMENT",
            biz_id=reimb.id,
            applicant_id=reimb.applicant_id,
            approver_id=approver_id,
            amount=q2(reimb.amount),
            reason=reason or "报销驳回",
        )

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        claim = db.execute(
            update(Reimbursement)
            .where(
                Reimbursement.id == reimb.id,
                Reimbursement.group_id == group_id,
                Reimbursement.status == "PENDING",
            )
            .values(status="REJECTED", updated_at=now_naive)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "报销单已被其他审批人处理，请刷新重试")
        db.expire(reimb)
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="REIMBURSEMENT_REJECT",
                resource_type="REIMBURSEMENT",
                resource_id=str(reimb.id),
                detail=json.dumps({"invoiceNo": reimb.invoice_no, "reason": reason}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def cancel_reimbursement(
        db: Session,
        group_id: int,
        reimb_id: int,
        applicant_id: int,
        reason: str = "",
    ) -> dict[str, Any]:
        reimb = db.execute(
            select(Reimbursement).where(
                Reimbursement.id == reimb_id,
                Reimbursement.group_id == group_id,
            )
        ).scalar_one_or_none()
        if reimb is None:
            raise AppError(404, 40401, "报销单不存在或不属于当前课题组")
        if reimb.applicant_id != applicant_id:
            raise AppError(403, 40301, "仅报销单申请人本人可撤回待审批报销单")
        if reimb.status != "PENDING":
            raise AppError(409, 40901, f"报销单当前状态为 {reimb.status}，仅 PENDING 状态允许撤回")

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        claim = db.execute(
            update(Reimbursement)
            .where(
                Reimbursement.id == reimb.id,
                Reimbursement.group_id == group_id,
                Reimbursement.status == "PENDING",
            )
            .values(status="CANCELLED", updated_at=now_naive)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "报销单已被审批处理，无法撤回")

        ApprovalService.cancel_pending_instance(
            db, group_id, "REIMBURSEMENT", reimb.id, reason=reason or "申请人主动撤回"
        )
        db.expire(reimb)
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=applicant_id,
                action="REIMBURSEMENT_CANCEL",
                resource_type="REIMBURSEMENT",
                resource_id=str(reimb.id),
                detail=json.dumps({"invoiceNo": reimb.invoice_no, "reason": reason}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def mark_paid_by_school(
        db: Session,
        group_id: int,
        reimb_id: int,
        operator_id: int,
    ) -> dict[str, Any]:
        reimb = db.execute(
            select(Reimbursement).where(
                Reimbursement.id == reimb_id,
                Reimbursement.group_id == group_id,
            )
        ).scalar_one_or_none()
        if reimb is None:
            raise AppError(404, 40401, "报销单不存在或不属于当前课题组")
        if reimb.status != "APPROVED":
            raise AppError(409, 40901, "仅已核销（APPROVED）的报销单可标记学校财务已打款")
        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        claim = db.execute(
            update(Reimbursement)
            .where(
                Reimbursement.id == reimb.id,
                Reimbursement.group_id == group_id,
                Reimbursement.status == "APPROVED",
            )
            .values(status="PAID_BY_SCHOOL", updated_at=now_naive)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "报销单状态已变更，请刷新重试")
        db.expire(reimb)
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=operator_id,
                action="REIMBURSEMENT_PAID",
                resource_type="REIMBURSEMENT",
                resource_id=str(reimb.id),
                detail=json.dumps({"invoiceNo": reimb.invoice_no}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def reverse_reimbursement(
        db: Session,
        group_id: int,
        reimb_id: int,
        operator_id: int,
        reverse_amount: Decimal | None = None,
        reason: str = "学校财务退单/核减红字冲正",
    ) -> dict[str, Any]:
        reimb = db.execute(
            select(Reimbursement).where(
                Reimbursement.id == reimb_id,
                Reimbursement.group_id == group_id,
            )
        ).scalar_one_or_none()
        if reimb is None:
            raise AppError(404, 40401, "报销单不存在或不属于当前课题组")
        if reimb.status not in ("APPROVED", "PAID_BY_SCHOOL"):
            raise AppError(409, 40901, f"当前状态 {reimb.status} 不可发起红字冲正")

        already_reversed = q2(reimb.reversed_amount or Decimal("0.00"))
        remaining_reversible = q2(Decimal(reimb.amount) - already_reversed)
        if remaining_reversible <= Decimal("0.00"):
            raise AppError(409, 40901, "该报销单已全额冲正，不可重复冲正")

        amt = remaining_reversible if reverse_amount is None else q2(reverse_amount)
        if amt <= Decimal("0.00") or amt > remaining_reversible:
            raise AppError(400, 40001, f"冲正金额必须在 (0, {remaining_reversible}] 范围内")

        now_naive = datetime.now(timezone.utc).replace(tzinfo=None)
        cur_rev = q2(reimb.reversed_amount or Decimal("0.00"))
        new_rev = q2(cur_rev + amt)
        new_status = "REVERSED" if new_rev >= q2(reimb.amount) else reimb.status
        claim = db.execute(
            update(Reimbursement)
            .where(
                Reimbursement.id == reimb.id,
                Reimbursement.group_id == group_id,
                Reimbursement.status.in_(("APPROVED", "PAID_BY_SCHOOL")),
                Reimbursement.reversed_amount == cur_rev,
                (Reimbursement.amount - Reimbursement.reversed_amount) >= amt,
            )
            .values(
                reversed_amount=new_rev,
                status=new_status,
                updated_at=now_naive,
            )
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "冲正并发冲突或可冲正余额不足，请刷新重试")

        try:
            BudgetService.reverse(
                db=db,
                group_id=group_id,
                budget_item_id=reimb.budget_item_id,
                amount=amt,
                ref_type="REIMBURSEMENT",
                ref_id=reimb.id,
                operator_id=operator_id,
                remark=f"报销单 #{reimb.id} 红字冲正：{reason}",
            )
            if reimb.purchase_id is not None:
                pr_stmt = select(PurchaseRequest).where(
                    PurchaseRequest.id == reimb.purchase_id,
                    PurchaseRequest.group_id == group_id,
                )
                if db.bind is not None and db.bind.dialect.name != "sqlite":
                    pr_stmt = pr_stmt.with_for_update()
                pr = db.execute(pr_stmt).scalar_one_or_none()
                if pr is not None and pr.status in PURCHASE_REIMB_LINKABLE_STATUSES:
                    cur_rem = q2(pr.frozen_remaining if pr.frozen_remaining is not None else Decimal("0.00"))
                    active_reimb_rows = db.execute(
                        select(Reimbursement.amount, Reimbursement.reversed_amount).where(
                            Reimbursement.group_id == group_id,
                            Reimbursement.purchase_id == pr.id,
                            Reimbursement.status.in_(("APPROVED", "PAID_BY_SCHOOL")),
                        )
                    ).all()
                    net_reimbursed = sum(
                        (q2(Decimal(r_amt) - Decimal(r_rev or Decimal("0.00"))) for r_amt, r_rev in active_reimb_rows),
                        Decimal("0.00"),
                    )
                    target_frozen = max(Decimal("0.00"), q2(q2(pr.estimated_amount) - net_reimbursed))
                    refill = max(Decimal("0.00"), min(amt, q2(target_frozen - cur_rem)))
                    if refill > Decimal("0.00"):
                        BudgetService.freeze(
                            db=db,
                            group_id=group_id,
                            budget_item_id=reimb.budget_item_id,
                            amount=refill,
                            ref_type="PURCHASE",
                            ref_id=pr.id,
                            operator_id=operator_id,
                            remark=f"报销单 #{reimb.id} 红字冲正回补采购单 #{pr.id} 冻结预算",
                        )
                        db.execute(
                            update(PurchaseRequest)
                            .where(PurchaseRequest.id == pr.id, PurchaseRequest.group_id == group_id)
                            .values(
                                frozen_remaining=PurchaseRequest.frozen_remaining + refill,
                                freeze_released=0,
                            )
                        )
        except Exception:
            db.rollback()
            raise

        db.expire(reimb)
        db.refresh(reimb)
        new_reversed = q2(reimb.reversed_amount or Decimal("0.00"))

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=operator_id,
                action="REIMBURSEMENT_REVERSE",
                resource_type="REIMBURSEMENT",
                resource_id=str(reimb.id),
                detail=json.dumps(
                    {
                        "invoiceNo": reimb.invoice_no,
                        "reverseAmount": float(amt),
                        "cumulativeReversed": float(new_reversed),
                        "fullReversed": reimb.status == "REVERSED",
                        "reason": reason,
                    },
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        db.refresh(reimb)
        return serialize_reimbursement(reimb)

    @staticmethod
    def export_shadow_ledger_csv(db: Session, group_id: int) -> str:
        rows = db.execute(
            select(Reimbursement, BudgetItem.category, Fund.name)
            .join(BudgetItem, BudgetItem.id == Reimbursement.budget_item_id)
            .join(Fund, Fund.id == BudgetItem.fund_id)
            .where(Reimbursement.group_id == group_id)
            .order_by(Reimbursement.id.asc())
        ).all()

        buf = io.StringIO()
        buf.write("\ufeff")  # UTF-8 BOM for Excel
        writer = csv.writer(buf)
        writer.writerow(
            [
                "报销单ID",
                "所属经费",
                "预算科目",
                "发票号码",
                "开票日期",
                "销方名称",
                "凭证渠道",
                "报销金额",
                "已冲正金额",
                "净核销金额",
                "状态",
                "提交时间",
            ]
        )
        for r, category, fund_name in rows:
            amt = q2(r.amount)
            rev = q2(r.reversed_amount or Decimal("0.00"))
            writer.writerow(
                sanitize_csv_row(
                    [
                        r.id,
                        fund_name,
                        category,
                        r.invoice_no,
                        r.invoice_date.isoformat() if r.invoice_date else "",
                        r.seller_name or "",
                        r.source_channel,
                        f"{amt:.2f}",
                        f"{rev:.2f}",
                        f"{q2(amt - rev):.2f}",
                        r.status,
                        r.created_at.isoformat() if r.created_at else "",
                    ]
                )
            )
        return buf.getvalue()

    @staticmethod
    def reconcile_with_school(
        db: Session,
        group_id: int,
        school_records: list[dict[str, Any]],
        day_tolerance: int = 3,
    ) -> dict[str, Any]:
        rows = db.execute(
            select(Reimbursement).where(
                Reimbursement.group_id == group_id,
                Reimbursement.status.in_(("APPROVED", "PAID_BY_SCHOOL")),
            )
        ).scalars().all()
        shadow_records = [
            {
                "id": r.id,
                "invoiceNo": r.invoice_no,
                "amount": float(q2(Decimal(r.amount) - Decimal(r.reversed_amount or Decimal("0.00")))),
                "date": (r.invoice_date or r.created_at.date()).isoformat(),
                "sellerName": r.seller_name,
            }
            for r in rows
        ]
        return match_shadow_vs_school(shadow_records, school_records, day_tolerance=day_tolerance)

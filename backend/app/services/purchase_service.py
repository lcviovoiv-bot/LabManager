from __future__ import annotations

import json
from decimal import Decimal
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.core import SysAuditLog
from app.models.finance import BudgetItem, BudgetLedger, PurchaseQuote, PurchaseRequest, Reimbursement
from app.models.lab import Project
from app.services.approval_service import ApprovalService
from app.services.budget_service import BudgetService, q2

# Purchase statuses eligible to link reimbursements (must have been approved & have frozen budget)
PURCHASE_REIMB_LINKABLE_STATUSES = ("APPROVED", "ORDERED", "ARRIVED", "ACCEPTED")

PURCHASE_TRANSITIONS: dict[str, set[str]] = {
    "PENDING": set(),
    "APPROVED": {"ORDERED", "CANCELLED"},
    "ORDERED": {"ARRIVED", "CANCELLED"},
    "ARRIVED": {"ACCEPTED", "CLOSED"},
    "ACCEPTED": {"CLOSED"},
    "REJECTED": set(),
    "CANCELLED": set(),
    "CLOSED": set(),
}


def compute_unreleased_purchase_freeze(db: Session, group_id: int, pr: PurchaseRequest) -> Decimal:
    """Compute unreleased frozen budget remaining for a purchase (scoped to pr.budget_item_id)."""
    manual_freeze = db.execute(
        select(func.coalesce(func.sum(BudgetLedger.amount), 0)).where(
            BudgetLedger.group_id == group_id,
            BudgetLedger.budget_item_id == pr.budget_item_id,
            BudgetLedger.ref_type == "PURCHASE",
            BudgetLedger.ref_id == pr.id,
            BudgetLedger.biz_type == "FREEZE",
        )
    ).scalar_one()
    manual_unfreeze = db.execute(
        select(func.coalesce(func.sum(BudgetLedger.amount), 0)).where(
            BudgetLedger.group_id == group_id,
            BudgetLedger.budget_item_id == pr.budget_item_id,
            BudgetLedger.ref_type == "PURCHASE",
            BudgetLedger.ref_id == pr.id,
            BudgetLedger.biz_type == "UNFREEZE",
        )
    ).scalar_one()

    reimb_ids = db.execute(
        select(Reimbursement.id).where(
            Reimbursement.group_id == group_id,
            Reimbursement.budget_item_id == pr.budget_item_id,
            Reimbursement.purchase_id == pr.id,
        )
    ).fetchall()
    reimb_id_list = [int(r[0]) for r in reimb_ids]
    reimb_unfreeze = Decimal("0")
    if reimb_id_list:
        reimb_unfreeze = db.execute(
            select(func.coalesce(func.sum(BudgetLedger.amount), 0)).where(
                BudgetLedger.group_id == group_id,
                BudgetLedger.budget_item_id == pr.budget_item_id,
                BudgetLedger.ref_type == "REIMBURSEMENT",
                BudgetLedger.ref_id.in_(reimb_id_list),
                BudgetLedger.biz_type == "UNFREEZE",
            )
        ).scalar_one()

    # FREEZE amounts are positive; UNFREEZE ledger amounts are negative
    unreleased = q2(Decimal(str(manual_freeze))) + q2(Decimal(str(manual_unfreeze))) + q2(Decimal(str(reimb_unfreeze)))
    return max(Decimal("0.00"), unreleased)


def serialize_purchase(db: Session, p: PurchaseRequest) -> dict[str, Any]:
    quotes = db.execute(
        select(PurchaseQuote).where(PurchaseQuote.purchase_id == p.id).order_by(PurchaseQuote.id.asc())
    ).scalars().all()
    return {
        "id": p.id,
        "projectId": p.project_id,
        "budgetItemId": p.budget_item_id,
        "applicantId": p.applicant_id,
        "purchaseType": p.purchase_type,
        "supplierName": p.supplier_name,
        "estimatedAmount": float(p.estimated_amount),
        "actualAmount": float(p.actual_amount) if p.actual_amount is not None else None,
        "status": p.status,
        "freezeReleased": bool(p.freeze_released),
        "frozenRemaining": float(q2(p.frozen_remaining or Decimal("0.00"))),
        "createdAt": p.created_at.isoformat(sep=" ", timespec="seconds") if p.created_at else None,
        "quotes": [
            {
                "id": qt.id,
                "supplierName": qt.supplier_name,
                "quoteAmount": float(qt.quote_amount),
                "isSelected": bool(qt.is_selected),
            }
            for qt in quotes
        ],
    }


class PurchaseService:
    @staticmethod
    def create_purchase(
        db: Session,
        group_id: int,
        applicant_id: int,
        budget_item_id: int,
        project_id: int | None,
        purchase_type: str,
        estimated_amount: Decimal,
        supplier_name: str | None,
        quotes: list[dict[str, Any]],
    ) -> dict[str, Any]:
        b_item = db.execute(
            select(BudgetItem).where(BudgetItem.id == budget_item_id, BudgetItem.group_id == group_id)
        ).scalar_one_or_none()
        if b_item is None:
            raise AppError(404, 40401, "目标预算科目不存在或不属于当前课题组")

        if project_id is not None:
            proj = db.execute(
                select(Project.id).where(Project.id == project_id, Project.group_id == group_id)
            ).scalar_one_or_none()
            if proj is None:
                raise AppError(400, 40001, "关联课题不存在或不属于当前课题组")

        cleaned_quotes: list[dict[str, Any]] = []
        seen_suppliers: set[str] = set()
        for q in quotes or []:
            sname = str(q.get("supplierName") or "").strip()
            if not sname:
                raise AppError(400, 40001, "比价单供应商名称不能为空")
            skey = sname.casefold()
            if skey in seen_suppliers:
                raise AppError(400, 40001, f"比价单供应商重复：{sname}，请提供不同供应商的独立报价")
            seen_suppliers.add(skey)
            amt = q2(Decimal(str(q.get("quoteAmount") or 0)))
            if amt <= Decimal("0.00"):
                raise AppError(400, 40001, "报价金额必须大于 0")
            cleaned_quotes.append(
                {"supplierName": sname, "quoteAmount": amt, "isSelected": bool(q.get("isSelected", False))}
            )

        if len(cleaned_quotes) > 20:
            raise AppError(400, 40001, "单笔采购比价单数量最多 20 家")

        est = q2(estimated_amount)
        if est >= Decimal("5000") and len(cleaned_quotes) < 3:
            raise AppError(400, 40002, "单笔采购金额 >= 5000 元时，必须提供至少 3 家不同供应商的独立比价单")

        selected_count = sum(1 for q in cleaned_quotes if q["isSelected"])
        if selected_count > 1:
            raise AppError(400, 40001, "比价单最多只能选择一家中标供应商（isSelected）")

        chosen_supplier = (supplier_name or "").strip() or (
            next((q["supplierName"] for q in cleaned_quotes if q["isSelected"]), None)
            or (cleaned_quotes[0]["supplierName"] if cleaned_quotes else None)
        )

        pr = PurchaseRequest(
            group_id=group_id,
            project_id=project_id,
            budget_item_id=budget_item_id,
            applicant_id=applicant_id,
            purchase_type=(purchase_type or "CONSUMABLE").strip().upper(),
            estimated_amount=est,
            supplier_name=chosen_supplier[:255] if chosen_supplier else None,
            status="PENDING",
            freeze_released=0,
        )
        db.add(pr)
        db.flush()
        for q in cleaned_quotes:
            db.add(
                PurchaseQuote(
                    purchase_id=pr.id,
                    supplier_name=q["supplierName"],
                    quote_amount=q["quoteAmount"],
                    is_selected=1 if q["isSelected"] else 0,
                )
            )

        try:
            ApprovalService.ensure_instance(db, group_id, "PURCHASE", pr.id, applicant_id, amount=est)
        except AppError:
            # Fall back to lazy instance creation at approval time if no approver configured yet
            pass

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=applicant_id,
                action="PURCHASE_CREATE",
                resource_type="PURCHASE",
                resource_id=str(pr.id),
                detail=json.dumps({"estimatedAmount": float(est), "quoteCount": len(cleaned_quotes)}, ensure_ascii=False),
            )
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, "采购单提交冲突，请重试")
        db.refresh(pr)
        return serialize_purchase(db, pr)

    @staticmethod
    def approve_purchase(
        db: Session,
        group_id: int,
        purchase_id: int,
        approver_id: int,
        comment: str = "",
    ) -> dict[str, Any]:
        pr = db.execute(
            select(PurchaseRequest)
            .where(PurchaseRequest.id == purchase_id, PurchaseRequest.group_id == group_id)
            .execution_options(populate_existing=True)
        ).scalar_one_or_none()
        if pr is None:
            raise AppError(404, 40401, "采购申请不存在或不属于当前课题组")
        if pr.status != "PENDING":
            raise AppError(409, 40901, f"采购单当前状态为 {pr.status}，无法重复审批")
        if pr.applicant_id == approver_id:
            raise AppError(403, 40301, "严禁自审：采购申请人不可审批本人采购单")

        instance, is_final = ApprovalService.approve_step(
            db=db,
            group_id=group_id,
            biz_type="PURCHASE",
            biz_id=pr.id,
            applicant_id=pr.applicant_id,
            approver_id=approver_id,
            amount=q2(pr.estimated_amount),
            comment=comment or "同意采购",
        )

        if not is_final:
            db.add(
                SysAuditLog(
                    group_id=group_id,
                    operator_id=approver_id,
                    action="PURCHASE_APPROVE_STEP",
                    resource_type="PURCHASE",
                    resource_id=str(pr.id),
                    detail=json.dumps({"instanceId": instance.id, "comment": comment}, ensure_ascii=False),
                )
            )
            ApprovalService.notify_user(
                db, group_id, pr.applicant_id, "采购申请审批进展", f"采购单 #{pr.id} 已通过一级审批，等待下一级审批。"
            )
            db.commit()
            db.refresh(pr)
            out = serialize_purchase(db, pr)
            out["approvalInstanceId"] = instance.id
            out["approvalPendingNextStep"] = True
            return out

        # Final approval: atomic CAS claim + budget freeze in the SAME transaction
        claim = db.execute(
            update(PurchaseRequest)
            .where(
                PurchaseRequest.id == pr.id,
                PurchaseRequest.group_id == group_id,
                PurchaseRequest.status == "PENDING",
            )
            .values(status="APPROVED", freeze_released=0, frozen_remaining=q2(pr.estimated_amount))
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "采购单已被其他审批人处理，请刷新重试")

        BudgetService.freeze(
            db=db,
            group_id=group_id,
            budget_item_id=pr.budget_item_id,
            amount=q2(pr.estimated_amount),
            ref_type="PURCHASE",
            ref_id=pr.id,
            operator_id=approver_id,
            remark=f"采购单 #{pr.id} 审批通过并冻结预算",
        )
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="PURCHASE_APPROVE",
                resource_type="PURCHASE",
                resource_id=str(pr.id),
                detail=json.dumps(
                    {"estimatedAmount": float(pr.estimated_amount), "instanceId": instance.id}, ensure_ascii=False
                ),
            )
        )
        ApprovalService.notify_user(
            db, group_id, pr.applicant_id, "采购审批已通过", f"采购单 #{pr.id} 审批通过，已冻结预算 {pr.estimated_amount} 元。"
        )
        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        db.expire(pr)
        db.refresh(pr)
        data = serialize_purchase(db, pr)
        data["frozenAmount"] = float(pr.estimated_amount)
        data["approvalInstanceId"] = instance.id
        data["approvalPendingNextStep"] = False
        return data

    @staticmethod
    def reject_purchase(
        db: Session,
        group_id: int,
        purchase_id: int,
        approver_id: int,
        reason: str = "",
    ) -> dict[str, Any]:
        pr = db.execute(
            select(PurchaseRequest).where(
                PurchaseRequest.id == purchase_id, PurchaseRequest.group_id == group_id
            )
        ).scalar_one_or_none()
        if pr is None:
            raise AppError(404, 40401, "采购申请不存在或不属于当前课题组")
        if pr.status != "PENDING":
            raise AppError(409, 40901, f"采购单当前状态为 {pr.status}，无法驳回")

        ApprovalService.reject_instance(
            db=db,
            group_id=group_id,
            biz_type="PURCHASE",
            biz_id=pr.id,
            applicant_id=pr.applicant_id,
            approver_id=approver_id,
            amount=q2(pr.estimated_amount),
            reason=reason or "采购申请驳回",
        )

        claim = db.execute(
            update(PurchaseRequest)
            .where(
                PurchaseRequest.id == pr.id,
                PurchaseRequest.group_id == group_id,
                PurchaseRequest.status == "PENDING",
            )
            .values(status="REJECTED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "采购单已被其他审批人处理")

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="PURCHASE_REJECT",
                resource_type="PURCHASE",
                resource_id=str(pr.id),
                detail=json.dumps({"reason": reason}, ensure_ascii=False),
            )
        )
        ApprovalService.notify_user(db, group_id, pr.applicant_id, "采购申请被驳回", f"采购单 #{pr.id} 已驳回：{reason or '无说明'}")
        db.commit()
        db.expire(pr)
        db.refresh(pr)
        return serialize_purchase(db, pr)

    @staticmethod
    def transition_status(
        db: Session,
        group_id: int,
        purchase_id: int,
        target_status: str,
        operator_id: int,
        actor_role: str,
        applicant_id: int,
        actual_amount: Decimal | None = None,
        reason: str = "",
    ) -> dict[str, Any]:
        pr = db.execute(
            select(PurchaseRequest).where(
                PurchaseRequest.id == purchase_id, PurchaseRequest.group_id == group_id
            )
        ).scalar_one_or_none()
        if pr is None:
            raise AppError(404, 40401, "采购申请不存在或不属于当前课题组")

        target = target_status.strip().upper()
        if target not in ("ORDERED", "ARRIVED", "ACCEPTED", "CLOSED", "CANCELLED"):
            raise AppError(400, 40001, "目标采购状态仅支持 ORDERED / ARRIVED / ACCEPTED / CLOSED / CANCELLED")

        is_manager = actor_role in ("PI", "GROUP_ADMIN", "FINANCE_ADMIN")
        is_self_applicant = applicant_id == pr.applicant_id
        if not is_manager:
            if not (is_self_applicant and target == "CANCELLED" and pr.status in ("PENDING", "APPROVED")):
                raise AppError(403, 40301, "仅管理角色可流转采购执行状态；申请人仅可在下单前取消本人采购")

        cur_status = pr.status
        if cur_status == "PENDING" and target == "CANCELLED":
            pass
        elif target not in PURCHASE_TRANSITIONS.get(cur_status, set()):
            raise AppError(409, 40901, f"采购单状态不允许从 {cur_status} 流转至 {target}")

        values: dict[str, Any] = {"status": target}
        if actual_amount is not None:
            amt = q2(actual_amount)
            if amt <= Decimal("0.00"):
                raise AppError(400, 40001, "实付金额必须大于 0")
            if amt > q2(pr.estimated_amount):
                raise AppError(
                    400,
                    40001,
                    f"实付金额（{amt} 元）不能超过审批通过的预估上限（{q2(pr.estimated_amount)} 元）",
                )
            if amt >= Decimal("5000"):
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
                        "实付金额 >= 5000 元时，该采购单必须已具备至少 3 家不同供应商的独立比价单",
                    )
            values["actual_amount"] = amt

        claim = db.execute(
            update(PurchaseRequest)
            .where(
                PurchaseRequest.id == pr.id,
                PurchaseRequest.group_id == group_id,
                PurchaseRequest.status == cur_status,
            )
            .values(**values)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "采购单状态已被其他操作变更，请刷新重试")

        if target == "CANCELLED":
            ApprovalService.cancel_pending_instance(db, group_id, "PURCHASE", pr.id, reason="采购单已取消")

        # P0-2: Atomically claim remaining frozen_remaining on cancellation or closure (never double-unfreeze)
        released_now = Decimal("0.00")
        if target in ("CANCELLED", "CLOSED"):
            pr_stmt = select(PurchaseRequest).where(
                PurchaseRequest.id == pr.id,
                PurchaseRequest.group_id == group_id,
            ).execution_options(populate_existing=True)
            if db.bind is not None and db.bind.dialect.name != "sqlite":
                pr_stmt = pr_stmt.with_for_update()
            fresh_pr = db.execute(pr_stmt).scalar_one()
            ledger_unreleased = compute_unreleased_purchase_freeze(db, group_id, fresh_pr)
            cur_rem = min(q2(fresh_pr.frozen_remaining or Decimal("0.00")), ledger_unreleased)
            if cur_rem > Decimal("0.00"):
                rel_claim = db.execute(
                    update(PurchaseRequest)
                    .where(
                        PurchaseRequest.id == pr.id,
                        PurchaseRequest.group_id == group_id,
                        PurchaseRequest.frozen_remaining >= cur_rem,
                    )
                    .values(frozen_remaining=Decimal("0.00"), freeze_released=1)
                )
                if rel_claim.rowcount == 1:
                    BudgetService.unfreeze(
                        db=db,
                        group_id=group_id,
                        budget_item_id=pr.budget_item_id,
                        amount=cur_rem,
                        ref_type="PURCHASE",
                        ref_id=pr.id,
                        operator_id=operator_id,
                        remark=f"采购单 #{pr.id} {('取消' if target == 'CANCELLED' else '结案')}释放剩余冻结预算",
                    )
                    released_now = cur_rem

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=operator_id,
                action=f"PURCHASE_{target}",
                resource_type="PURCHASE",
                resource_id=str(pr.id),
                detail=json.dumps(
                    {"fromStatus": cur_status, "toStatus": target, "releasedFreeze": float(released_now), "reason": reason},
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        db.expire(pr)
        db.refresh(pr)
        return serialize_purchase(db, pr)

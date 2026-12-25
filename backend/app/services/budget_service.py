from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from typing import Callable

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.finance import BudgetItem, BudgetLedger

TWO_PLACES = Decimal("0.01")
MAX_OPTIMISTIC_RETRIES = 8


def q2(value: Decimal | int | float | str) -> Decimal:
    return Decimal(str(value)).quantize(TWO_PLACES, rounding=ROUND_HALF_UP)


def compute_available(item: BudgetItem) -> Decimal:
    return q2(Decimal(item.budget_amount) - Decimal(item.frozen_amount) - Decimal(item.used_amount))


class BudgetService:
    """三态预算乐观锁引擎（V2.0 第 4.6 & 6.3 节）：
    - 强制约束：budget_amount - frozen_amount - used_amount >= 0
    - 每次额度变更均使用 version 乐观锁 CAS 更新，并同步追加不可变 budget_ledger 流水。
    """

    @staticmethod
    def _load_item(db: Session, group_id: int, budget_item_id: int) -> BudgetItem:
        stmt = (
            select(BudgetItem)
            .where(
                BudgetItem.id == budget_item_id,
                BudgetItem.group_id == group_id,
            )
            .execution_options(populate_existing=True)
        )
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
        item = db.execute(stmt).scalar_one_or_none()
        if item is None:
            raise AppError(404, 40401, "预算科目不存在或不属于当前课题组")
        return item

    @classmethod
    def _cas_mutate(
        cls,
        db: Session,
        group_id: int,
        budget_item_id: int,
        compute_next: Callable[[BudgetItem], tuple[Decimal, Decimal, list[tuple[str, Decimal, Decimal, str]]]],
        ref_type: str,
        ref_id: int,
        operator_id: int,
    ) -> BudgetItem:
        for _ in range(MAX_OPTIMISTIC_RETRIES):
            item = cls._load_item(db, group_id, budget_item_id)
            expected_version = item.version
            new_frozen, new_used, ledger_entries = compute_next(item)

            if new_frozen < Decimal("0.00") or new_used < Decimal("0.00"):
                raise AppError(409, 40902, "预算额度操作非法：冻结额或已核销额不可为负")

            new_available = q2(Decimal(item.budget_amount) - new_frozen - new_used)
            if new_available < Decimal("0.00"):
                raise AppError(409, 40902, "预算科目可用余额不足，操作已阻断")

            stmt = (
                update(BudgetItem)
                .where(
                    BudgetItem.id == budget_item_id,
                    BudgetItem.group_id == group_id,
                    BudgetItem.version == expected_version,
                    (BudgetItem.budget_amount - new_frozen - new_used) >= Decimal("0.00"),
                )
                .values(
                    frozen_amount=new_frozen,
                    used_amount=new_used,
                    version=expected_version + 1,
                    updated_at=datetime.now(timezone.utc).replace(tzinfo=None),
                )
            )
            res = db.execute(stmt)
            if res.rowcount == 1:
                for biz_type, delta_amt, bal_after, remark in ledger_entries:
                    db.add(
                        BudgetLedger(
                            group_id=group_id,
                            budget_item_id=budget_item_id,
                            biz_type=biz_type,
                            ref_type=ref_type,
                            ref_id=ref_id,
                            amount=q2(delta_amt),
                            balance_after=q2(bal_after),
                            remark=remark,
                            operator_id=operator_id,
                        )
                    )
                db.flush()
                db.expire(item)
                return cls._load_item(db, group_id, budget_item_id)

        raise AppError(409, 40901, "预算科目并发更新冲突，请稍后重试")

    @classmethod
    def freeze(
        cls,
        db: Session,
        group_id: int,
        budget_item_id: int,
        amount: Decimal,
        ref_type: str,
        ref_id: int,
        operator_id: int,
        remark: str = "采购预算冻结",
    ) -> BudgetItem:
        amt = q2(amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "冻结金额必须大于 0")

        def _next(item: BudgetItem):
            new_frozen = q2(Decimal(item.frozen_amount) + amt)
            new_used = q2(Decimal(item.used_amount))
            bal = q2(Decimal(item.budget_amount) - new_frozen - new_used)
            return new_frozen, new_used, [("FREEZE", amt, bal, remark)]

        return cls._cas_mutate(db, group_id, budget_item_id, _next, ref_type, ref_id, operator_id)

    @classmethod
    def unfreeze(
        cls,
        db: Session,
        group_id: int,
        budget_item_id: int,
        amount: Decimal,
        ref_type: str,
        ref_id: int,
        operator_id: int,
        remark: str = "释放采购冻结预算",
    ) -> BudgetItem:
        amt = q2(amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "释放金额必须大于 0")

        def _next(item: BudgetItem):
            if Decimal(item.frozen_amount) < amt:
                raise AppError(409, 40902, "待释放金额超过当前冻结额度")
            new_frozen = q2(Decimal(item.frozen_amount) - amt)
            new_used = q2(Decimal(item.used_amount))
            bal = q2(Decimal(item.budget_amount) - new_frozen - new_used)
            return new_frozen, new_used, [("UNFREEZE", -amt, bal, remark)]

        return cls._cas_mutate(db, group_id, budget_item_id, _next, ref_type, ref_id, operator_id)

    @classmethod
    def consume(
        cls,
        db: Session,
        group_id: int,
        budget_item_id: int,
        amount: Decimal,
        ref_type: str,
        ref_id: int,
        operator_id: int,
        release_freeze_amount: Decimal = Decimal("0.00"),
        remark: str = "报销审批核销",
    ) -> BudgetItem:
        amt = q2(amount)
        rel = q2(release_freeze_amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "核销金额必须大于 0")
        if rel < Decimal("0.00"):
            raise AppError(400, 40001, "释放冻结金额不可为负")

        def _next(item: BudgetItem):
            cur_frozen = Decimal(item.frozen_amount)
            cur_used = Decimal(item.used_amount)
            actual_rel = min(cur_frozen, rel) if rel > Decimal("0.00") else Decimal("0.00")
            new_frozen = q2(cur_frozen - actual_rel)
            new_used = q2(cur_used + amt)
            entries: list[tuple[str, Decimal, Decimal, str]] = []
            if actual_rel > Decimal("0.00"):
                bal_after_unfreeze = q2(Decimal(item.budget_amount) - new_frozen - cur_used)
                entries.append(("UNFREEZE", -actual_rel, bal_after_unfreeze, f"{remark}（释放关联采购冻结）"))
            bal_after_consume = q2(Decimal(item.budget_amount) - new_frozen - new_used)
            entries.append(("CONSUME", amt, bal_after_consume, remark))
            return new_frozen, new_used, entries

        return cls._cas_mutate(db, group_id, budget_item_id, _next, ref_type, ref_id, operator_id)

    @classmethod
    def reverse(
        cls,
        db: Session,
        group_id: int,
        budget_item_id: int,
        amount: Decimal,
        ref_type: str,
        ref_id: int,
        operator_id: int,
        remark: str = "报销红字冲正",
    ) -> BudgetItem:
        amt = q2(amount)
        if amt <= Decimal("0.00"):
            raise AppError(400, 40001, "冲正金额必须大于 0")

        def _next(item: BudgetItem):
            cur_used = Decimal(item.used_amount)
            if cur_used < amt:
                raise AppError(409, 40902, "冲正金额超过科目当前已核销总额")
            new_frozen = q2(Decimal(item.frozen_amount))
            new_used = q2(cur_used - amt)
            bal = q2(Decimal(item.budget_amount) - new_frozen - new_used)
            return new_frozen, new_used, [("REVERSAL", -amt, bal, remark)]

        return cls._cas_mutate(db, group_id, budget_item_id, _next, ref_type, ref_id, operator_id)

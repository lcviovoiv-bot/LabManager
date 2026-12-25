from __future__ import annotations

import json
import secrets
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import case, func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.core import SysAuditLog, SysGroupMember, SysRole, SysUser
from app.models.lab import Material, Notification, StockBatch, StockIdempotency, StockUsage
from app.services.approval_service import ApprovalService
from app.services.budget_service import q2
from app.utils.cas_validator import is_valid_cas
from app.utils.label_generator import render_batch_label_svg
from app.utils.time_util import today_business_date


class StockService:
    """M8 耗材试剂台账与 FEFO 跨批次扣减引擎（V2.0 第 4.9 & 9.2 节）：
    - 普通耗材（hazard_level < 2）：FEFO 跨批次扣减，余量不足时软阻断（扣至 0，差额写入 PENDING_RECONCILE 并通知库管/PI）。
    - 管控试剂（hazard_level >= 2）：禁止通过进展报告扣减，必须即时扫码领用且余量不足时强阻断（40902）。
    """

    @staticmethod
    def create_material(
        db: Session,
        group_id: int,
        name: str,
        base_unit: str,
        cas_no: str | None = None,
        brand: str | None = None,
        specification: str | None = None,
        pack_size: Decimal = Decimal("1.00"),
        safety_stock: Decimal = Decimal("0.00"),
        hazard_level: int = 0,
    ) -> dict[str, Any]:
        cas = cas_no.strip() if cas_no else None
        if cas and not is_valid_cas(cas):
            raise AppError(400, 40001, f"CAS 号校验位不合法：{cas}")
        if hazard_level not in (0, 1, 2):
            raise AppError(400, 40001, "危化品等级仅支持 0（普通）/ 1（一般危化品）/ 2（管控试剂）")

        mat = Material(
            group_id=group_id,
            name=name.strip(),
            cas_no=cas,
            brand=brand.strip() if brand else None,
            specification=specification.strip() if specification else None,
            base_unit=base_unit.strip(),
            pack_size=q2(pack_size),
            safety_stock=q2(safety_stock),
            hazard_level=hazard_level,
        )
        db.add(mat)
        db.commit()
        db.refresh(mat)
        return {
            "id": mat.id,
            "name": mat.name,
            "casNo": mat.cas_no,
            "brand": mat.brand,
            "specification": mat.specification,
            "baseUnit": mat.base_unit,
            "safetyStock": float(q2(mat.safety_stock)),
            "hazardLevel": mat.hazard_level,
            "totalRemaining": 0.0,
            "lowStock": q2(mat.safety_stock) > Decimal("0.00"),
        }

    @staticmethod
    def list_materials(db: Session, group_id: int) -> list[dict[str, Any]]:
        today = today_business_date()
        mats = db.execute(
            select(Material).where(Material.group_id == group_id).order_by(Material.id.asc())
        ).scalars().all()
        rem_rows = db.execute(
            select(StockBatch.material_id, func.coalesce(func.sum(StockBatch.remaining_qty), 0))
            .where(
                StockBatch.group_id == group_id,
                StockBatch.status == 1,
                StockBatch.expire_date >= today,
            )
            .group_by(StockBatch.material_id)
        ).all()
        rem_map = {mid: q2(val) for mid, val in rem_rows}
        result = []
        for m in mats:
            total_rem = rem_map.get(m.id, Decimal("0.00"))
            result.append(
                {
                    "id": m.id,
                    "name": m.name,
                    "casNo": m.cas_no,
                    "brand": m.brand,
                    "specification": m.specification,
                    "baseUnit": m.base_unit,
                    "safetyStock": float(q2(m.safety_stock)),
                    "hazardLevel": m.hazard_level,
                    "totalRemaining": float(total_rem),
                    "lowStock": total_rem < q2(m.safety_stock),
                }
            )
        return result

    @staticmethod
    def create_batch(
        db: Session,
        group_id: int,
        material_id: int,
        initial_qty: Decimal,
        expire_date: date,
        location: str | None = None,
        batch_code: str | None = None,
        in_date: date | None = None,
    ) -> dict[str, Any]:
        mat = db.execute(
            select(Material).where(Material.id == material_id, Material.group_id == group_id)
        ).scalar_one_or_none()
        if mat is None:
            raise AppError(404, 40401, "物料主档不存在或不属于当前课题组")

        qty = q2(initial_qty)
        if qty <= Decimal("0.00"):
            raise AppError(400, 40001, "入库数量必须大于 0")

        today = today_business_date()
        actual_in_date = in_date or today
        if in_date is not None and in_date > expire_date:
            raise AppError(400, 40001, "入库日期不能晚于有效期截止日")
        # Expired batches are registered (historical record) but immediately marked status=3 (已过期), never usable by FEFO
        initial_status = 3 if expire_date < today else 1

        code = (
            batch_code.strip()
            if batch_code and batch_code.strip()
            else f"LM-B{material_id}-{today_business_date().strftime('%Y%m%d')}-{secrets.token_hex(2).upper()}"
        )
        batch = StockBatch(
            group_id=group_id,
            material_id=material_id,
            batch_code=code,
            initial_qty=qty,
            remaining_qty=qty,
            location=location.strip() if location else None,
            in_date=actual_in_date,
            expire_date=expire_date,
            status=initial_status,
        )
        db.add(batch)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"批次编号 {code} 已存在")
        db.refresh(batch)
        return {
            "id": batch.id,
            "materialId": batch.material_id,
            "batchCode": batch.batch_code,
            "initialQty": float(q2(batch.initial_qty)),
            "remainingQty": float(q2(batch.remaining_qty)),
            "location": batch.location,
            "inDate": batch.in_date.isoformat(),
            "expireDate": batch.expire_date.isoformat(),
            "isExpired": batch.expire_date < today,
            "status": batch.status,
        }

    @staticmethod
    def list_batches(
        db: Session,
        group_id: int,
        material_id: int | None = None,
        only_available: bool = False,
    ) -> list[dict[str, Any]]:
        today = today_business_date()
        stmt = (
            select(StockBatch, Material)
            .join(Material, Material.id == StockBatch.material_id)
            .where(StockBatch.group_id == group_id)
        )
        if material_id is not None:
            stmt = stmt.where(StockBatch.material_id == material_id)
        if only_available:
            stmt = stmt.where(StockBatch.status == 1, StockBatch.expire_date >= today)
        rows = db.execute(stmt.order_by(StockBatch.expire_date.asc(), StockBatch.id.asc())).all()
        return [
            {
                "id": b.id,
                "materialId": b.material_id,
                "materialName": m.name,
                "baseUnit": m.base_unit,
                "casNo": m.cas_no,
                "hazardLevel": m.hazard_level,
                "batchCode": b.batch_code,
                "initialQty": float(q2(b.initial_qty)),
                "remainingQty": float(q2(b.remaining_qty)),
                "location": b.location,
                "inDate": b.in_date.isoformat(),
                "expireDate": b.expire_date.isoformat(),
                "isExpired": b.expire_date < today,
                "status": 3 if (b.status == 1 and b.expire_date < today) else b.status,
            }
            for b, m in rows
        ]

    @classmethod
    def claim_with_idempotency(
        cls,
        db: Session,
        group_id: int,
        material_id: int,
        quantity: Decimal,
        operator_id: int,
        idempotency_key: str | None = None,
    ) -> dict[str, Any]:
        key_raw = (idempotency_key or "").strip()
        if not key_raw:
            data = cls.deduct_fefo(
                db=db,
                group_id=group_id,
                material_id=material_id,
                quantity=quantity,
                source="DIRECT_CLAIM",
                operator_id=operator_id,
            )
            db.commit()
            return data

        key = key_raw[:64] if len(key_raw) <= 64 else __import__("hashlib").sha256(key_raw.encode()).hexdigest()
        req_fp = f"{material_id}:{q2(quantity)}:{operator_id}"
        cached = db.execute(
            select(StockIdempotency).where(
                StockIdempotency.group_id == group_id,
                StockIdempotency.idempotency_key == key,
            )
        ).scalar_one_or_none()
        if cached is not None:
            data = json.loads(cached.result_json)
            stored_fp = data.pop("_requestFingerprint", None)
            if stored_fp is not None and stored_fp != req_fp:
                raise AppError(409, 40901, "幂等键冲突：该 Idempotency-Key 已被不同参数或用户的领用请求占用")
            data["idempotentReplay"] = True
            return data

        data = cls.deduct_fefo(
            db=db,
            group_id=group_id,
            material_id=material_id,
            quantity=quantity,
            source="DIRECT_CLAIM",
            operator_id=operator_id,
        )
        stored_payload = {**data, "_requestFingerprint": req_fp}
        db.add(
            StockIdempotency(
                group_id=group_id,
                idempotency_key=key,
                result_json=json.dumps(stored_payload, ensure_ascii=False),
            )
        )
        try:
            db.commit()
        except IntegrityError:
            # A concurrent request with the same key won the unique index; roll back our duplicate deduction
            db.rollback()
            winner = db.execute(
                select(StockIdempotency).where(
                    StockIdempotency.group_id == group_id,
                    StockIdempotency.idempotency_key == key,
                )
            ).scalar_one_or_none()
            if winner is not None:
                cached_data = json.loads(winner.result_json)
                stored_fp = cached_data.pop("_requestFingerprint", None)
                if stored_fp is not None and stored_fp != req_fp:
                    raise AppError(409, 40901, "幂等键冲突：该 Idempotency-Key 已被不同参数或用户的领用请求占用")
                cached_data["idempotentReplay"] = True
                return cached_data
            raise AppError(409, 40901, "重复领用请求已拦截，请稍后重试")
        return data

    @staticmethod
    def render_label_svg(db: Session, group_id: int, batch_id: int) -> str:
        row = db.execute(
            select(StockBatch, Material)
            .join(Material, Material.id == StockBatch.material_id)
            .where(StockBatch.id == batch_id, StockBatch.group_id == group_id)
        ).first()
        if row is None:
            raise AppError(404, 40401, "批次不存在或不属于当前课题组")
        batch, mat = row
        return render_batch_label_svg(
            batch_code=batch.batch_code,
            material_name=mat.name,
            cas_no=mat.cas_no or "",
            expire_date=batch.expire_date.isoformat(),
            location=batch.location or "",
            hazard_level=mat.hazard_level,
        )

    @staticmethod
    def _notify_group_managers(db: Session, group_id: int, title: str, content: str) -> None:
        mgr_ids = db.execute(
            select(SysGroupMember.user_id)
            .join(SysRole, SysRole.id == SysGroupMember.role_id)
            .where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.status == 1,
                SysRole.role_code.in_(("PI", "GROUP_ADMIN")),
            )
        ).scalars().all()
        for uid in mgr_ids:
            db.add(
                Notification(
                    group_id=group_id,
                    user_id=uid,
                    category="STOCK",
                    title=title,
                    content=content,
                )
            )

    @classmethod
    def deduct_fefo(
        cls,
        db: Session,
        group_id: int,
        material_id: int,
        quantity: Decimal,
        source: str,
        operator_id: int,
        ref_id: int | None = None,
        existing_usage: StockUsage | None = None,
        unit: str | None = None,
    ) -> dict[str, Any]:
        """按 FEFO（先到期先出）跨批次原子扣减库存。支持基准单位与包装单位按 pack_size 换算。调用方负责最终 commit。"""
        req_qty = q2(quantity)
        if req_qty <= Decimal("0.00"):
            raise AppError(400, 40001, "领用数量必须大于 0")

        mat = db.execute(
            select(Material).where(Material.id == material_id, Material.group_id == group_id)
        ).scalar_one_or_none()
        if mat is None:
            raise AppError(404, 40401, "物料不存在或不属于当前课题组")

        # Unit conversion: match base_unit or pack units via Material.pack_size
        if unit and unit.strip():
            u_clean = unit.strip()
            if u_clean.lower() != mat.base_unit.strip().lower():
                if u_clean.upper() in {"瓶", "盒", "袋", "箱", "支", "包", "PACK", "BOTTLE", "BOX"}:
                    pack_sz = q2(mat.pack_size or Decimal("1.00"))
                    if pack_sz <= Decimal("0.00"):
                        raise AppError(400, 40001, f"物料【{mat.name}】未配置有效包装换算规格 pack_size")
                    req_qty = q2(req_qty * pack_sz)
                else:
                    raise AppError(
                        400,
                        40001,
                        f"领用单位 {u_clean} 与物料【{mat.name}】基准单位 {mat.base_unit} 不匹配",
                    )

        is_controlled = mat.hazard_level >= 2
        if is_controlled and source == "PROGRESS_REPORT":
            raise AppError(400, 40001, f"管控试剂【{mat.name}】禁止通过周报自动扣减，请走即时扫码领用审批通道")

        today = today_business_date()
        batches = db.execute(
            select(StockBatch)
            .where(
                StockBatch.group_id == group_id,
                StockBatch.material_id == material_id,
                StockBatch.status == 1,
                StockBatch.remaining_qty > Decimal("0.00"),
                StockBatch.expire_date >= today,
            )
            .order_by(StockBatch.expire_date.asc(), StockBatch.id.asc())
            .execution_options(populate_existing=True)
        ).scalars().all()

        total_avail = sum((q2(b.remaining_qty) for b in batches), Decimal("0.00"))
        if is_controlled and total_avail < req_qty:
            raise AppError(
                409,
                40902,
                f"管控试剂【{mat.name}】账面余量不足（可用 {total_avail}{mat.base_unit}，申请 {req_qty}{mat.base_unit}），已强阻断",
            )

        if is_controlled and source == "DIRECT_CLAIM":
            pending_usage = StockUsage(
                group_id=group_id,
                material_id=material_id,
                batch_id=None,
                quantity=req_qty,
                source="DIRECT_CLAIM",
                usage_status="PENDING_APPROVAL",
                ref_id=ref_id,
                operator_id=operator_id,
            )
            db.add(pending_usage)
            db.flush()
            try:
                ApprovalService.ensure_instance(db, group_id, "STOCK_CLAIM", pending_usage.id, operator_id)
            except AppError:
                pass
            cls._notify_group_managers(
                db,
                group_id,
                title=f"管控试剂领用待审批：{mat.name}",
                content=f"成员申请领用管控试剂【{mat.name}】{req_qty}{mat.base_unit}（领用单 #{pending_usage.id}），请及时审批。",
            )
            return {
                "usageId": pending_usage.id,
                "materialId": material_id,
                "materialName": mat.name,
                "requested": float(req_qty),
                "deducted": 0.0,
                "shortage": 0.0,
                "status": "PENDING_APPROVAL",
                "batches": [],
                "tip": f"管控试剂【{mat.name}】已提交领用审批（#{pending_usage.id}），审批通过后将自动扣减库存。",
            }

        remaining_need = req_qty
        deducted_total = Decimal("0.00")
        batch_details: list[dict[str, Any]] = []
        is_sqlite = db.bind is not None and db.bind.dialect.name == "sqlite"
        reusable_usage = existing_usage

        for b in batches:
            if remaining_need <= Decimal("0.00"):
                break
            # Atomic conditional deduction per batch with row lock on MySQL/PostgreSQL
            for _ in range(4):
                fresh_stmt = (
                    select(StockBatch)
                    .where(StockBatch.id == b.id, StockBatch.group_id == group_id)
                    .execution_options(populate_existing=True)
                )
                if not is_sqlite:
                    fresh_stmt = fresh_stmt.with_for_update()
                fresh_b = db.execute(fresh_stmt).scalar_one_or_none()
                if fresh_b is None or fresh_b.status != 1 or q2(fresh_b.remaining_qty) <= Decimal("0.00"):
                    break
                cur_rem = q2(fresh_b.remaining_qty)
                take = min(cur_rem, remaining_need)
                new_rem = q2(cur_rem - take)
                new_status = 2 if new_rem <= Decimal("0.00") else 1
                res = db.execute(
                    update(StockBatch)
                    .where(
                        StockBatch.id == fresh_b.id,
                        StockBatch.group_id == group_id,
                        StockBatch.status == 1,
                        StockBatch.remaining_qty == cur_rem,
                    )
                    .values(
                        remaining_qty=new_rem,
                        status=new_status,
                    )
                )
                if res.rowcount == 1:
                    if reusable_usage is not None:
                        reusable_usage.batch_id = fresh_b.id
                        reusable_usage.quantity = take
                        reusable_usage.source = source
                        reusable_usage.usage_status = "DEDUCTED"
                        reusable_usage = None
                    else:
                        db.add(
                            StockUsage(
                                group_id=group_id,
                                material_id=material_id,
                                batch_id=fresh_b.id,
                                quantity=take,
                                source=source,
                                usage_status="DEDUCTED",
                                ref_id=ref_id,
                                operator_id=operator_id,
                            )
                        )
                    deducted_total = q2(deducted_total + take)
                    remaining_need = q2(remaining_need - take)
                    batch_details.append({"batchId": fresh_b.id, "batchCode": fresh_b.batch_code, "taken": float(take)})
                    break

        if remaining_need > Decimal("0.00"):
            if is_controlled:
                # Concurrent drain caused shortage for controlled reagent -> rollback & hard block
                raise AppError(
                    409,
                    40902,
                    f"管控试剂【{mat.name}】并发扣减后余量不足（差额 {remaining_need}{mat.base_unit}），已强阻断",
                )
            # Soft-block for normal consumables: record PENDING_RECONCILE shortage & notify managers
            db.add(
                StockUsage(
                    group_id=group_id,
                    material_id=material_id,
                    batch_id=None,
                    quantity=remaining_need,
                    source=source,
                    usage_status="PENDING_RECONCILE",
                    ref_id=ref_id,
                    operator_id=operator_id,
                )
            )
            cls._notify_group_managers(
                db,
                group_id,
                title=f"库存差异待核对：{mat.name}",
                content=f"物料【{mat.name}】触发软阻断扣减，账面不足 {remaining_need}{mat.base_unit}，请库管员盘点补录。",
            )
            db.flush()
            return {
                "materialId": material_id,
                "materialName": mat.name,
                "requested": float(req_qty),
                "deducted": float(deducted_total),
                "shortage": float(remaining_need),
                "status": "PENDING_RECONCILE",
                "batches": batch_details,
                "tip": f"{mat.name}账面余量不足 {remaining_need}{mat.base_unit}，已记为待核对并通知库管员盘点。",
            }

        db.flush()
        return {
            "materialId": material_id,
            "materialName": mat.name,
            "requested": float(req_qty),
            "deducted": float(deducted_total),
            "shortage": 0.0,
            "status": "DEDUCTED",
            "batches": batch_details,
            "tip": None,
        }

    @staticmethod
    def list_pending_reconcile(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(StockUsage, Material, SysUser)
            .join(Material, Material.id == StockUsage.material_id)
            .join(SysUser, SysUser.id == StockUsage.operator_id)
            .where(
                StockUsage.group_id == group_id,
                StockUsage.usage_status == "PENDING_RECONCILE",
            )
            .order_by(StockUsage.id.desc())
        ).all()
        return [
            {
                "id": u.id,
                "materialId": m.id,
                "materialName": m.name,
                "shortageQty": float(q2(u.quantity)),
                "baseUnit": m.base_unit,
                "operatorName": usr.real_name,
                "source": u.source,
                "createdAt": u.created_at.isoformat() if u.created_at else None,
            }
            for u, m, usr in rows
        ]

    @staticmethod
    def resolve_pending_reconcile(
        db: Session,
        group_id: int,
        usage_id: int,
        operator_id: int,
        remark: str = "",
        adjust_stock: bool = False,
        mode: str | None = None,
    ) -> dict[str, Any]:
        usage = db.execute(
            select(StockUsage).where(
                StockUsage.id == usage_id,
                StockUsage.group_id == group_id,
            )
        ).scalar_one_or_none()
        if usage is None:
            raise AppError(404, 40401, "库存差异记录不存在或不属于当前课题组")
        if usage.usage_status != "PENDING_RECONCILE":
            raise AppError(409, 40901, f"当前记录状态为 {usage.usage_status}，无需重复核销")

        do_deduct = adjust_stock or (mode or "").strip().upper() in ("DEDUCT_STOCK", "SUPPLEMENT_DEDUCT")
        claimed_qty = Decimal("0.00")
        if do_deduct:
            # Replenish book stock by deducting from remaining non-expired batches of this material;
            # only deduct what is actually available (rest remains accounted via write-off audit).
            today = today_business_date()
            batches = db.execute(
                select(StockBatch)
                .where(
                    StockBatch.group_id == group_id,
                    StockBatch.material_id == usage.material_id,
                    StockBatch.status == 1,
                    StockBatch.remaining_qty > Decimal("0.00"),
                    StockBatch.expire_date >= today,
                )
                .order_by(StockBatch.expire_date.asc(), StockBatch.id.asc())
                .with_for_update()
            ).scalars().all()
            need = q2(usage.quantity)
            for b in batches:
                if need <= Decimal("0.00"):
                    break
                cur_rem = q2(b.remaining_qty)
                take = min(cur_rem, need)
                new_rem = q2(cur_rem - take)
                new_status = 2 if new_rem <= Decimal("0.00") else 1
                res = db.execute(
                    update(StockBatch)
                    .where(StockBatch.id == b.id, StockBatch.remaining_qty == cur_rem)
                    .values(
                        remaining_qty=new_rem,
                        status=new_status,
                    )
                )
                if res.rowcount == 1:
                    db.add(
                        StockUsage(
                            group_id=group_id,
                            material_id=usage.material_id,
                            batch_id=b.id,
                            quantity=take,
                            source="STOCKTAKE",
                            usage_status="DEDUCTED",
                            ref_id=usage.id,
                            operator_id=operator_id,
                        )
                    )
                    need = q2(need - take)
                    claimed_qty = q2(claimed_qty + take)

        resolved_mode = "DEDUCT_STOCK" if do_deduct else "WRITE_OFF"
        # CAS claim the usage row so two concurrent reconciles cannot both succeed
        claim_res = db.execute(
            update(StockUsage)
            .where(StockUsage.id == usage.id, StockUsage.usage_status == "PENDING_RECONCILE")
            .values(usage_status="RECONCILED")
        )
        if claim_res.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "该差异记录已被其他管理员核销")

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=operator_id,
                action="STOCK_RECONCILE",
                resource_type="STOCK_USAGE",
                resource_id=str(usage.id),
                detail=json.dumps(
                    {
                        "materialId": usage.material_id,
                        "shortageQty": float(q2(usage.quantity)),
                        "mode": resolved_mode,
                        "supplementDeductedQty": float(claimed_qty),
                        "remark": remark.strip(),
                    },
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        db.refresh(usage)
        return {
            "id": usage.id,
            "materialId": usage.material_id,
            "status": usage.usage_status,
            "shortageQty": float(q2(usage.quantity)),
            "mode": resolved_mode,
            "supplementDeductedQty": float(claimed_qty),
        }

    @staticmethod
    def list_pending_controlled_claims(
        db: Session, group_id: int, operator_id: int | None = None
    ) -> list[dict[str, Any]]:
        stmt = (
            select(StockUsage, Material, SysUser)
            .join(Material, Material.id == StockUsage.material_id)
            .join(SysUser, SysUser.id == StockUsage.operator_id)
            .where(
                StockUsage.group_id == group_id,
                StockUsage.usage_status == "PENDING_APPROVAL",
            )
        )
        if operator_id is not None:
            stmt = stmt.where(StockUsage.operator_id == operator_id)
        rows = db.execute(stmt.order_by(StockUsage.id.desc())).all()
        return [
            {
                "id": u.id,
                "materialId": m.id,
                "materialName": m.name,
                "hazardLevel": m.hazard_level,
                "quantity": float(q2(u.quantity)),
                "baseUnit": m.base_unit,
                "operatorId": u.operator_id,
                "operatorName": usr.real_name,
                "status": u.usage_status,
                "createdAt": u.created_at.isoformat() if u.created_at else None,
            }
            for u, m, usr in rows
        ]

    @classmethod
    def approve_controlled_claim(
        cls, db: Session, group_id: int, usage_id: int, approver_id: int, comment: str = ""
    ) -> dict[str, Any]:
        usage = db.execute(
            select(StockUsage).where(StockUsage.id == usage_id, StockUsage.group_id == group_id)
        ).scalar_one_or_none()
        if usage is None:
            raise AppError(404, 40401, "管控试剂领用单不存在或不属于当前课题组")
        if usage.usage_status != "PENDING_APPROVAL":
            raise AppError(409, 40901, f"当前领用单状态为 {usage.usage_status}，不可重复审批")
        if usage.operator_id == approver_id:
            raise AppError(403, 40301, "严禁自审：领用申请人不可审批本人管控试剂领用单")

        instance, is_final = ApprovalService.approve_step(
            db=db,
            group_id=group_id,
            biz_type="STOCK_CLAIM",
            biz_id=usage.id,
            applicant_id=usage.operator_id,
            approver_id=approver_id,
            comment=comment or "管控试剂领用审批通过",
        )
        if not is_final:
            ApprovalService.notify_user(
                db, group_id, usage.operator_id, "管控试剂审批进展", f"管控试剂领用单 #{usage.id} 已通过一级审批，待下一级审批。"
            )
            db.commit()
            return {
                "usageId": usage.id,
                "materialId": usage.material_id,
                "status": "PENDING_APPROVAL",
                "approvalInstanceId": instance.id,
                "approvalPendingNextStep": True,
            }

        claim = db.execute(
            update(StockUsage)
            .where(
                StockUsage.id == usage.id,
                StockUsage.group_id == group_id,
                StockUsage.usage_status == "PENDING_APPROVAL",
            )
            .values(usage_status="APPROVED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "该管控试剂领用单已被其他审批人处理")

        try:
            deduction = cls.deduct_fefo(
                db=db,
                group_id=group_id,
                material_id=usage.material_id,
                quantity=q2(usage.quantity),
                source="CONTROLLED_CLAIM",
                operator_id=usage.operator_id,
                ref_id=usage.id,
                existing_usage=usage,
            )
        except Exception:
            db.rollback()
            raise

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="STOCK_CONTROLLED_CLAIM_APPROVE",
                resource_type="STOCK_USAGE",
                resource_id=str(usage.id),
                detail=json.dumps(
                    {"materialId": usage.material_id, "quantity": float(q2(usage.quantity)), "batches": deduction["batches"]},
                    ensure_ascii=False,
                ),
            )
        )
        db.commit()
        deduction["usageId"] = usage.id
        deduction["approvalStatus"] = "APPROVED"
        return deduction

    @staticmethod
    def reject_controlled_claim(
        db: Session, group_id: int, usage_id: int, approver_id: int, reason: str = ""
    ) -> dict[str, Any]:
        usage = db.execute(
            select(StockUsage).where(StockUsage.id == usage_id, StockUsage.group_id == group_id)
        ).scalar_one_or_none()
        if usage is None:
            raise AppError(404, 40401, "管控试剂领用单不存在或不属于当前课题组")
        if usage.usage_status != "PENDING_APPROVAL":
            raise AppError(409, 40901, f"当前领用单状态为 {usage.usage_status}，不可驳回")
        if usage.operator_id == approver_id:
            raise AppError(403, 40301, "严禁自审：领用申请人不可驳回本人管控试剂领用单")

        ApprovalService.reject_instance(
            db=db,
            group_id=group_id,
            biz_type="STOCK_CLAIM",
            biz_id=usage.id,
            applicant_id=usage.operator_id,
            approver_id=approver_id,
            reason=reason or "管控试剂领用驳回",
        )
        claim = db.execute(
            update(StockUsage)
            .where(
                StockUsage.id == usage.id,
                StockUsage.group_id == group_id,
                StockUsage.usage_status == "PENDING_APPROVAL",
            )
            .values(usage_status="REJECTED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "该管控试剂领用单已被其他审批人处理")
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="STOCK_CONTROLLED_CLAIM_REJECT",
                resource_type="STOCK_USAGE",
                resource_id=str(usage.id),
                detail=json.dumps({"reason": reason}, ensure_ascii=False),
            )
        )
        db.commit()
        return {"usageId": usage.id, "materialId": usage.material_id, "status": "REJECTED"}

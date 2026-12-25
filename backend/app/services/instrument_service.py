from __future__ import annotations

import threading
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.core import SysGroupMember, SysUser
from app.models.ext import Instrument
from app.models.lab import Reservation
from app.services.approval_service import ApprovalService
from app.utils.time_util import iso_utc, now_naive_utc, to_naive_utc

_LOCK_GUARD = threading.Lock()
_INSTRUMENT_LOCKS: dict[int, threading.Lock] = {}


def _get_instrument_lock(instrument_id: int) -> threading.Lock:
    with _LOCK_GUARD:
        lock = _INSTRUMENT_LOCKS.get(instrument_id)
        if lock is None:
            lock = threading.Lock()
            _INSTRUMENT_LOCKS[instrument_id] = lock
        return lock


_to_naive_utc = to_naive_utc


def _serialize_instrument(inst: Instrument) -> dict[str, Any]:
    return {
        "id": inst.id,
        "groupId": inst.group_id,
        "assetCode": inst.asset_code,
        "name": inst.name,
        "model": inst.model,
        "location": inst.location,
        "managerId": inst.manager_id,
        "visibility": inst.visibility,
        "needApproval": bool(inst.need_approval),
        "maxHoursOnce": inst.max_hours_once,
        "status": inst.status,
    }


def _serialize_reservation(r: Reservation, instrument_name: str = "", user_name: str = "") -> dict[str, Any]:
    return {
        "id": r.id,
        "groupId": r.group_id,
        "instrumentId": r.instrument_id,
        "instrumentName": instrument_name,
        "userId": r.user_id,
        "userName": user_name,
        "startTime": iso_utc(r.start_time),
        "endTime": iso_utc(r.end_time),
        "status": r.status,
        "checkedInAt": iso_utc(r.checked_in_at),
        "note": r.note,
    }


class InstrumentService:
    """M7 仪器设备与并发防冲突预约服务（支持本组私有与跨组实例共享）."""

    @staticmethod
    def create_instrument(
        db: Session,
        group_id: int,
        manager_id: int,
        asset_code: str,
        name: str,
        model: str | None = None,
        location: str | None = None,
        visibility: str = "GROUP",
        need_approval: bool = False,
        max_hours_once: int = 4,
    ) -> dict[str, Any]:
        vis = visibility.strip().upper()
        if vis not in ("GROUP", "INSTANCE"):
            raise AppError(400, 40001, "仪器可见范围仅支持 GROUP 或 INSTANCE")
        if max_hours_once < 1 or max_hours_once > 72:
            raise AppError(400, 40001, "单次最大预约时长必须在 1~72 小时之间")

        mgr = db.execute(
            select(SysGroupMember).where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.user_id == manager_id,
                SysGroupMember.status == 1,
            )
        ).scalar_one_or_none()
        if mgr is None:
            raise AppError(400, 40001, "仪器负责人必须是本课题组在组活跃成员")

        inst = Instrument(
            group_id=group_id,
            asset_code=asset_code.strip(),
            name=name.strip(),
            model=model.strip() if model else None,
            location=location.strip() if location else None,
            manager_id=manager_id,
            visibility=vis,
            need_approval=1 if need_approval else 0,
            max_hours_once=max_hours_once,
            status="AVAILABLE",
        )
        db.add(inst)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"仪器资产编号 {asset_code} 在本课题组已存在")
        db.refresh(inst)
        return _serialize_instrument(inst)

    @staticmethod
    def list_visible_instruments(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(Instrument)
            .where(
                or_(
                    Instrument.group_id == group_id,
                    Instrument.visibility == "INSTANCE",
                )
            )
            .order_by(Instrument.id.asc())
        ).scalars().all()
        return [_serialize_instrument(i) for i in rows]

    @staticmethod
    def create_reservation(
        db: Session,
        group_id: int,
        user_id: int,
        instrument_id: int,
        start_time: datetime,
        end_time: datetime,
        note: str | None = None,
    ) -> dict[str, Any]:
        st = _to_naive_utc(start_time)
        et = _to_naive_utc(end_time)
        if et <= st:
            raise AppError(400, 40001, "预约结束时间必须晚于开始时间")
        if st < now_naive_utc() - timedelta(minutes=5):
            raise AppError(400, 40001, "预约开始时间不可早于当前时间")

        lock = _get_instrument_lock(instrument_id)
        with lock:
            stmt = select(Instrument).where(Instrument.id == instrument_id)
            if db.bind is not None and db.bind.dialect.name != "sqlite":
                stmt = stmt.with_for_update()
            inst = db.execute(stmt).scalar_one_or_none()
            if inst is None:
                raise AppError(404, 40401, "仪器设备不存在")
            if inst.group_id != group_id and inst.visibility != "INSTANCE":
                raise AppError(403, 40301, "越权拦截：该仪器为其他课题组私有设备，不可跨组预约")
            if inst.status != "AVAILABLE":
                raise AppError(409, 40901, f"该仪器当前状态为 {inst.status}，暂不可预约")

            duration_hours = (et - st).total_seconds() / 3600.0
            if duration_hours > float(inst.max_hours_once):
                raise AppError(400, 40001, f"单次预约时长超过该仪器上限（{inst.max_hours_once} 小时）")

            # Half-open interval overlap check: existing.start < new_end AND existing.end > new_start
            conflict = db.execute(
                select(Reservation.id)
                .where(
                    Reservation.instrument_id == instrument_id,
                    Reservation.status.in_(("PENDING", "CONFIRMED")),
                    Reservation.start_time < et,
                    Reservation.end_time > st,
                )
                .limit(1)
            ).scalar_one_or_none()
            if conflict is not None:
                raise AppError(409, 40902, "该仪器在所选时间段已被预约，请更换时段")

            # Instrument manager booking their own instrument auto-confirms to avoid self-approval deadlock
            initial_status = "PENDING" if (inst.need_approval == 1 and inst.manager_id != user_id) else "CONFIRMED"
            resv = Reservation(
                group_id=group_id,
                instrument_id=instrument_id,
                user_id=user_id,
                start_time=st,
                end_time=et,
                status=initial_status,
                note=note.strip() if note else None,
            )
            db.add(resv)
            db.flush()
            if initial_status == "PENDING":
                try:
                    ApprovalService.ensure_instance(db, inst.group_id, "RESERVATION", resv.id, user_id)
                except AppError:
                    pass
            db.commit()
            db.refresh(resv)
            usr = db.get(SysUser, user_id)
            return _serialize_reservation(resv, inst.name, usr.real_name if usr else "")

    @staticmethod
    def list_reservations(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(Reservation, Instrument.name, SysUser.real_name)
            .join(Instrument, Instrument.id == Reservation.instrument_id)
            .join(SysUser, SysUser.id == Reservation.user_id)
            .where(
                or_(
                    Reservation.group_id == group_id,
                    Instrument.group_id == group_id,
                )
            )
            .order_by(Reservation.start_time.desc())
        ).all()
        return [_serialize_reservation(r, iname, uname) for r, iname, uname in rows]

    @staticmethod
    def approve_reservation(
        db: Session, group_id: int, resv_id: int, approver_id: int, comment: str = ""
    ) -> dict[str, Any]:
        row = db.execute(
            select(Reservation, Instrument)
            .join(Instrument, Instrument.id == Reservation.instrument_id)
            .where(Reservation.id == resv_id)
        ).first()
        if row is None:
            raise AppError(404, 40401, "预约记录不存在")
        resv, inst = row
        if inst.group_id != group_id:
            raise AppError(403, 40301, "仅仪器所属课题组管理员可审批该预约")
        if resv.status != "PENDING":
            raise AppError(409, 40901, "预约单当前状态不可审批或已被处理")
        if resv.user_id == approver_id:
            raise AppError(403, 40301, "严禁自审：预约人不可审批本人预约单")

        instance, is_final = ApprovalService.approve_step(
            db=db,
            group_id=inst.group_id,
            biz_type="RESERVATION",
            biz_id=resv.id,
            applicant_id=resv.user_id,
            approver_id=approver_id,
            comment=comment or "仪器预约审批通过",
        )
        if not is_final:
            ApprovalService.notify_user(
                db, resv.group_id, resv.user_id, "仪器预约审批进展", f"仪器【{inst.name}】预约已通过一级审批，待下一级审批。"
            )
            db.commit()
            out = _serialize_reservation(resv, inst.name)
            out["approvalInstanceId"] = instance.id
            out["approvalPendingNextStep"] = True
            return out

        claim = db.execute(
            update(Reservation)
            .where(Reservation.id == resv_id, Reservation.status == "PENDING")
            .values(status="CONFIRMED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "预约单当前状态不可审批或已被处理")
        db.commit()
        db.expire(resv)
        db.refresh(resv)
        return _serialize_reservation(resv, inst.name)

    @staticmethod
    def reject_reservation(
        db: Session, group_id: int, resv_id: int, approver_id: int, reason: str = ""
    ) -> dict[str, Any]:
        row = db.execute(
            select(Reservation, Instrument)
            .join(Instrument, Instrument.id == Reservation.instrument_id)
            .where(Reservation.id == resv_id)
        ).first()
        if row is None:
            raise AppError(404, 40401, "预约记录不存在")
        resv, inst = row
        if inst.group_id != group_id:
            raise AppError(403, 40301, "仅仪器所属课题组管理员可驳回该预约")
        if resv.status != "PENDING":
            raise AppError(409, 40901, "预约单当前状态不可驳回")
        if resv.user_id == approver_id:
            raise AppError(403, 40301, "严禁自审：预约人不可驳回本人预约单")

        ApprovalService.reject_instance(
            db=db,
            group_id=inst.group_id,
            biz_type="RESERVATION",
            biz_id=resv.id,
            applicant_id=resv.user_id,
            approver_id=approver_id,
            reason=reason or "仪器预约驳回",
        )
        claim = db.execute(
            update(Reservation)
            .where(Reservation.id == resv_id, Reservation.status == "PENDING")
            .values(status="REJECTED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "预约单已被其他审批人处理")
        db.commit()
        db.expire(resv)
        db.refresh(resv)
        return _serialize_reservation(resv, inst.name)

    @staticmethod
    def check_in(db: Session, group_id: int, resv_id: int, user_id: int) -> dict[str, Any]:
        resv = db.execute(
            select(Reservation).where(Reservation.id == resv_id, Reservation.group_id == group_id)
        ).scalar_one_or_none()
        if resv is None:
            raise AppError(404, 40401, "预约记录不存在或不属于当前课题组")
        if resv.user_id != user_id:
            raise AppError(403, 40301, "仅预约人本人可执行上机签到")
        if resv.status != "CONFIRMED":
            raise AppError(409, 40901, f"当前状态 {resv.status} 不可签到")
        # Idempotent check-in: never overwrite the first check-in timestamp
        if resv.checked_in_at is not None:
            return _serialize_reservation(resv)
        now = now_naive_utc()
        if now > resv.end_time + timedelta(hours=2):
            raise AppError(409, 40901, "预约时段已结束超过 2 小时，无法补签到")
        claim = db.execute(
            update(Reservation)
            .where(
                Reservation.id == resv_id,
                Reservation.status == "CONFIRMED",
                Reservation.checked_in_at.is_(None),
            )
            .values(checked_in_at=now)
        )
        if claim.rowcount != 1:
            db.rollback()
            db.refresh(resv)
            return _serialize_reservation(resv)
        db.commit()
        db.expire(resv)
        db.refresh(resv)
        return _serialize_reservation(resv)

    @staticmethod
    def update_instrument_status(
        db: Session,
        group_id: int,
        instrument_id: int,
        status: str,
    ) -> dict[str, Any]:
        normalized = status.strip().upper()
        if normalized not in ("AVAILABLE", "MAINTENANCE", "DISABLED"):
            raise AppError(400, 40001, "仪器状态仅支持 AVAILABLE / MAINTENANCE / DISABLED")
        inst = db.execute(
            select(Instrument).where(Instrument.id == instrument_id, Instrument.group_id == group_id)
        ).scalar_one_or_none()
        if inst is None:
            raise AppError(404, 40401, "仪器不存在或不属于当前课题组")
        inst.status = normalized
        db.commit()
        db.refresh(inst)
        return _serialize_instrument(inst)

    @staticmethod
    def complete_or_cancel(
        db: Session,
        group_id: int,
        resv_id: int,
        actor_id: int,
        actor_role: str,
        target_status: str,
    ) -> dict[str, Any]:
        row = db.execute(
            select(Reservation, Instrument)
            .join(Instrument, Instrument.id == Reservation.instrument_id)
            .where(Reservation.id == resv_id)
        ).first()
        if row is None:
            raise AppError(404, 40401, "预约记录不存在")
        resv, inst = row
        is_owner = resv.user_id == actor_id and resv.group_id == group_id
        is_inst_admin = inst.group_id == group_id and actor_role in ("PI", "GROUP_ADMIN")
        if not (is_owner or is_inst_admin):
            raise AppError(403, 40301, "无权操作他人仪器预约")

        if target_status == "COMPLETED" and resv.checked_in_at is None:
            raise AppError(409, 40901, "请先完成上机签到后再结束使用")
        allowed_from = ("CONFIRMED",) if target_status == "COMPLETED" else ("PENDING", "CONFIRMED")
        claim = db.execute(
            update(Reservation)
            .where(Reservation.id == resv_id, Reservation.status.in_(allowed_from))
            .values(status=target_status)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, f"当前预约状态无法流转为 {target_status}")
        if target_status == "CANCELLED":
            ApprovalService.cancel_pending_instance(db, inst.group_id, "RESERVATION", resv.id, reason="预约已取消")
        db.commit()
        db.expire(resv)
        db.refresh(resv)
        return _serialize_reservation(resv, inst.name)

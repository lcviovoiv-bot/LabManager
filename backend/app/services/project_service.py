from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.core import SysAuditLog, SysGroupMember, SysUser
from app.models.lab import ExperimentData, ProgressReport, Project, ProjectHandover
from app.services.approval_service import ApprovalService
from app.services.stock_service import StockService

ALLOWED_TRANSITIONS = {
    "INITIATED": {"ACTIVE", "TERMINATED"},
    "ACTIVE": {"PAUSED", "CLOSED", "TERMINATED"},
    "PAUSED": {"ACTIVE", "TERMINATED"},
    "CLOSED": set(),
    "TERMINATED": set(),
}


def _now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _serialize_project(p: Project, owner_name: str) -> dict[str, Any]:
    return {
        "id": p.id,
        "projectCode": p.project_code,
        "name": p.name,
        "sourceType": p.source_type,
        "ownerId": p.owner_id,
        "ownerName": owner_name,
        "status": p.status,
        "objective": p.objective,
    }


class ProjectService:
    @staticmethod
    def create_project(
        db: Session,
        group_id: int,
        owner_id: int,
        project_code: str,
        name: str,
        source_type: str,
        objective: str | None = None,
        activate: bool = False,
        actor_id: int | None = None,
    ) -> dict[str, Any]:
        owner_mem = db.execute(
            select(SysGroupMember).where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.user_id == owner_id,
                SysGroupMember.status == 1,
            )
        ).scalar_one_or_none()
        if owner_mem is None:
            raise AppError(400, 40001, "课题负责人必须是本课题组在组活跃成员")

        proj = Project(
            group_id=group_id,
            project_code=project_code.strip(),
            name=name.strip(),
            source_type=source_type.strip().upper(),
            owner_id=owner_id,
            status="ACTIVE" if activate else "INITIATED",
            objective=objective,
        )
        db.add(proj)
        try:
            db.flush()
            db.add(
                SysAuditLog(
                    group_id=group_id,
                    operator_id=actor_id or owner_id,
                    action="PROJECT_CREATE",
                    resource_type="PROJECT",
                    resource_id=str(proj.id),
                    detail=json.dumps({"projectCode": proj.project_code, "ownerId": owner_id, "status": proj.status}, ensure_ascii=False),
                )
            )
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"课题编号 {project_code} 在本课题组已存在")
        db.refresh(proj)
        owner = db.get(SysUser, proj.owner_id)
        return _serialize_project(proj, owner.real_name if owner else "")

    @staticmethod
    def list_projects(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(Project, SysUser.real_name)
            .join(SysUser, SysUser.id == Project.owner_id)
            .where(Project.group_id == group_id)
            .order_by(Project.id.desc())
        ).all()
        return [_serialize_project(p, owner_name) for p, owner_name in rows]

    @staticmethod
    def transition_status(
        db: Session, group_id: int, project_id: int, target_status: str, actor_id: int | None = None
    ) -> dict[str, Any]:
        proj = db.execute(
            select(Project).where(Project.id == project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        cur_status = proj.status
        target = target_status.strip().upper()
        if target not in ALLOWED_TRANSITIONS.get(cur_status, set()):
            raise AppError(400, 40001, f"不允许从状态 {cur_status} 流转至 {target}")
        claim = db.execute(
            update(Project)
            .where(Project.id == project_id, Project.group_id == group_id, Project.status == cur_status)
            .values(status=target, updated_at=_now_naive())
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "课题状态已被其他操作变更，请刷新重试")
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=actor_id or proj.owner_id,
                action="PROJECT_STATUS_CHANGE",
                resource_type="PROJECT",
                resource_id=str(proj.id),
                detail=json.dumps({"from": cur_status, "to": target}, ensure_ascii=False),
            )
        )
        db.commit()
        return {"id": proj.id, "status": target}

    @staticmethod
    def lock_experiment_data(
        db: Session,
        group_id: int,
        project_id: int,
        uploader_id: int,
        batch_label: str,
        payload_text: str,
        file_object_key: str | None = None,
    ) -> dict[str, Any]:
        proj = db.execute(
            select(Project).where(Project.id == project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        if proj.status in ("CLOSED", "TERMINATED"):
            raise AppError(409, 40901, "已结题或终止的课题为只读归档态，禁止新增实验数据")

        if file_object_key:
            key_clean = file_object_key.strip()
            if ".." in key_clean or (key_clean.startswith("group_") and not key_clean.startswith(f"group_{group_id}/")):
                raise AppError(403, 40301, "越权拦截：实验数据引用的文件对象不属于当前课题组")

        digest = hashlib.sha256(f"{group_id}:{project_id}:{batch_label}:{payload_text}".encode("utf-8")).hexdigest()
        data = ExperimentData(
            group_id=group_id,
            project_id=project_id,
            batch_label=batch_label.strip(),
            file_object_key=file_object_key,
            content_hash=digest,
            payload_text=payload_text,
            is_locked=1,
            uploader_id=uploader_id,
        )
        db.add(data)
        db.commit()
        db.refresh(data)
        return {
            "id": data.id,
            "projectId": data.project_id,
            "batchLabel": data.batch_label,
            "contentHash": f"sha256:{data.content_hash}",
            "isLocked": True,
            "payloadText": data.payload_text,
            "createdAt": data.created_at.isoformat() if data.created_at else None,
        }

    @staticmethod
    def list_experiment_data(db: Session, group_id: int, project_id: int) -> list[dict[str, Any]]:
        proj = db.execute(select(Project.id).where(Project.id == project_id, Project.group_id == group_id)).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        rows = db.execute(
            select(ExperimentData, SysUser.real_name)
            .join(SysUser, SysUser.id == ExperimentData.uploader_id)
            .where(ExperimentData.group_id == group_id, ExperimentData.project_id == project_id)
            .order_by(ExperimentData.id.desc())
        ).all()
        return [
            {
                "id": d.id,
                "projectId": d.project_id,
                "batchLabel": d.batch_label,
                "contentHash": f"sha256:{d.content_hash}",
                "payloadText": d.payload_text,
                "isLocked": bool(d.is_locked),
                "uploaderName": uname,
                "createdAt": d.created_at.isoformat() if d.created_at else None,
            }
            for d, uname in rows
        ]

    @staticmethod
    def submit_progress_report(
        db: Session,
        group_id: int,
        author_id: int,
        project_id: int,
        period: str,
        content: str,
        usages: list[dict[str, Any]],
    ) -> dict[str, Any]:
        proj = db.execute(
            select(Project).where(Project.id == project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        if proj.status in ("CLOSED", "TERMINATED"):
            raise AppError(409, 40901, "已结题或终止的课题禁止提交进展报告")

        period_clean = period.strip()
        # Pre-check before any stock deduction to prevent double FEFO deduction on duplicate submissions
        dup = db.execute(
            select(ProgressReport.id).where(
                ProgressReport.project_id == project_id,
                ProgressReport.author_id == author_id,
                ProgressReport.period == period_clean,
            )
        ).scalar_one_or_none()
        if dup is not None:
            raise AppError(409, 40901, f"您在周期 {period_clean} 已提交过该课题的进展报告（#{dup}），禁止重复扣减库存")

        digest = hashlib.sha256(f"{group_id}:{project_id}:{period_clean}:{content}".encode("utf-8")).hexdigest()
        report = ProgressReport(
            group_id=group_id,
            project_id=project_id,
            author_id=author_id,
            period=period_clean,
            content=content,
            content_hash=digest,
        )
        db.add(report)
        try:
            db.flush()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"您在周期 {period_clean} 已提交过进展报告，禁止重复提交")

        deductions = []
        for u in usages:
            res = StockService.deduct_fefo(
                db=db,
                group_id=group_id,
                material_id=int(u["materialId"]),
                quantity=Decimal(str(u["quantity"])),
                source="PROGRESS_REPORT",
                operator_id=author_id,
                ref_id=report.id,
                unit=u.get("unit"),
            )
            deductions.append(res)

        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"您在周期 {period_clean} 已提交过进展报告（唯一约束拦截），库存扣减已回滚")
        return {
            "id": report.id,
            "reportId": report.id,
            "projectId": project_id,
            "period": report.period,
            "contentHash": f"sha256:{digest}",
            "stockDeduction": deductions,
        }

    @staticmethod
    def list_progress_reports(
        db: Session, group_id: int, project_id: int | None = None, author_id: int | None = None
    ) -> list[dict[str, Any]]:
        stmt = (
            select(ProgressReport, Project.name, SysUser.real_name)
            .join(Project, Project.id == ProgressReport.project_id)
            .join(SysUser, SysUser.id == ProgressReport.author_id)
            .where(ProgressReport.group_id == group_id)
        )
        if project_id is not None:
            stmt = stmt.where(ProgressReport.project_id == project_id)
        if author_id is not None:
            stmt = stmt.where(ProgressReport.author_id == author_id)
        rows = db.execute(stmt.order_by(ProgressReport.id.desc()).limit(200)).all()
        return [
            {
                "id": r.id,
                "projectId": r.project_id,
                "projectName": pname,
                "authorId": r.author_id,
                "authorName": uname,
                "period": r.period,
                "content": r.content,
                "contentHash": f"sha256:{r.content_hash}",
                "mentorComment": r.mentor_comment,
                "score": float(r.score) if r.score is not None else None,
                "createdAt": r.created_at.isoformat() if r.created_at else None,
            }
            for r, pname, uname in rows
        ]

    @staticmethod
    def review_progress_report(
        db: Session,
        group_id: int,
        report_id: int,
        reviewer_id: int,
        mentor_comment: str,
        score: Decimal | None,
    ) -> dict[str, Any]:
        rep = db.execute(
            select(ProgressReport).where(ProgressReport.id == report_id, ProgressReport.group_id == group_id)
        ).scalar_one_or_none()
        if rep is not None and rep.author_id == reviewer_id:
            raise AppError(403, 40301, "严禁自评：进展报告作者不可给自己评分或批注")
        if rep is None:
            raise AppError(404, 40401, "进展报告不存在或不属于当前课题组")
        if score is not None and (Decimal(str(score)) < 0 or Decimal(str(score)) > Decimal("100")):
            raise AppError(400, 40001, "评分须在 0~100 分之间")
        rep.mentor_comment = (mentor_comment or "").strip() or None
        rep.score = Decimal(str(score)).quantize(Decimal("0.01")) if score is not None else rep.score
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=reviewer_id,
                action="PROGRESS_REPORT_REVIEW",
                resource_type="PROGRESS_REPORT",
                resource_id=str(rep.id),
                detail=json.dumps({"score": float(rep.score) if rep.score is not None else None}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(rep)
        return {
            "id": rep.id,
            "mentorComment": rep.mentor_comment,
            "score": float(rep.score) if rep.score is not None else None,
        }

    @staticmethod
    def create_handover(
        db: Session,
        group_id: int,
        project_id: int,
        from_user_id: int,
        to_user_id: int,
        checklist: dict[str, Any] | None = None,
        actor_role: str = "MEMBER",
    ) -> dict[str, Any]:
        stmt = select(Project).where(Project.id == project_id, Project.group_id == group_id)
        if db.bind is not None and db.bind.dialect.name != "sqlite":
            stmt = stmt.with_for_update()
        proj = db.execute(stmt).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        if proj.status in ("CLOSED", "TERMINATED"):
            raise AppError(409, 40901, f"课题已{('结题' if proj.status == 'CLOSED' else '终止')}归档，不可再发起负责人交接")
        if proj.owner_id != from_user_id and actor_role not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "仅课题当前负责人或课题组管理员可发起课题交接")
        actual_from = proj.owner_id
        if to_user_id == actual_from:
            raise AppError(400, 40001, "交接接收人不能与当前课题负责人相同")

        target_mem = db.execute(
            select(SysGroupMember).where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.user_id == to_user_id,
                SysGroupMember.status == 1,
            )
        ).scalar_one_or_none()
        if target_mem is None:
            raise AppError(400, 40001, "交接接收人必须是本课题组在组活跃成员")

        existing_pending = db.execute(
            select(ProjectHandover.id).where(
                ProjectHandover.project_id == project_id,
                ProjectHandover.status == "PENDING",
            )
        ).scalar_one_or_none()
        if existing_pending is not None:
            raise AppError(409, 40901, f"该课题已存在待审批交接单 #{existing_pending}，请先完成审批或撤销后再发起")

        ho = ProjectHandover(
            group_id=group_id,
            project_id=project_id,
            from_user_id=actual_from,
            to_user_id=to_user_id,
            checklist_json=json.dumps(checklist or {"protocols": True, "data": True}, ensure_ascii=False),
            status="PENDING",
        )
        db.add(ho)
        db.flush()
        try:
            ApprovalService.ensure_instance(db, group_id, "HANDOVER", ho.id, actual_from)
        except AppError:
            pass
        db.commit()
        db.refresh(ho)
        return {
            "id": ho.id,
            "projectId": ho.project_id,
            "fromUserId": ho.from_user_id,
            "toUserId": ho.to_user_id,
            "status": ho.status,
        }

    @staticmethod
    def list_handovers(db: Session, group_id: int, project_id: int | None = None) -> list[dict[str, Any]]:
        stmt = select(ProjectHandover).where(ProjectHandover.group_id == group_id)
        if project_id is not None:
            stmt = stmt.where(ProjectHandover.project_id == project_id)
        rows = db.execute(stmt.order_by(ProjectHandover.id.desc()).limit(200)).scalars().all()
        names = {
            u.id: u.real_name
            for u in db.execute(select(SysUser).where(SysUser.id.in_({r.from_user_id for r in rows} | {r.to_user_id for r in rows}))).scalars().all()
        } if rows else {}
        proj_names = {
            p.id: p.name
            for p in db.execute(select(Project).where(Project.id.in_({r.project_id for r in rows}))).scalars().all()
        } if rows else {}
        return [
            {
                "id": r.id,
                "projectId": r.project_id,
                "projectName": proj_names.get(r.project_id, ""),
                "fromUserId": r.from_user_id,
                "fromUserName": names.get(r.from_user_id, ""),
                "toUserId": r.to_user_id,
                "toUserName": names.get(r.to_user_id, ""),
                "status": r.status,
                "createdAt": r.created_at.isoformat() if r.created_at else None,
            }
            for r in rows
        ]

    @staticmethod
    def cancel_handover(db: Session, group_id: int, handover_id: int, actor_id: int, actor_role: str) -> dict[str, Any]:
        ho = db.execute(
            select(ProjectHandover).where(ProjectHandover.id == handover_id, ProjectHandover.group_id == group_id)
        ).scalar_one_or_none()
        if ho is None:
            raise AppError(404, 40401, "课题交接单不存在或不属于当前课题组")
        if ho.status != "PENDING":
            raise AppError(409, 40901, f"交接单当前状态为 {ho.status}，不可撤销")
        if ho.from_user_id != actor_id and actor_role not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "仅发起人本人或课题组管理员可撤销交接单")
        claim = db.execute(
            update(ProjectHandover)
            .where(ProjectHandover.id == ho.id, ProjectHandover.status == "PENDING")
            .values(status="CANCELLED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "交接单已被其他操作处理")
        ApprovalService.cancel_pending_instance(db, group_id, "HANDOVER", ho.id, reason="课题交接单已撤销")
        db.commit()
        return {"handoverId": handover_id, "status": "CANCELLED"}

    @staticmethod
    def reject_handover(
        db: Session, group_id: int, handover_id: int, approver_id: int, reason: str = ""
    ) -> dict[str, Any]:
        ho = db.execute(
            select(ProjectHandover).where(
                ProjectHandover.id == handover_id,
                ProjectHandover.group_id == group_id,
            )
        ).scalar_one_or_none()
        if ho is None:
            raise AppError(404, 40401, "课题交接单不存在或不属于当前课题组")
        if ho.status != "PENDING":
            raise AppError(409, 40901, f"交接单当前状态为 {ho.status}，不可驳回")
        if ho.from_user_id == approver_id:
            raise AppError(403, 40301, "严禁自审：移交人不可驳回本人课题交接单")

        ApprovalService.reject_instance(
            db=db,
            group_id=group_id,
            biz_type="HANDOVER",
            biz_id=ho.id,
            applicant_id=ho.from_user_id,
            approver_id=approver_id,
            reason=reason or "课题交接驳回",
        )
        claim = db.execute(
            update(ProjectHandover)
            .where(
                ProjectHandover.id == ho.id,
                ProjectHandover.group_id == group_id,
                ProjectHandover.status == "PENDING",
            )
            .values(status="REJECTED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "课题交接单已被其他审批人处理")
        db.commit()
        return {"handoverId": ho.id, "projectId": ho.project_id, "status": "REJECTED"}

    @staticmethod
    def approve_handover(
        db: Session, group_id: int, handover_id: int, approver_id: int, comment: str = ""
    ) -> dict[str, Any]:
        ho = db.execute(
            select(ProjectHandover).where(
                ProjectHandover.id == handover_id,
                ProjectHandover.group_id == group_id,
            )
        ).scalar_one_or_none()
        if ho is None:
            raise AppError(404, 40401, "课题交接单不存在或不属于当前课题组")
        if ho.status != "PENDING":
            raise AppError(409, 40901, f"交接单当前状态为 {ho.status}，不可重复审批")
        if ho.from_user_id == approver_id:
            raise AppError(403, 40301, "严禁自审：移交人不可审批本人课题交接单")

        instance, is_final = ApprovalService.approve_step(
            db=db,
            group_id=group_id,
            biz_type="HANDOVER",
            biz_id=ho.id,
            applicant_id=ho.from_user_id,
            approver_id=approver_id,
            comment=comment or "课题交接审批通过",
        )
        if not is_final:
            ApprovalService.notify_user(
                db, group_id, ho.from_user_id, "课题交接审批进展", f"课题交接单 #{ho.id} 已通过一级审批，待下一级审批。"
            )
            db.commit()
            return {
                "handoverId": ho.id,
                "projectId": ho.project_id,
                "status": "PENDING",
                "approvalInstanceId": instance.id,
                "approvalPendingNextStep": True,
            }

        claim = db.execute(
            update(ProjectHandover)
            .where(
                ProjectHandover.id == ho.id,
                ProjectHandover.group_id == group_id,
                ProjectHandover.status == "PENDING",
            )
            .values(status="APPROVED")
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "课题交接单已被其他审批人处理")

        proj = db.execute(
            select(Project).where(Project.id == ho.project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            db.rollback()
            raise AppError(404, 40401, "关联课题不存在")
        if proj.status in ("CLOSED", "TERMINATED"):
            db.rollback()
            raise AppError(409, 40901, "课题已结题或终止，禁止变更负责人")
        if proj.owner_id != ho.from_user_id:
            db.rollback()
            raise AppError(409, 40901, "课题当前负责人已发生变更，该历史交接单已失效，请撤销后重新发起")

        target_active = db.execute(
            select(SysGroupMember.id).where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.user_id == ho.to_user_id,
                SysGroupMember.status == 1,
            )
        ).scalar_one_or_none()
        if target_active is None:
            db.rollback()
            raise AppError(409, 40901, "接收人已不在本组活跃名单中，无法完成交接")

        upd_proj = db.execute(
            update(Project)
            .where(Project.id == proj.id, Project.group_id == group_id, Project.owner_id == ho.from_user_id)
            .values(owner_id=ho.to_user_id, updated_at=_now_naive())
        )
        if upd_proj.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "课题负责人并发变更冲突，请刷新重试")

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=approver_id,
                action="PROJECT_HANDOVER_APPROVE",
                resource_type="PROJECT",
                resource_id=str(proj.id),
                detail=json.dumps({"fromUserId": ho.from_user_id, "toUserId": ho.to_user_id}, ensure_ascii=False),
            )
        )
        db.commit()
        return {
            "handoverId": ho.id,
            "projectId": proj.id,
            "newOwnerId": ho.to_user_id,
            "status": "APPROVED",
        }

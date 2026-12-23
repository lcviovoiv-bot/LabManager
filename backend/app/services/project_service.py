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
from app.models.core import SysGroupMember, SysUser
from app.models.lab import ExperimentData, ProgressReport, Project, ProjectHandover
from app.services.stock_service import StockService

ALLOWED_TRANSITIONS = {
    "INITIATED": {"ACTIVE", "TERMINATED"},
    "ACTIVE": {"PAUSED", "CLOSED", "TERMINATED"},
    "PAUSED": {"ACTIVE", "TERMINATED"},
    "CLOSED": set(),
    "TERMINATED": set(),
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
            status="ACTIVE",
            objective=objective,
        )
        db.add(proj)
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, f"课题编号 {project_code} 在本课题组已存在")
        db.refresh(proj)
        owner = db.get(SysUser, proj.owner_id)
        return {
            "id": proj.id,
            "projectCode": proj.project_code,
            "name": proj.name,
            "sourceType": proj.source_type,
            "ownerId": proj.owner_id,
            "ownerName": owner.real_name if owner else "",
            "status": proj.status,
            "objective": proj.objective,
        }

    @staticmethod
    def list_projects(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(Project, SysUser.real_name)
            .join(SysUser, SysUser.id == Project.owner_id)
            .where(Project.group_id == group_id)
            .order_by(Project.id.desc())
        ).all()
        return [
            {
                "id": p.id,
                "projectCode": p.project_code,
                "name": p.name,
                "sourceType": p.source_type,
                "ownerId": p.owner_id,
                "ownerName": owner_name,
                "status": p.status,
                "objective": p.objective,
            }
            for p, owner_name in rows
        ]

    @staticmethod
    def transition_status(db: Session, group_id: int, project_id: int, target_status: str) -> dict[str, Any]:
        proj = db.execute(
            select(Project).where(Project.id == project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
        target = target_status.strip().upper()
        if target not in ALLOWED_TRANSITIONS.get(proj.status, set()):
            raise AppError(400, 40001, f"不允许从状态 {proj.status} 流转至 {target}")
        proj.status = target
        proj.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
        return {"id": proj.id, "status": proj.status}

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

        digest = hashlib.sha256(f"{group_id}:{project_id}:{batch_label}:{payload_text}".encode("utf-8")).hexdigest()
        data = ExperimentData(
            group_id=group_id,
            project_id=project_id,
            batch_label=batch_label.strip(),
            file_object_key=file_object_key,
            content_hash=digest,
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
        }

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

        digest = hashlib.sha256(f"{group_id}:{project_id}:{period}:{content}".encode("utf-8")).hexdigest()
        report = ProgressReport(
            group_id=group_id,
            project_id=project_id,
            author_id=author_id,
            period=period.strip(),
            content=content,
            content_hash=digest,
        )
        db.add(report)
        db.flush()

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
            )
            deductions.append(res)

        db.commit()
        return {
            "reportId": report.id,
            "projectId": project_id,
            "period": report.period,
            "contentHash": f"sha256:{digest}",
            "stockDeduction": deductions,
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
        proj = db.execute(
            select(Project).where(Project.id == project_id, Project.group_id == group_id)
        ).scalar_one_or_none()
        if proj is None:
            raise AppError(404, 40401, "课题不存在或不属于当前课题组")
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

        ho = ProjectHandover(
            group_id=group_id,
            project_id=project_id,
            from_user_id=actual_from,
            to_user_id=to_user_id,
            checklist_json=json.dumps(checklist or {"protocols": True, "data": True}, ensure_ascii=False),
            status="PENDING",
        )
        db.add(ho)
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
    def approve_handover(db: Session, group_id: int, handover_id: int, approver_id: int) -> dict[str, Any]:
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

        proj.owner_id = ho.to_user_id
        proj.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
        db.commit()
        return {
            "handoverId": ho.id,
            "projectId": proj.id,
            "newOwnerId": proj.owner_id,
            "status": "APPROVED",
        }

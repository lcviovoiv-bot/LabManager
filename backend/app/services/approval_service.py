from __future__ import annotations

import json
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.core import ApprovalFlow, ApprovalInstance, ApprovalTask, SysGroupMember, SysRole, SysUser
from app.models.lab import Notification

# Default 1-step flows matching the API role guards (keeps existing single-step UX & tests working by default)
_DEFAULT_NODES: dict[str, list[dict[str, Any]]] = {
    "PURCHASE": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN", "FINANCE_ADMIN"], "minAmount": 0, "skipSelf": True}],
    "REIMBURSEMENT": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN", "FINANCE_ADMIN"], "minAmount": 0, "skipSelf": True}],
    "LEAVE": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN"], "minAmount": 0, "skipSelf": True}],
    "RESERVATION": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN"], "minAmount": 0, "skipSelf": True}],
    "HANDOVER": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN"], "minAmount": 0, "skipSelf": True}],
    "STOCK_CLAIM": [{"stepOrder": 1, "roleCodes": ["PI", "GROUP_ADMIN"], "minAmount": 0, "skipSelf": True}],
}

_BIZ_TYPES = ("PURCHASE", "REIMBURSEMENT", "LEAVE", "RESERVATION", "HANDOVER", "STOCK_CLAIM")
_ALLOWED_APPROVER_ROLES = {"PI", "GROUP_ADMIN", "FINANCE_ADMIN"}
_ALLOWED_APPROVER_ROLES_BY_BIZ: dict[str, set[str]] = {
    "PURCHASE": {"PI", "GROUP_ADMIN", "FINANCE_ADMIN"},
    "REIMBURSEMENT": {"PI", "GROUP_ADMIN", "FINANCE_ADMIN"},
    "LEAVE": {"PI", "GROUP_ADMIN"},
    "RESERVATION": {"PI", "GROUP_ADMIN"},
    "HANDOVER": {"PI", "GROUP_ADMIN"},
    "STOCK_CLAIM": {"PI", "GROUP_ADMIN"},
}


def _allowed_roles_for(biz_type: str | None) -> set[str]:
    if not biz_type:
        return _ALLOWED_APPROVER_ROLES
    return _ALLOWED_APPROVER_ROLES_BY_BIZ.get(biz_type.strip().upper(), {"PI", "GROUP_ADMIN"})


def _now_naive() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


class ApprovalService:
    """DB-backed approval flow engine using approval_flow / approval_instance / approval_task.

    Features:
    - Customizable per-group nodes_json with roleCodes / approverIds, minAmount branch, skipSelf.
    - Auto-skips self-approval tasks and merges consecutive nodes that resolve to the same approver set.
    - Caller must hold a PENDING task on the current active step to approve/reject.
    """

    @staticmethod
    def _normalize_nodes(raw_nodes: Any, biz_type: str | None = None) -> list[dict[str, Any]]:
        if isinstance(raw_nodes, dict):
            raw_nodes = raw_nodes.get("nodes", [])
        if not isinstance(raw_nodes, list):
            raise AppError(400, 40001, "审批流节点必须是数组（或含 nodes 数组的对象）")
        allowed_roles = _allowed_roles_for(biz_type)
        nodes: list[dict[str, Any]] = []
        for idx, n in enumerate(raw_nodes):
            if not isinstance(n, dict):
                raise AppError(400, 40001, f"审批流第 {idx + 1} 个节点格式非法")
            role_codes = n.get("roleCodes") or n.get("roles") or []
            approver_ids = n.get("approverIds") or n.get("userIds") or []
            if not role_codes and not approver_ids:
                raise AppError(400, 40001, f"审批流第 {idx + 1} 个节点必须配置 roleCodes 或 approverIds")
            min_amt = Decimal(str(n.get("minAmount") or 0))
            if min_amt < 0:
                raise AppError(400, 40001, "节点 minAmount 不能为负数")
            if n.get("skipSelf") is False:
                raise AppError(400, 40001, "安全策略禁止关闭 skipSelf，严禁配置允许自审的审批节点")
            norm_roles = [str(r).strip().upper() for r in role_codes]
            invalid_roles = [r for r in norm_roles if r not in allowed_roles]
            if invalid_roles:
                raise AppError(
                    400,
                    40001,
                    f"审批节点角色非法：{', '.join(invalid_roles)}（当前业务仅允许 {', '.join(sorted(allowed_roles))}）",
                )
            nodes.append(
                {
                    "stepOrder": idx + 1,
                    "roleCodes": norm_roles,
                    "approverIds": [int(u) for u in approver_ids],
                    "minAmount": float(min_amt),
                    "skipSelf": True,
                    "isDelegated": bool(n.get("isDelegated", False)),
                }
            )
        if not nodes:
            raise AppError(400, 40001, "审批流至少需要一个审批节点")
        return nodes

    @staticmethod
    def get_effective_nodes(db: Session, group_id: int, biz_type: str) -> list[dict[str, Any]]:
        bt = biz_type.strip().upper()
        flow = db.execute(
            select(ApprovalFlow)
            .where(ApprovalFlow.group_id == group_id, ApprovalFlow.biz_type == bt, ApprovalFlow.is_active == 1)
            .order_by(ApprovalFlow.id.desc())
            .limit(1)
        ).scalars().first()
        if flow is None:
            return _DEFAULT_NODES.get(bt, _DEFAULT_NODES["PURCHASE"])
        try:
            parsed = json.loads(flow.nodes_json)
            return ApprovalService._normalize_nodes(parsed, biz_type=bt)
        except AppError:
            return _DEFAULT_NODES.get(bt, _DEFAULT_NODES["PURCHASE"])
        except Exception:
            return _DEFAULT_NODES.get(bt, _DEFAULT_NODES["PURCHASE"])

    @staticmethod
    def configure_flow(db: Session, group_id: int, biz_type: str, flow_name: str, nodes: Any, user_id: int) -> dict[str, Any]:
        bt = biz_type.strip().upper()
        if bt not in _BIZ_TYPES:
            raise AppError(400, 40001, f"业务类型仅支持 {', '.join(_BIZ_TYPES)}")
        allowed_roles = _allowed_roles_for(bt)
        norm_nodes = ApprovalService._normalize_nodes(nodes, biz_type=bt)
        explicit_ids = {uid for node in norm_nodes for uid in node.get("approverIds", [])}
        if explicit_ids:
            eligible_rows = db.execute(
                select(SysGroupMember.user_id, SysRole.role_code)
                .join(SysRole, SysRole.id == SysGroupMember.role_id)
                .join(SysUser, SysUser.id == SysGroupMember.user_id)
                .where(
                    SysGroupMember.group_id == group_id,
                    SysGroupMember.status == 1,
                    SysUser.status == 1,
                    SysGroupMember.user_id.in_(explicit_ids),
                )
            ).all()
            eligible_map = {int(uid): rcode for uid, rcode in eligible_rows}
            for uid in sorted(explicit_ids):
                if uid not in eligible_map:
                    raise AppError(400, 40001, f"指定审批人（用户 #{uid}）不是本课题组在组活跃成员")
                if eligible_map[uid] not in allowed_roles:
                    raise AppError(400, 40001, f"指定审批人（用户 #{uid}）不具备当前业务的审批角色权限")
        db.execute(
            update(ApprovalFlow)
            .where(ApprovalFlow.group_id == group_id, ApprovalFlow.biz_type == bt)
            .values(is_active=0)
        )
        flow = ApprovalFlow(
            group_id=group_id,
            biz_type=bt,
            flow_name=(flow_name or f"{bt} 自定义审批流").strip()[:128],
            nodes_json=json.dumps(norm_nodes, ensure_ascii=False),
            is_active=1,
        )
        db.add(flow)
        db.flush()
        return {"id": flow.id, "bizType": bt, "flowName": flow.flow_name, "nodes": norm_nodes, "isDefault": False}

    @staticmethod
    def list_flows(db: Session, group_id: int) -> list[dict[str, Any]]:
        flows = db.execute(
            select(ApprovalFlow).where(ApprovalFlow.group_id == group_id, ApprovalFlow.is_active == 1)
        ).scalars().all()
        by_biz = {f.biz_type: f for f in flows}
        result = []
        for bt in _BIZ_TYPES:
            f = by_biz.get(bt)
            if f is not None:
                try:
                    nodes = ApprovalService._normalize_nodes(json.loads(f.nodes_json), biz_type=bt)
                except Exception:
                    nodes = ApprovalService._normalize_nodes(_DEFAULT_NODES.get(bt, []), biz_type=bt)
                result.append({"id": f.id, "bizType": bt, "flowName": f.flow_name, "nodes": nodes, "isDefault": False})
            else:
                result.append(
                    {
                        "id": None,
                        "bizType": bt,
                        "flowName": f"{bt} 默认单级审批流",
                        "nodes": _DEFAULT_NODES.get(bt, []),
                        "isDefault": True,
                    }
                )
        return result

    @staticmethod
    def ensure_instance(
        db: Session,
        group_id: int,
        biz_type: str,
        biz_id: int,
        applicant_id: int,
        amount: Decimal = Decimal("0"),
    ) -> ApprovalInstance:
        bt = biz_type.strip().upper()
        allowed_roles = _allowed_roles_for(bt)
        existing = db.execute(
            select(ApprovalInstance)
            .where(
                ApprovalInstance.group_id == group_id,
                ApprovalInstance.biz_type == bt,
                ApprovalInstance.biz_id == biz_id,
                ApprovalInstance.status == "PENDING",
            )
            .order_by(ApprovalInstance.id.desc())
            .limit(1)
        ).scalars().first()
        if existing is not None:
            return existing

        # Load active group members with their roles
        member_rows = db.execute(
            select(SysGroupMember.user_id, SysRole.role_code)
            .join(SysRole, SysRole.id == SysGroupMember.role_id)
            .join(SysUser, SysUser.id == SysGroupMember.user_id)
            .where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.status == 1,
                SysUser.status == 1,
            )
        ).all()
        uid_roles: dict[int, str] = {int(uid): role_code for uid, role_code in member_rows}

        raw_nodes = ApprovalService.get_effective_nodes(db, group_id, bt)
        planned_steps: list[tuple[list[int], bool]] = []
        for node in raw_nodes:
            if Decimal(str(node.get("minAmount", 0))) > Decimal(str(amount or 0)):
                continue
            role_set = set(node.get("roleCodes") or [])
            candidates = {
                uid for uid, rcode in uid_roles.items() if rcode in role_set and rcode in allowed_roles
            }
            explicit = set(node.get("approverIds") or [])
            if explicit:
                candidates = {uid for uid in explicit if uid in uid_roles and uid_roles[uid] in allowed_roles}
            if node.get("skipSelf", True):
                candidates.discard(applicant_id)
            sorted_uids = sorted(candidates)
            if not sorted_uids:
                # Entire node skipped (e.g. all candidates are the applicant themselves)
                continue
            # Merge consecutive nodes resolving to identical approver set (同人节点自动合并)
            if planned_steps and planned_steps[-1][0] == sorted_uids:
                continue
            planned_steps.append((sorted_uids, bool(node.get("isDelegated", False))))

        if not planned_steps:
            # Fallback: all non-applicant active members whose role is allowed for this biz_type
            fallback_uids = sorted(
                uid for uid, rcode in uid_roles.items() if uid != applicant_id and rcode in allowed_roles
            )
            if not fallback_uids:
                raise AppError(409, 40901, "课题组内除申请人外无可用审批人（需配置具备对应审批角色的其他成员后再提交）")
            planned_steps = [(fallback_uids, False)]

        instance = ApprovalInstance(
            group_id=group_id,
            biz_type=bt,
            biz_id=biz_id,
            applicant_id=applicant_id,
            status="PENDING",
        )
        db.add(instance)
        db.flush()

        for step_idx, (uids, is_delegated) in enumerate(planned_steps, start=1):
            for uid in uids:
                db.add(
                    ApprovalTask(
                        instance_id=instance.id,
                        step_order=step_idx,
                        approver_id=uid,
                        is_delegated=1 if is_delegated else 0,
                        status="PENDING",
                    )
                )
        db.flush()
        return instance

    @staticmethod
    def current_pending_step(db: Session, instance_id: int) -> tuple[int | None, list[ApprovalTask]]:
        pending = db.execute(
            select(ApprovalTask)
            .where(ApprovalTask.instance_id == instance_id, ApprovalTask.status == "PENDING")
            .order_by(ApprovalTask.step_order.asc(), ApprovalTask.id.asc())
        ).scalars().all()
        if not pending:
            return None, []
        cur_step = pending[0].step_order
        return cur_step, [t for t in pending if t.step_order == cur_step]

    @staticmethod
    def _heal_orphaned_step_tasks(
        db: Session,
        group_id: int,
        instance: ApprovalInstance,
        cur_step: int,
        cur_tasks: list[ApprovalTask],
    ) -> list[ApprovalTask]:
        """If all assignees of the current step departed or lost approval roles, escalate to active allowed roles."""
        allowed_roles = _allowed_roles_for(instance.biz_type)
        member_rows = db.execute(
            select(SysGroupMember.user_id, SysRole.role_code)
            .join(SysRole, SysRole.id == SysGroupMember.role_id)
            .join(SysUser, SysUser.id == SysGroupMember.user_id)
            .where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.status == 1,
                SysUser.status == 1,
            )
        ).all()
        active_roles = {int(uid): rcode for uid, rcode in member_rows}
        valid_tasks = [
            t
            for t in cur_tasks
            if t.approver_id != instance.applicant_id
            and active_roles.get(t.approver_id) in allowed_roles
        ]
        if valid_tasks:
            return valid_tasks

        fallback_uids = sorted(
            uid for uid, rcode in active_roles.items() if uid != instance.applicant_id and rcode in allowed_roles
        )
        if not fallback_uids:
            return cur_tasks

        now = _now_naive()
        db.execute(
            update(ApprovalTask)
            .where(
                ApprovalTask.instance_id == instance.id,
                ApprovalTask.step_order == cur_step,
                ApprovalTask.status == "PENDING",
            )
            .values(status="SKIPPED", comment="原审批人已离组或无审批权限，系统自动升级至活跃管理员", handled_at=now)
        )
        new_tasks: list[ApprovalTask] = []
        for uid in fallback_uids:
            task = ApprovalTask(
                instance_id=instance.id,
                step_order=cur_step,
                approver_id=uid,
                is_delegated=1,
                status="PENDING",
            )
            db.add(task)
            new_tasks.append(task)
        db.flush()
        return new_tasks

    @staticmethod
    def approve_step(
        db: Session,
        group_id: int,
        biz_type: str,
        biz_id: int,
        applicant_id: int,
        approver_id: int,
        amount: Decimal = Decimal("0"),
        comment: str = "",
    ) -> tuple[ApprovalInstance, bool]:
        """Advance approval one step. Returns (instance, is_final_approved)."""
        if applicant_id == approver_id:
            raise AppError(403, 40301, "严禁自审：申请人不可审批本人单据")
        instance = ApprovalService.ensure_instance(db, group_id, biz_type, biz_id, applicant_id, amount)
        cur_step, cur_tasks = ApprovalService.current_pending_step(db, instance.id)
        if cur_step is None:
            raise AppError(409, 40901, "审批流程已结束，无待处理节点")
        cur_tasks = ApprovalService._heal_orphaned_step_tasks(db, group_id, instance, cur_step, cur_tasks)

        caller_task = next((t for t in cur_tasks if t.approver_id == approver_id), None)
        if caller_task is None:
            raise AppError(403, 40301, f"当前处于第 {cur_step} 级审批，您不是该节点的待办审批人")

        now = _now_naive()
        claim = db.execute(
            update(ApprovalTask)
            .where(ApprovalTask.id == caller_task.id, ApprovalTask.status == "PENDING")
            .values(status="APPROVED", comment=(comment or "同意")[:512], handled_at=now)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "该审批任务已被处理，请刷新后查看")

        # Other parallel tasks in the same step become SKIPPED (any-one-of-node semantics)
        db.execute(
            update(ApprovalTask)
            .where(
                ApprovalTask.instance_id == instance.id,
                ApprovalTask.step_order == cur_step,
                ApprovalTask.status == "PENDING",
            )
            .values(status="SKIPPED", comment="同节点已由他人完成审批", handled_at=now)
        )
        db.flush()

        remaining_steps = db.execute(
            select(ApprovalTask.id).where(
                ApprovalTask.instance_id == instance.id,
                ApprovalTask.status == "PENDING",
            ).limit(1)
        ).first()

        if remaining_steps is None:
            db.execute(
                update(ApprovalInstance)
                .where(ApprovalInstance.id == instance.id, ApprovalInstance.status == "PENDING")
                .values(status="APPROVED", finished_at=now)
            )
            db.refresh(instance)
            return instance, True

        db.expire(instance)
        return instance, False

    @staticmethod
    def reject_instance(
        db: Session,
        group_id: int,
        biz_type: str,
        biz_id: int,
        applicant_id: int,
        approver_id: int,
        amount: Decimal = Decimal("0"),
        reason: str = "",
    ) -> ApprovalInstance:
        if applicant_id == approver_id:
            raise AppError(403, 40301, "严禁自审：申请人不可驳回本人单据")
        instance = ApprovalService.ensure_instance(db, group_id, biz_type, biz_id, applicant_id, amount)
        cur_step, cur_tasks = ApprovalService.current_pending_step(db, instance.id)
        if cur_step is None:
            raise AppError(409, 40901, "审批流程已结束，不可再驳回")
        cur_tasks = ApprovalService._heal_orphaned_step_tasks(db, group_id, instance, cur_step, cur_tasks)
        caller_task = next((t for t in cur_tasks if t.approver_id == approver_id), None)
        if caller_task is None:
            raise AppError(403, 40301, f"当前处于第 {cur_step} 级审批，您不是该节点的待办审批人")

        now = _now_naive()
        db.execute(
            update(ApprovalTask)
            .where(ApprovalTask.id == caller_task.id, ApprovalTask.status == "PENDING")
            .values(status="REJECTED", comment=(reason or "驳回")[:512], handled_at=now)
        )
        db.execute(
            update(ApprovalTask)
            .where(ApprovalTask.instance_id == instance.id, ApprovalTask.status == "PENDING")
            .values(status="SKIPPED", comment="审批单已驳回", handled_at=now)
        )
        db.execute(
            update(ApprovalInstance)
            .where(ApprovalInstance.id == instance.id, ApprovalInstance.status == "PENDING")
            .values(status="REJECTED", finished_at=now)
        )
        db.expire(instance)
        db.flush()
        return instance

    @staticmethod
    def cancel_pending_instance(db: Session, group_id: int, biz_type: str, biz_id: int, reason: str = "单据已撤销") -> None:
        bt = biz_type.strip().upper()
        instances = db.execute(
            select(ApprovalInstance).where(
                ApprovalInstance.group_id == group_id,
                ApprovalInstance.biz_type == bt,
                ApprovalInstance.biz_id == biz_id,
                ApprovalInstance.status == "PENDING",
            )
        ).scalars().all()
        now = _now_naive()
        for inst in instances:
            inst.status = "CANCELLED"
            inst.finished_at = now
            db.execute(
                update(ApprovalTask)
                .where(ApprovalTask.instance_id == inst.id, ApprovalTask.status == "PENDING")
                .values(status="SKIPPED", comment=reason[:512], handled_at=now)
            )
        db.flush()

    @staticmethod
    def notify_user(db: Session, group_id: int | None, user_id: int, title: str, content: str, category: str = "APPROVAL") -> None:
        db.add(
            Notification(
                group_id=group_id,
                user_id=user_id,
                category=category,
                title=title[:128],
                content=content,
            )
        )

    @staticmethod
    def pending_biz_for_user(db: Session, group_id: int, user_id: int) -> set[tuple[str, int]]:
        """Return set of (biz_type, biz_id) where user has a PENDING task on the current step."""
        rows = db.execute(
            select(ApprovalInstance, ApprovalTask)
            .join(ApprovalTask, ApprovalTask.instance_id == ApprovalInstance.id)
            .where(
                ApprovalInstance.group_id == group_id,
                ApprovalInstance.status == "PENDING",
                ApprovalTask.approver_id == user_id,
                ApprovalTask.status == "PENDING",
            )
        ).all()
        result: set[tuple[str, int]] = set()
        by_inst: dict[int, list[ApprovalTask]] = {}
        inst_map: dict[int, ApprovalInstance] = {}
        for inst, task in rows:
            by_inst.setdefault(inst.id, []).append(task)
            inst_map[inst.id] = inst
        for inst_id, tasks in by_inst.items():
            min_step = min(t.step_order for t in tasks)
            if any(t.step_order == min_step for t in tasks):
                inst = inst_map[inst_id]
                result.add((inst.biz_type, inst.biz_id))
        return result

    @staticmethod
    def get_task_context(db: Session, task_db_id: int, group_id: int) -> ApprovalInstance:
        task = db.get(ApprovalTask, task_db_id)
        if task is None:
            raise AppError(404, 40401, "审批待办任务不存在")
        inst = db.get(ApprovalInstance, task.instance_id)
        if inst is None or inst.group_id != group_id:
            raise AppError(404, 40401, "审批实例不存在或不属于当前课题组")
        return inst

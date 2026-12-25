from __future__ import annotations

import json
from datetime import datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.core.redis_client import get_redis_store
from app.core.security import hash_password, validate_password_strength
from app.models.core import (
    LeaveRequest,
    StudentProfile,
    SysAuditLog,
    SysGroup,
    SysGroupMember,
    SysLicense,
    SysRole,
    SysUser,
)
from app.services.approval_service import ApprovalService
from app.utils.time_util import to_naive_utc

_ROLE_CODES = ("PI", "GROUP_ADMIN", "MEMBER", "FINANCE_ADMIN")


def _get_max_groups_limit(db: Session) -> int | None:
    lic = db.execute(select(SysLicense).order_by(SysLicense.id.desc())).scalars().first()
    return int(lic.max_groups) if lic and lic.max_groups else None


def _get_max_users_limit(db: Session) -> int | None:
    lic = db.execute(select(SysLicense).order_by(SysLicense.id.desc())).scalars().first()
    return int(lic.max_users) if lic and lic.max_users else None


def _assert_group_quota(db: Session) -> None:
    limit = _get_max_groups_limit(db)
    if limit is not None:
        cnt = int(db.execute(select(func.count(SysGroup.id)).where(SysGroup.status == 1)).scalar_one() or 0)
        if cnt >= limit:
            raise AppError(400, 40001, f"课题组数量已达 License 授权上限（maxGroups={limit}），无法继续建组")


def _assert_user_quota(db: Session) -> None:
    limit = _get_max_users_limit(db)
    if limit is not None:
        cnt = int(db.execute(select(func.count(SysUser.id)).where(SysUser.is_super_admin == 0, SysUser.status == 1)).scalar_one() or 0)
        if cnt >= limit:
            raise AppError(400, 40001, f"用户数已达 License 授权上限（maxUsers={limit}），无法新增用户")


def _write_audit(db: Session, group_id: int | None, operator_id: int, action: str, resource_type: str, resource_id: str, detail: dict[str, Any]) -> None:
    db.add(
        SysAuditLog(
            group_id=group_id,
            operator_id=operator_id,
            action=action,
            resource_type=resource_type,
            resource_id=str(resource_id)[:64],
            detail=json.dumps(detail, ensure_ascii=False),
        )
    )


class AdminBootstrapService:
    """Super-admin instance-level tenant/user provisioning (does NOT access group business data)."""

    @staticmethod
    def list_groups(db: Session) -> list[dict[str, Any]]:
        groups = db.execute(select(SysGroup).order_by(SysGroup.id.asc())).scalars().all()
        if not groups:
            return []
        group_ids = [g.id for g in groups]
        count_rows = db.execute(
            select(SysGroupMember.group_id, func.count(SysGroupMember.id))
            .where(SysGroupMember.group_id.in_(group_ids), SysGroupMember.status == 1)
            .group_by(SysGroupMember.group_id)
        ).all()
        count_map = {int(gid): int(cnt or 0) for gid, cnt in count_rows}

        pi_ids = [g.pi_user_id for g in groups if g.pi_user_id is not None]
        pi_map: dict[int, SysUser] = {}
        if pi_ids:
            pi_users = db.execute(select(SysUser).where(SysUser.id.in_(pi_ids))).scalars().all()
            pi_map = {u.id: u for u in pi_users}

        result = []
        for g in groups:
            pi_user = pi_map.get(g.pi_user_id) if g.pi_user_id else None
            result.append(
                {
                    "id": g.id,
                    "groupCode": g.group_code,
                    "name": g.name,
                    "department": g.department,
                    "piUserId": g.pi_user_id,
                    "piRealName": pi_user.real_name if pi_user else None,
                    "piUsername": pi_user.username if pi_user else None,
                    "status": g.status,
                    "memberCount": count_map.get(g.id, 0),
                    "createdAt": g.created_at.isoformat() if g.created_at else None,
                }
            )
        return result

    @staticmethod
    def create_group(
        db: Session,
        group_code: str,
        name: str,
        department: str | None,
        pi_user_id: int | None,
        pi_username: str | None,
        pi_real_name: str | None,
        pi_password: str | None,
        operator_id: int,
    ) -> dict[str, Any]:
        code = (group_code or "").strip()
        gname = (name or "").strip()
        if not code or len(code) > 32 or not all(ch.isalnum() or ch in "-_" for ch in code):
            raise AppError(400, 40001, "课题组编号须为 1~32 位字母/数字/短横线/下划线")
        if not gname:
            raise AppError(400, 40001, "课题组名称不能为空")
        if db.execute(select(SysGroup.id).where(SysGroup.group_code == code)).first() is not None:
            raise AppError(409, 40901, f"课题组编号 {code} 已存在")

        _assert_group_quota(db)

        pi_user: SysUser | None = None
        if pi_user_id is not None:
            pi_user = db.get(SysUser, pi_user_id)
            if pi_user is None or pi_user.status != 1:
                raise AppError(400, 40001, "指定的 PI 用户不存在或已停用")
        elif pi_username and pi_username.strip():
            uname = pi_username.strip()
            existing = db.execute(select(SysUser).where(SysUser.username == uname)).scalar_one_or_none()
            if existing is not None:
                if existing.status != 1:
                    raise AppError(400, 40001, "指定用户名对应的账号已被停用")
                pi_user = existing
            else:
                if not pi_real_name or not pi_password:
                    raise AppError(400, 40001, "新建 PI 用户必须提供 piRealName 和 piPassword")
                validate_password_strength(pi_password, username=uname)
                _assert_user_quota(db)
                pi_user = SysUser(
                    username=uname,
                    password_hash=hash_password(pi_password),
                    real_name=pi_real_name.strip(),
                    is_super_admin=0,
                    status=1,
                    token_version=1,
                )
                db.add(pi_user)
                db.flush()
        else:
            raise AppError(400, 40001, "必须指定 piUserId 或 piUsername 以绑定课题组导师")

        if pi_user.is_super_admin == 1:
            raise AppError(403, 40301, "安全隔离策略：禁止将系统超级管理员任命为课题组导师（PI）")

        role_pi = db.execute(select(SysRole).where(SysRole.role_code == "PI")).scalar_one_or_none()
        if role_pi is None:
            raise AppError(500, 50001, "系统角色未初始化，请先运行 seed")

        grp = SysGroup(
            group_code=code,
            name=gname,
            department=department.strip() if department else None,
            pi_user_id=pi_user.id,
            status=1,
        )
        db.add(grp)
        db.flush()
        db.add(SysGroupMember(group_id=grp.id, user_id=pi_user.id, role_id=role_pi.id, status=1))

        _write_audit(
            db, grp.id, operator_id, "ADMIN_CREATE_GROUP", "SYS_GROUP", str(grp.id),
            {"groupCode": code, "piUserId": pi_user.id},
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, "课题组或 PI 成员关系创建冲突")
        db.refresh(grp)
        return {
            "id": grp.id,
            "groupId": grp.id,
            "groupCode": grp.group_code,
            "name": grp.name,
            "piUserId": pi_user.id,
            "piUsername": pi_user.username,
        }

    @staticmethod
    def list_users(db: Session) -> list[dict[str, Any]]:
        users = db.execute(select(SysUser).order_by(SysUser.id.asc())).scalars().all()
        if not users:
            return []
        user_ids = [u.id for u in users]
        mem_rows = db.execute(
            select(SysGroupMember, SysGroup.name, SysRole.role_code)
            .join(SysGroup, SysGroup.id == SysGroupMember.group_id)
            .join(SysRole, SysRole.id == SysGroupMember.role_id)
            .where(SysGroupMember.user_id.in_(user_ids), SysGroupMember.status == 1)
        ).all()
        mem_map: dict[int, list[dict[str, Any]]] = {}
        for m, gn, rc in mem_rows:
            mem_map.setdefault(m.user_id, []).append({"groupId": m.group_id, "groupName": gn, "roleCode": rc})

        result = []
        for u in users:
            result.append(
                {
                    "id": u.id,
                    "username": u.username,
                    "realName": u.real_name,
                    "email": u.email,
                    "phone": u.phone,
                    "isSuperAdmin": bool(u.is_super_admin),
                    "status": u.status,
                    "groups": mem_map.get(u.id, []),
                }
            )
        return result

    @staticmethod
    def create_user(
        db: Session,
        username: str,
        password: str,
        real_name: str,
        email: str | None,
        phone: str | None,
        operator_id: int,
    ) -> dict[str, Any]:
        uname = (username or "").strip()
        rname = (real_name or "").strip()
        if not uname or len(uname) > 64 or len(rname) > 64 or not rname:
            raise AppError(400, 40001, "用户名或姓名不合法")
        validate_password_strength(password, username=uname)
        if db.execute(select(SysUser.id).where(SysUser.username == uname)).first() is not None:
            raise AppError(409, 40901, f"用户名 {uname} 已存在")
        _assert_user_quota(db)

        user = SysUser(
            username=uname,
            password_hash=hash_password(password),
            real_name=rname,
            email=(email or "").strip() or None,
            phone=(phone or "").strip() or None,
            is_super_admin=0,
            status=1,
            token_version=1,
        )
        db.add(user)
        db.flush()
        _write_audit(db, None, operator_id, "ADMIN_CREATE_USER", "SYS_USER", str(user.id), {"username": uname})
        db.commit()
        return {"id": user.id, "userId": user.id, "username": user.username, "realName": user.real_name}

    @staticmethod
    def reset_user_password(db: Session, user_id: int, new_password: str, operator_id: int) -> dict[str, Any]:
        user = db.get(SysUser, user_id)
        if user is None:
            raise AppError(404, 40401, "目标用户不存在")
        validate_password_strength(new_password, username=user.username)
        user.password_hash = hash_password(new_password)
        user.token_version += 1
        _write_audit(db, None, operator_id, "ADMIN_RESET_PASSWORD", "SYS_USER", str(user.id), {"username": user.username})

        # Also log audit & notify each active group's PI(s) so group owners are alerted to superadmin resets
        active_group_ids = db.execute(
            select(SysGroupMember.group_id).where(
                SysGroupMember.user_id == user.id,
                SysGroupMember.status == 1,
            )
        ).scalars().all()
        for gid in set(active_group_ids):
            _write_audit(
                db,
                gid,
                operator_id,
                "ADMIN_RESET_PASSWORD",
                "SYS_USER",
                str(user.id),
                {"username": user.username, "realName": user.real_name},
            )
            pi_ids = db.execute(
                select(SysGroupMember.user_id)
                .join(SysRole, SysRole.id == SysGroupMember.role_id)
                .where(
                    SysGroupMember.group_id == gid,
                    SysGroupMember.status == 1,
                    SysRole.role_code == "PI",
                )
            ).scalars().all()
            for pi_uid in set(pi_ids):
                ApprovalService.notify_user(
                    db,
                    gid,
                    pi_uid,
                    "安全提醒：系统管理员重置了课题组成员密码",
                    f"超级管理员已重置成员 {user.real_name}（{user.username}）的登录密码并强制下线旧会话，如非本人申请请及时核查。",
                    category="SECURITY",
                )

        db.commit()
        get_redis_store().set_token_version(user.id, user.token_version)
        return {"userId": user.id, "tokenVersion": user.token_version}

    @staticmethod
    def set_group_status(db: Session, group_id: int, status: int, operator_id: int) -> dict[str, Any]:
        grp = db.get(SysGroup, group_id)
        if grp is None:
            raise AppError(404, 40401, "课题组不存在")
        if status not in (0, 1):
            raise AppError(400, 40001, "状态仅支持 1（启用）或 0（停用）")
        if status == 1 and grp.status != 1:
            _assert_group_quota(db)
        grp.status = status
        _write_audit(db, group_id, operator_id, "ADMIN_SET_GROUP_STATUS", "SYS_GROUP", str(group_id), {"status": status})
        db.commit()
        return {"groupId": group_id, "status": status}


class GroupMemberService:
    @staticmethod
    def _upsert_profile(db: Session, group_id: int, user_id: int, student_no: str | None, grade: str | None, topic: str | None) -> None:
        if not any([student_no, grade, topic]):
            return
        sp = db.execute(
            select(StudentProfile).where(StudentProfile.group_id == group_id, StudentProfile.user_id == user_id)
        ).scalar_one_or_none()
        if sp is None:
            sp = StudentProfile(group_id=group_id, user_id=user_id)
            db.add(sp)
        if student_no:
            sp.student_no = student_no.strip()[:64]
        if grade:
            sp.grade = grade.strip()[:32]
        if topic:
            sp.research_topic = topic.strip()[:255]

    @staticmethod
    def add_member(
        db: Session,
        group_id: int,
        actor_role: str,
        actor_id: int,
        user_id: int | None,
        username: str | None,
        password: str | None,
        real_name: str | None,
        role_code: str,
        student_no: str | None = None,
        grade: str | None = None,
        research_topic: str | None = None,
        redis_store: Any = None,
    ) -> dict[str, Any]:
        rcode = (role_code or "MEMBER").strip().upper()
        if rcode not in _ROLE_CODES:
            raise AppError(400, 40001, f"组内角色仅支持 {', '.join(_ROLE_CODES)}")
        if actor_role == "GROUP_ADMIN" and rcode == "PI":
            raise AppError(403, 40301, "权限不足：课题组管理员无权任命导师（PI）角色，请由 PI 操作")

        role = db.execute(select(SysRole).where(SysRole.role_code == rcode)).scalar_one_or_none()
        if role is None:
            raise AppError(400, 40001, "角色定义不存在")

        if user_id is not None:
            raise AppError(400, 40001, "安全隔离策略：禁止仅凭 userId 盲拉用户入组，请提供精确的 username 与 realName")

        user: SysUser | None = None
        if username and username.strip():
            uname = username.strip()
            existing = db.execute(select(SysUser).where(SysUser.username == uname)).scalar_one_or_none()
            if existing is not None:
                if existing.is_super_admin == 1:
                    raise AppError(403, 40301, "安全隔离策略：禁止将系统超级管理员加入课题组")
                if existing.status != 1:
                    raise AppError(400, 40001, "该用户名对应的账号已停用")
                if not real_name or real_name.strip() != existing.real_name:
                    raise AppError(400, 40001, "添加已有账号入组时必须同时核验姓名 realName，且与系统登记姓名一致")
                user = existing
            else:
                if not password or not real_name or not real_name.strip():
                    raise AppError(400, 40001, "新用户入组必须提供初始密码 password 和姓名 realName")
                validate_password_strength(password, username=uname)
                _assert_user_quota(db)
                user = SysUser(
                    username=uname,
                    password_hash=hash_password(password),
                    real_name=real_name.strip(),
                    is_super_admin=0,
                    status=1,
                    token_version=1,
                )
                db.add(user)
                db.flush()
        else:
            raise AppError(400, 40001, "请提供 username 与 realName")

        if user.is_super_admin == 1:
            raise AppError(403, 40301, "安全隔离策略：禁止将系统超级管理员加入课题组")

        membership = db.execute(
            select(SysGroupMember).where(SysGroupMember.group_id == group_id, SysGroupMember.user_id == user.id)
        ).scalar_one_or_none()
        if membership is not None and membership.status == 1:
            raise AppError(409, 40901, f"用户 {user.username} 已是本课题组在组成员，如需调整角色请使用角色调整接口")

        if membership is None:
            membership = SysGroupMember(group_id=group_id, user_id=user.id, role_id=role.id, status=1)
            db.add(membership)
        else:
            membership.status = 1
            membership.role_id = role.id
            membership.left_at = None

        GroupMemberService._upsert_profile(db, group_id, user.id, student_no, grade, research_topic)
        _write_audit(
            db, group_id, actor_id, "MEMBER_ADD", "SYS_GROUP_MEMBER", str(user.id),
            {"username": user.username, "roleCode": rcode},
        )
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            raise AppError(409, 40901, "成员关系并发写入冲突，请刷新重试")
        return {
            "userId": user.id,
            "username": user.username,
            "realName": user.real_name,
            "roleCode": rcode,
            "status": "ACTIVE",
        }

    @staticmethod
    def change_member_role(
        db: Session,
        group_id: int,
        member_user_id: int,
        new_role_code: str,
        actor_id: int,
        redis_store: Any = None,
    ) -> dict[str, Any]:
        rcode = (new_role_code or "").strip().upper()
        if rcode not in _ROLE_CODES:
            raise AppError(400, 40001, f"角色仅支持 {', '.join(_ROLE_CODES)}")
        role = db.execute(select(SysRole).where(SysRole.role_code == rcode)).scalar_one_or_none()
        membership = db.execute(
            select(SysGroupMember).where(
                SysGroupMember.group_id == group_id,
                SysGroupMember.user_id == member_user_id,
                SysGroupMember.status == 1,
            )
        ).scalar_one_or_none()
        if membership is None:
            raise AppError(404, 40401, "该成员不在本课题组活跃名单中")

        old_role = db.get(SysRole, membership.role_id)
        if old_role and old_role.role_code == "PI" and rcode != "PI":
            pi_cnt = int(
                db.execute(
                    select(func.count(SysGroupMember.id)).where(
                        SysGroupMember.group_id == group_id,
                        SysGroupMember.status == 1,
                        SysGroupMember.role_id == old_role.id,
                    )
                ).scalar_one()
                or 0
            )
            if pi_cnt <= 1:
                raise AppError(409, 40901, "不能降级课题组最后一位在组导师（PI）")

        membership.role_id = role.id
        user = db.get(SysUser, member_user_id)
        if user is not None:
            user.token_version += 1
        _write_audit(
            db, group_id, actor_id, "MEMBER_ROLE_CHANGE", "SYS_GROUP_MEMBER", str(member_user_id),
            {"oldRole": old_role.role_code if old_role else None, "newRole": rcode},
        )
        db.commit()
        if user is not None:
            rs = redis_store or get_redis_store()
            rs.set_token_version(user.id, user.token_version)
        return {"userId": member_user_id, "roleCode": rcode}


class LeaveService:
    @staticmethod
    def create_leave(
        db: Session,
        group_id: int,
        applicant_id: int,
        leave_type: str,
        start_time: datetime,
        end_time: datetime,
        reason: str,
    ) -> dict[str, Any]:
        lt = (leave_type or "PERSONAL").strip().upper()
        if lt not in ("PERSONAL", "SICK", "BUSINESS"):
            raise AppError(400, 40001, "请假类型仅支持 PERSONAL / SICK / BUSINESS")
        st = to_naive_utc(start_time)
        et = to_naive_utc(end_time)
        if et <= st:
            raise AppError(400, 40001, "请假结束时间必须晚于开始时间")
        if not (reason or "").strip():
            raise AppError(400, 40001, "请假事由不能为空")

        leave = LeaveRequest(
            group_id=group_id,
            applicant_id=applicant_id,
            leave_type=lt,
            start_time=st,
            end_time=et,
            reason=reason.strip()[:512],
            status="PENDING",
        )
        db.add(leave)
        db.flush()
        try:
            ApprovalService.ensure_instance(db, group_id, "LEAVE", leave.id, applicant_id)
        except AppError:
            pass
        _write_audit(db, group_id, applicant_id, "LEAVE_APPLY", "LEAVE_REQUEST", str(leave.id), {"leaveType": lt})
        db.commit()
        db.refresh(leave)
        return LeaveService._serialize(db, leave)

    @staticmethod
    def _serialize(db: Session, lv: LeaveRequest, applicant_name: str | None = None) -> dict[str, Any]:
        from app.utils.time_util import iso_utc

        if applicant_name is None:
            applicant = db.get(SysUser, lv.applicant_id)
            applicant_name = applicant.real_name if applicant else ""
        return {
            "id": lv.id,
            "applicantId": lv.applicant_id,
            "applicantName": applicant_name,
            "leaveType": lv.leave_type,
            "startTime": iso_utc(lv.start_time),
            "endTime": iso_utc(lv.end_time),
            "reason": lv.reason,
            "status": lv.status,
            "createdAt": lv.created_at.isoformat() if lv.created_at else None,
        }

    @staticmethod
    def list_leaves(db: Session, group_id: int, user_id: int | None = None) -> list[dict[str, Any]]:
        stmt = select(LeaveRequest).where(LeaveRequest.group_id == group_id)
        if user_id is not None:
            stmt = stmt.where(LeaveRequest.applicant_id == user_id)
        rows = db.execute(stmt.order_by(LeaveRequest.id.desc()).limit(200)).scalars().all()
        if not rows:
            return []
        applicant_ids = list({r.applicant_id for r in rows})
        users = db.execute(select(SysUser).where(SysUser.id.in_(applicant_ids))).scalars().all()
        name_map = {u.id: u.real_name for u in users}
        return [LeaveService._serialize(db, r, applicant_name=name_map.get(r.applicant_id, "")) for r in rows]

    @staticmethod
    def review_leave(db: Session, group_id: int, leave_id: int, reviewer_id: int, approve: bool, reason: str = "") -> dict[str, Any]:
        lv = db.execute(
            select(LeaveRequest).where(LeaveRequest.id == leave_id, LeaveRequest.group_id == group_id)
        ).scalar_one_or_none()
        if lv is None:
            raise AppError(404, 40401, "请假单不存在或不属于当前课题组")
        if lv.status != "PENDING":
            raise AppError(409, 40901, f"请假单状态为 {lv.status}，不可重复处理")
        if lv.applicant_id == reviewer_id:
            raise AppError(403, 40301, "严禁自审：请假申请人不可审批本人请假单")

        if approve:
            instance, is_final = ApprovalService.approve_step(
                db, group_id, "LEAVE", lv.id, lv.applicant_id, reviewer_id, comment=reason or "同意请假"
            )
            if not is_final:
                db.commit()
                db.refresh(lv)
                return LeaveService._serialize(db, lv)
            target = "APPROVED"
        else:
            ApprovalService.reject_instance(db, group_id, "LEAVE", lv.id, lv.applicant_id, reviewer_id, reason=reason or "请假驳回")
            target = "REJECTED"

        claim = db.execute(
            update(LeaveRequest)
            .where(LeaveRequest.id == lv.id, LeaveRequest.group_id == group_id, LeaveRequest.status == "PENDING")
            .values(status=target)
        )
        if claim.rowcount != 1:
            db.rollback()
            raise AppError(409, 40901, "请假单已被其他审批人处理")
        _write_audit(db, group_id, reviewer_id, f"LEAVE_{target}", "LEAVE_REQUEST", str(lv.id), {"reason": reason})
        ApprovalService.notify_user(db, group_id, lv.applicant_id, "请假审批结果", f"您的请假申请已被{'批准' if approve else '驳回'}。")
        db.commit()
        db.expire(lv)
        db.refresh(lv)
        return LeaveService._serialize(db, lv)

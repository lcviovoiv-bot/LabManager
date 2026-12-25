"""Database seed CLI for idempotent first-boot initialization (replaces MySQL initdb.d mount)."""
from __future__ import annotations

from sqlalchemy import text
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.database import get_session_factory
from app.core.security import hash_password
from app.models.core import SysGroup, SysRole, SysUser

_PERMISSIONS = [
    (1, "dashboard:view", "查看工作台", "M1"),
    (2, "member:manage", "成员管理与离组清退", "M3"),
    (3, "leave:apply", "发起请假", "M3"),
    (4, "leave:approve", "审批请假", "M3"),
    (5, "project:manage", "课题立项与归档", "M4"),
    (6, "progress:submit", "提交进展报告", "M4"),
    (7, "budget:manage", "经费建档与预算配置", "M5"),
    (8, "reimbursement:apply", "发起报销", "M5"),
    (9, "reimbursement:approve", "审批报销与红字冲正", "M5"),
    (10, "purchase:apply", "发起采购", "M6"),
    (11, "purchase:approve", "分级审批采购", "M6"),
    (12, "instrument:manage", "仪器档案管理", "M7"),
    (13, "reservation:apply", "仪器预约与签到", "M7"),
    (14, "material:manage", "物料与批次台账管理", "M8"),
    (15, "stock:claim", "耗材领用", "M8"),
    (16, "achievement:manage", "成果审核与导出", "M9"),
    (17, "audit:group_view", "查看本组审计日志", "M12"),
]

# Aligned with docs/LabManager-开发文档-V2.0.md §5.2 AND the role guards enforced on API routes:
# - GROUP_ADMIN has 9 (reimbursement:approve) & 11 (purchase:approve) because approval routes allow GROUP_ADMIN (受严禁自审约束)
# - FINANCE_ADMIN has 9 & 11 (approval) and 7 (budget:manage), NOT 17 (audit:group_view belongs to PI per doc §5.2)
_ROLE_PERMISSIONS = {
    1: list(range(1, 18)),  # PI: all group permissions
    2: [1, 2, 3, 4, 5, 6, 8, 9, 10, 11, 12, 13, 14, 15, 16],  # GROUP_ADMIN
    3: [1, 3, 6, 8, 10, 13, 15],  # MEMBER
    4: [1, 7, 8, 9, 11],  # FINANCE_ADMIN
}

_ROLE_CODE_TO_ID = {1: "PI", 2: "GROUP_ADMIN", 3: "MEMBER", 4: "FINANCE_ADMIN"}


def sync_permissions_and_role_matrix(db: Session) -> None:
    """Idempotently sync sys_permission and align sys_role_permission with _ROLE_PERMISSIONS.

    Roles 1..4 must already exist (FK constraint on sys_role_permission.role_id).
    """
    existing_perms = {
        r[0] for r in db.execute(text("SELECT id FROM sys_permission")).fetchall()
    }
    for pid, pcode, pname, module in _PERMISSIONS:
        if pid not in existing_perms:
            db.execute(
                text(
                    "INSERT INTO sys_permission (id, perm_code, perm_name, module) "
                    "VALUES (:id, :code, :name, :module)"
                ),
                {"id": pid, "code": pcode, "name": pname, "module": module},
            )
        else:
            db.execute(
                text("UPDATE sys_permission SET perm_code = :code, perm_name = :name, module = :module WHERE id = :id"),
                {"id": pid, "code": pcode, "name": pname, "module": module},
            )

    expected_pairs = {(rid, pid) for rid, pids in _ROLE_PERMISSIONS.items() for pid in pids}
    managed_role_ids = set(_ROLE_PERMISSIONS.keys())
    rows = db.execute(text("SELECT role_id, permission_id FROM sys_role_permission")).fetchall()
    current_pairs = {(int(r[0]), int(r[1])) for r in rows}
    for rid, pid in current_pairs - expected_pairs:
        if rid in managed_role_ids:
            db.execute(
                text("DELETE FROM sys_role_permission WHERE role_id = :rid AND permission_id = :pid"),
                {"rid": rid, "pid": pid},
            )
    for rid, pid in expected_pairs - current_pairs:
        db.execute(
            text("INSERT INTO sys_role_permission (role_id, permission_id) VALUES (:rid, :pid)"),
            {"rid": rid, "pid": pid},
        )
    db.flush()


def seed_database(
    db: Session,
    superadmin_password: str | None = None,
    *,
    include_demo: bool | None = None,
) -> dict[str, bool]:
    settings = get_settings()
    if include_demo is None:
        include_demo = settings.APP_ENV != "production"

    roles = [
        (1, "PI", "导师（PI）", "课题组负责人，拥有本组最高业务与审批权限"),
        (2, "GROUP_ADMIN", "课题组管理员", "受导师委托代管部分审批与日常台账，受严禁自审约束"),
        (3, "MEMBER", "学生 / 成员", "提交进展、发起请假/采购/报销、预约仪器、领用耗材"),
        (4, "FINANCE_ADMIN", "财务管理员", "负责经费建档、预算调整、报销/大额采购审批与红字冲正"),
    ]
    for rid, code, name, desc in roles:
        if db.get(SysRole, rid) is None:
            db.add(SysRole(id=rid, role_code=code, role_name=name, description=desc))
    db.flush()

    # Idempotently seed sys_permission and deterministically align sys_role_permission
    sync_permissions_and_role_matrix(db)

    created_superadmin = False
    if db.query(SysUser).filter_by(username="superadmin").first() is None:
        pwd = superadmin_password or settings.INITIAL_SUPERADMIN_PASSWORD
        if not pwd or len(pwd) < 12 or len(pwd.encode("utf-8")) > 72:
            raise RuntimeError(
                "INITIAL_SUPERADMIN_PASSWORD (12~72 bytes) must be set to seed superadmin account (Fail-Fast)."
            )
        if not any(ch.isalpha() for ch in pwd) or not any(ch.isdigit() for ch in pwd) or "123456" in pwd or "password" in pwd.lower():
            raise RuntimeError(
                "INITIAL_SUPERADMIN_PASSWORD must contain letters and digits and avoid weak patterns (Fail-Fast)."
            )
        db.add(
            SysUser(
                username="superadmin",
                password_hash=hash_password(pwd),
                real_name="系统超级管理员",
                is_super_admin=1,
                status=1,
                token_version=1,
            )
        )
        created_superadmin = True

    created_demo = False
    if include_demo and db.query(SysGroup).filter_by(group_code="LAB-DEMO-01").first() is None:
        db.add(
            SysGroup(
                group_code="LAB-DEMO-01",
                name="智能材料与计算课题组（演示）",
                department="材料科学与工程学院",
                status=1,
            )
        )
        created_demo = True

    db.commit()
    return {"createdSuperadmin": created_superadmin, "createdDemoGroup": created_demo}


if __name__ == "__main__":
    _ = get_settings()
    session_factory = get_session_factory()
    with session_factory() as session:
        result = seed_database(session)
        session.execute(text("SELECT 1"))
    print(f"Seed data initialized successfully: {result}")

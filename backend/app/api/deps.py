from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

from fastapi import Depends, Header, Request
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AppError
from app.core.redis_client import RedisStore, get_redis_store
from app.core.seed import _ROLE_CODE_TO_ID, _ROLE_PERMISSIONS, _PERMISSIONS
from app.core.security import decode_token
from app.models.core import SysGroup, SysGroupMember, SysRole, SysUser
from app.services.license_service import LicenseService

_bearer_scheme = HTTPBearer(auto_error=False)
_license_service_singleton: LicenseService | None = None


def get_license_service(settings: Settings = Depends(get_settings)) -> LicenseService:
    global _license_service_singleton
    if _license_service_singleton is None or _license_service_singleton.settings is not settings:
        _license_service_singleton = LicenseService(settings)
    return _license_service_singleton


def reset_license_service() -> None:
    global _license_service_singleton
    _license_service_singleton = None


@dataclass
class AuthUser:
    user_id: int
    username: str
    real_name: str
    is_super_admin: bool
    token_version: int
    jti: str


@dataclass
class TenantContext:
    user: AuthUser
    group_id: int
    role_code: str


def get_current_user(
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    settings: Settings = Depends(get_settings),
    db: Session = Depends(get_db),
    redis_store: RedisStore = Depends(get_redis_store),
) -> AuthUser:
    if credentials is None or not credentials.credentials:
        raise AppError(401, 40101, "未提供有效的 Bearer Token")

    payload = decode_token(credentials.credentials, settings, expected_type="access")
    jti = str(payload.get("jti") or "")
    if redis_store.is_jti_revoked(jti):
        raise AppError(401, 40101, "登录凭证已注销，请重新登录")

    user_id = int(payload["uid"])
    token_tv = int(payload.get("tv", 1))

    cached_tv = redis_store.get_token_version(user_id)
    if cached_tv is not None and token_tv < cached_tv:
        raise AppError(401, 40101, "账号权限或状态已变更，会话已强制下线")

    user = db.get(SysUser, user_id)
    if user is None or user.status != 1:
        raise AppError(401, 40101, "账号不存在或已被停用")

    if token_tv < user.token_version:
        redis_store.set_token_version(user.id, user.token_version)
        raise AppError(401, 40101, "账号已在其他位置重置或离组，旧令牌已失效")

    return AuthUser(
        user_id=user.id,
        username=user.username,
        real_name=user.real_name,
        is_super_admin=bool(user.is_super_admin),
        token_version=user.token_version,
        jti=jti,
    )


def require_super_admin(user: AuthUser = Depends(get_current_user)) -> AuthUser:
    if not user.is_super_admin:
        raise AppError(403, 40301, "仅系统超级管理员可执行此操作")
    return user


def get_tenant_context(
    request: Request,
    x_group_id: str | None = Header(default=None, alias="X-Group-Id"),
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> TenantContext:
    if user.is_super_admin:
        raise AppError(403, 40301, "安全隔离策略：超级管理员禁止越权访问课题组内业务数据")

    if not x_group_id or not (x_group_id.isascii() and x_group_id.isdigit()):
        raise AppError(400, 40001, "缺少合法的课题组上下文请求头 X-Group-Id")
    group_id = int(x_group_id)

    path_group_id = request.path_params.get("group_id")
    if path_group_id is not None:
        path_gid_str = str(path_group_id)
        if not (path_gid_str.isascii() and path_gid_str.isdigit()):
            raise AppError(400, 40001, "非法的课题组路径参数 group_id")
        if int(path_gid_str) != group_id:
            raise AppError(403, 40301, "越权拦截：请求路径课题组与 X-Group-Id 上下文不一致")

    row = db.execute(
        select(SysGroupMember, SysRole, SysGroup)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .join(SysGroup, SysGroup.id == SysGroupMember.group_id)
        .where(
            SysGroupMember.group_id == group_id,
            SysGroupMember.user_id == user.user_id,
            SysGroupMember.status == 1,
        )
    ).first()

    if row is None:
        raise AppError(403, 40301, "越权拦截：您不属于该课题组或已离组")

    _membership, role, grp = row
    if grp.status != 1:
        raise AppError(403, 40301, "该课题组已停用，禁止访问")

    return TenantContext(user=user, group_id=group_id, role_code=role.role_code)


def require_roles(*allowed_roles: str) -> Callable[..., TenantContext]:
    allowed = set(allowed_roles)

    def _checker(ctx: TenantContext = Depends(get_tenant_context)) -> TenantContext:
        if ctx.role_code not in allowed:
            raise AppError(
                403,
                40301,
                f"权限不足：当前角色 {ctx.role_code} 无权执行此操作（需 {', '.join(sorted(allowed))}）",
            )
        return ctx

    return _checker


def require_permission(*perm_codes: str) -> Callable[..., TenantContext]:
    """Enforce sys_permission / sys_role_permission matrix for the caller's current group role.

    Combines with require_roles or works standalone: verifies at least one of `perm_codes` is granted to
    the caller's role in the database permission matrix. If `sys_permission` table is empty (unseeded DB),
    falls back to the canonical static matrix _ROLE_PERMISSIONS so bootstrapping is never deadlocked.
    """
    from sqlalchemy import text

    required_ids = set()
    for pc in perm_codes:
        for pid, pcode, _pn, _m in _PERMISSIONS:
            if pcode == pc:
                required_ids.add(pid)

    def _checker(
        ctx: TenantContext = Depends(get_tenant_context),
        db: Session = Depends(get_db),
    ) -> TenantContext:
        if not required_ids:
            raise AppError(500, 50001, f"未知权限标识配置: {perm_codes}")

        total_perms = int(db.execute(text("SELECT COUNT(*) FROM sys_permission")).scalar_one() or 0)
        if total_perms == 0:
            role_id = _ROLE_CODE_TO_ID.get(ctx.role_code)
            allowed_static = set(_ROLE_PERMISSIONS.get(role_id, [])) if role_id else set()
            if not (required_ids & allowed_static):
                raise AppError(403, 40301, f"权限不足：角色 {ctx.role_code} 缺少 {', '.join(perm_codes)} 权限")
            return ctx

        rows = db.execute(
            text(
                "SELECT p.perm_code FROM sys_role_permission rp "
                "JOIN sys_role r ON r.id = rp.role_id "
                "JOIN sys_permission p ON p.id = rp.permission_id "
                "WHERE r.role_code = :rcode"
            ),
            {"rcode": ctx.role_code},
        ).fetchall()
        granted_codes = {r[0] for r in rows}
        if not any(pc in granted_codes for pc in perm_codes):
            raise AppError(
                403,
                40301,
                f"权限矩阵拦截：角色 {ctx.role_code} 未授予 {', '.join(perm_codes)} 权限",
            )
        return ctx

    return _checker


# Module mapping for License `modules` scope enforcement on write requests (M1..M12 per doc §4)
_WRITE_MODULE_PREFIXES: list[tuple[str, str]] = [
    ("/api/v1/approvals/tasks", "M1"),
    ("/api/v1/approval-flows", "M1"),
    ("/api/v1/files", "M2"),
    ("/api/v1/groups", "M3"),
    ("/api/v1/leave-requests", "M3"),
    ("/api/v1/projects", "M4"),
    ("/api/v1/progress-reports", "M4"),
    ("/api/v1/project-handovers", "M4"),
    ("/api/v1/funds", "M5"),
    ("/api/v1/budget-items", "M5"),
    ("/api/v1/reimbursements", "M5"),
    ("/api/v1/purchases", "M6"),
    ("/api/v1/instruments", "M7"),
    ("/api/v1/reservations", "M7"),
    ("/api/v1/materials", "M8"),
    ("/api/v1/stock-batches", "M8"),
    ("/api/v1/stock-usages", "M8"),
    ("/api/v1/achievements", "M9"),
    ("/api/v1/notices", "M10"),
    ("/api/v1/notifications", "M10"),
]


def require_writable_license(
    request: Request,
    _user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    lic_service: LicenseService = Depends(get_license_service),
) -> None:
    """Enforce authentication BEFORE checking license state so unauthenticated writes never touch DB (P1-5)."""
    if request.method in ("GET", "HEAD", "OPTIONS"):
        return
    state = lic_service.evaluate(db)
    if state.read_only:
        raise AppError(
            423,
            42301,
            state.reason,
            data={"licenseStatus": state.status, "readOnly": True},
        )

    # Enforce License module scope when license explicitly restricts modules (["ALL"] or missing = all allowed)
    path = request.url.path or ""
    for prefix, module_code in _WRITE_MODULE_PREFIXES:
        if path.startswith(prefix):
            allowed_modules = lic_service.allowed_modules(db)
            if allowed_modules and "ALL" not in allowed_modules and "*" not in allowed_modules:
                if module_code not in allowed_modules:
                    raise AppError(
                        403,
                        40302,
                        f"当前离线 License 未授权模块 {module_code}（已授权模块：{', '.join(allowed_modules)}）",
                    )
            break

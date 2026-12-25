from __future__ import annotations

import ipaddress
import logging
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.deps import AuthUser, get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.core.redis_client import RedisStore, RedisUnavailableError, get_redis_store
from app.core.security import create_token, decode_token, hash_password, validate_password_strength, verify_password
from app.models.core import SysGroup, SysGroupMember, SysUser

logger = logging.getLogger("labmanager.auth")

router = APIRouter(prefix="/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refreshToken: str = Field(..., min_length=10)


class LogoutRequest(BaseModel):
    refreshToken: str | None = Field(default=None, max_length=2048)


class ChangePasswordRequest(BaseModel):
    oldPassword: str = Field(..., min_length=1, max_length=128)
    newPassword: str = Field(..., min_length=10, max_length=128)


def _is_trusted_proxy(peer_host: str, settings: Settings) -> bool:
    if not peer_host:
        return False
    entries = [e.strip() for e in (settings.TRUSTED_PROXY_IPS or "").split(",") if e.strip()]
    if peer_host in entries:
        return True
    try:
        peer_ip = ipaddress.ip_address(peer_host)
    except ValueError:
        return False
    for entry in entries:
        try:
            if "/" in entry:
                if peer_ip in ipaddress.ip_network(entry, strict=False):
                    return True
            elif peer_ip == ipaddress.ip_address(entry):
                return True
        except ValueError:
            continue
    return False


def _extract_client_ip(request: Request, settings: Settings) -> str:
    peer_host = request.client.host if request.client and request.client.host else ""
    if _is_trusted_proxy(peer_host, settings):
        forwarded = (
            request.headers.get("X-Real-IP", "").strip()
            or request.headers.get("X-Forwarded-For", "").split(",")[0].strip()
        )
        if forwarded:
            return forwarded
    return peer_host or "unknown"


def _decode_refresh_allow_expired(token: str, settings: Settings) -> dict | None:
    """Verify HS256 signature and token type even when expired; never disable signature verification."""
    import jwt as pyjwt

    try:
        payload = pyjwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=["HS256"],
            options={"verify_exp": False},
        )
    except Exception:
        return None
    if payload.get("type") != "refresh":
        return None
    return payload


@router.post("/login")
def login(
    body: LoginRequest,
    request: Request,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    client_ip = _extract_client_ip(request, settings)
    username_norm = body.username.strip().lower()
    rl_key = f"{username_norm}:{client_ip}"
    if not redis_store.check_login_rate_limit(
        rl_key, settings.LOGIN_RATE_LIMIT_ATTEMPTS, settings.LOGIN_RATE_LIMIT_WINDOW_SECONDS
    ):
        raise AppError(429, 42901, "登录失败次数过多，请 5 分钟后再试")

    user = db.execute(select(SysUser).where(func.lower(SysUser.username) == username_norm)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise AppError(401, 40101, "用户名或密码错误")
    if user.status != 1:
        raise AppError(403, 40301, "该账号已被停用，请联系管理员")

    redis_store.clear_login_rate_limit(rl_key)
    redis_store.set_token_version(user.id, user.token_version)

    access_token, _, access_ttl = create_token(
        user_id=user.id,
        username=user.username,
        is_super_admin=bool(user.is_super_admin),
        token_version=user.token_version,
        token_type="access",
        settings=settings,
    )
    refresh_token, ref_jti, refresh_ttl = create_token(
        user_id=user.id,
        username=user.username,
        is_super_admin=bool(user.is_super_admin),
        token_version=user.token_version,
        token_type="refresh",
        settings=settings,
    )
    try:
        redis_store.register_refresh_jti(ref_jti, user.id, refresh_ttl)
    except RedisUnavailableError as exc:
        raise AppError(503, 50301, "会话服务暂不可用，请稍后重试登录") from exc

    groups = _list_user_groups(db, user.id) if not user.is_super_admin else []
    return ok(
        {
            "accessToken": access_token,
            "refreshToken": refresh_token,
            "expiresIn": access_ttl,
            "user": {
                "id": user.id,
                "username": user.username,
                "realName": user.real_name,
                "isSuperAdmin": bool(user.is_super_admin),
            },
            "groups": groups,
        }
    )


@router.post("/refresh")
def refresh_token(
    body: RefreshRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    payload = decode_token(body.refreshToken, settings, expected_type="refresh")
    jti = str(payload.get("jti") or "")
    user_id = int(payload["uid"])
    token_tv = int(payload.get("tv", 1))

    try:
        revoked = redis_store.is_jti_revoked(jti)
    except Exception:
        revoked = False
    if revoked:
        raise AppError(401, 40101, "刷新令牌已失效，请重新登录")

    user = db.get(SysUser, user_id)
    if user is None or user.status != 1 or token_tv < user.token_version:
        raise AppError(401, 40101, "账号状态已变更，请重新登录")

    # Atomic single-use consumption against whitelist (prevents concurrent replay & Redis restart resurrection)
    exp_ts = int(payload.get("exp", 0))
    remaining = max(1, exp_ts - int(datetime.now(timezone.utc).timestamp()))
    try:
        consumed = redis_store.consume_refresh_jti(jti, user.id, remaining)
    except RedisUnavailableError as exc:
        raise AppError(503, 50301, "会话服务暂不可用，请稍后重试刷新令牌") from exc
    if not consumed:
        raise AppError(401, 40101, "刷新令牌已失效或已被使用，请重新登录")

    new_access, _, access_ttl = create_token(
        user_id=user.id,
        username=user.username,
        is_super_admin=bool(user.is_super_admin),
        token_version=user.token_version,
        token_type="access",
        settings=settings,
    )
    new_refresh, new_ref_jti, refresh_ttl = create_token(
        user_id=user.id,
        username=user.username,
        is_super_admin=bool(user.is_super_admin),
        token_version=user.token_version,
        token_type="refresh",
        settings=settings,
    )
    try:
        redis_store.register_refresh_jti(new_ref_jti, user.id, refresh_ttl)
    except RedisUnavailableError as exc:
        raise AppError(503, 50301, "会话服务暂不可用，请重新登录") from exc

    return ok(
        {
            "accessToken": new_access,
            "refreshToken": new_refresh,
            "expiresIn": access_ttl,
        }
    )


@router.post("/logout")
def logout(
    body: LogoutRequest | None = None,
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    # Always revoke current access token; verify refresh token signature (allowing expired) before revoking its JTI
    if body and body.refreshToken:
        try:
            ref_payload = decode_token(body.refreshToken, settings, expected_type="refresh")
        except AppError:
            ref_payload = _decode_refresh_allow_expired(body.refreshToken, settings)
        if ref_payload is not None:
            if int(ref_payload.get("uid", -1)) != user.user_id:
                raise AppError(403, 40301, "越权拦截：禁止注销他人的刷新令牌")
            ref_jti = str(ref_payload.get("jti") or "")
            if ref_jti:
                try:
                    redis_store.revoke_refresh_jti(ref_jti, settings.JWT_REFRESH_TTL_SECONDS)
                except RedisUnavailableError:
                    logger.warning("Redis unavailable during refresh revocation on logout")

    # Bump DB token_version so access token is invalidated even when Redis blacklist write fails
    db_user = db.get(SysUser, user.user_id)
    if db_user is not None:
        db_user.token_version += 1
        db.commit()
        redis_store.set_token_version(db_user.id, db_user.token_version)
    try:
        redis_store.revoke_jti(user.jti, settings.JWT_ACCESS_TTL_SECONDS)
    except RedisUnavailableError:
        logger.warning("Redis unavailable during access jti revocation; DB token_version already bumped")

    return ok({"loggedOut": True})


@router.post("/change-password")
def change_password(
    body: ChangePasswordRequest,
    user: AuthUser = Depends(get_current_user),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    validate_password_strength(body.newPassword, username=user.username)
    db_user = db.get(SysUser, user.user_id)
    if db_user is None or not verify_password(body.oldPassword, db_user.password_hash):
        raise AppError(400, 40001, "原密码不正确")
    db_user.password_hash = hash_password(body.newPassword)
    db_user.token_version += 1
    db.commit()

    redis_store.set_token_version(db_user.id, db_user.token_version)
    try:
        redis_store.revoke_jti(user.jti, settings.JWT_ACCESS_TTL_SECONDS)
    except RedisUnavailableError:
        pass

    # Issue a fresh token pair bound to the new token_version so current session continues seamlessly
    new_access, _, access_ttl = create_token(
        user_id=db_user.id,
        username=db_user.username,
        is_super_admin=bool(db_user.is_super_admin),
        token_version=db_user.token_version,
        token_type="access",
        settings=settings,
    )
    new_refresh, new_ref_jti, refresh_ttl = create_token(
        user_id=db_user.id,
        username=db_user.username,
        is_super_admin=bool(db_user.is_super_admin),
        token_version=db_user.token_version,
        token_type="refresh",
        settings=settings,
    )
    try:
        redis_store.register_refresh_jti(new_ref_jti, db_user.id, refresh_ttl)
    except RedisUnavailableError:
        pass
    return ok({"accessToken": new_access, "refreshToken": new_refresh, "expiresIn": access_ttl}, message="密码已修改")


@router.get("/me")
def me(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    groups = _list_user_groups(db, user.user_id) if not user.is_super_admin else []
    return ok(
        {
            "id": user.user_id,
            "username": user.username,
            "realName": user.real_name,
            "isSuperAdmin": user.is_super_admin,
            "groups": groups,
        }
    )


@router.get("/groups")
def my_groups(user: AuthUser = Depends(get_current_user), db: Session = Depends(get_db)):
    if user.is_super_admin:
        return ok([])
    return ok(_list_user_groups(db, user.user_id))


def _list_user_groups(db: Session, user_id: int) -> list[dict]:
    from app.models.core import SysRole

    rows = db.execute(
        select(SysGroupMember, SysGroup, SysRole)
        .join(SysGroup, SysGroup.id == SysGroupMember.group_id)
        .join(SysRole, SysRole.id == SysGroupMember.role_id)
        .where(
            SysGroupMember.user_id == user_id,
            SysGroupMember.status == 1,
            SysGroup.status == 1,
        )
    ).all()
    return [
        {
            "groupId": grp.id,
            "groupCode": grp.group_code,
            "groupName": grp.name,
            "roleCode": role.role_code,
            "roleName": role.role_name,
        }
        for _mem, grp, role in rows
    ]

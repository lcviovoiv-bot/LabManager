from __future__ import annotations

from datetime import datetime, timezone

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import AuthUser, get_current_user
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.core.redis_client import RedisStore, get_redis_store
from app.core.security import create_token, decode_token, verify_password
from app.models.core import SysGroup, SysGroupMember, SysUser

router = APIRouter(prefix="/auth", tags=["Auth"])


class LoginRequest(BaseModel):
    username: str = Field(..., min_length=1, max_length=64)
    password: str = Field(..., min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refreshToken: str = Field(..., min_length=10)


class LogoutRequest(BaseModel):
    refreshToken: str | None = None


@router.post("/login")
def login(
    body: LoginRequest,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    user = db.execute(select(SysUser).where(SysUser.username == body.username)).scalar_one_or_none()
    if user is None or not verify_password(body.password, user.password_hash):
        raise AppError(401, 40101, "用户名或密码错误")
    if user.status != 1:
        raise AppError(403, 40301, "该账号已被停用，请联系管理员")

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
    redis_store.register_refresh_jti(ref_jti, user.id, refresh_ttl)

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

    if redis_store.is_jti_revoked(jti):
        raise AppError(401, 40101, "刷新令牌已失效，请重新登录")

    user = db.get(SysUser, user_id)
    if user is None or user.status != 1 or token_tv < user.token_version:
        raise AppError(401, 40101, "账号状态已变更，请重新登录")

    # Atomic single-use consumption against whitelist (prevents concurrent replay & Redis restart resurrection)
    exp_ts = int(payload.get("exp", 0))
    remaining = max(1, exp_ts - int(datetime.now(timezone.utc).timestamp()))
    if not redis_store.consume_refresh_jti(jti, user.id, remaining):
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
    redis_store.register_refresh_jti(new_ref_jti, user.id, refresh_ttl)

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
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    if body and body.refreshToken:
        ref_payload = decode_token(body.refreshToken, settings, expected_type="refresh")
        if int(ref_payload.get("uid", -1)) != user.user_id:
            raise AppError(403, 40301, "越权拦截：禁止注销他人的刷新令牌")
        ref_jti = str(ref_payload.get("jti") or "")
        if ref_jti:
            redis_store.revoke_refresh_jti(ref_jti, settings.JWT_REFRESH_TTL_SECONDS)

    redis_store.revoke_jti(user.jti, settings.JWT_ACCESS_TTL_SECONDS)
    return ok({"loggedOut": True})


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

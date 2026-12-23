from __future__ import annotations

from typing import Any

import redis


class RedisStore:
    """Thin wrapper over Redis for JWT revocation, single-use refresh whitelist & instant token-version invalidation."""

    def __init__(self, client: Any) -> None:
        self._client = client

    def revoke_jti(self, jti: str, ttl_seconds: int) -> None:
        if ttl_seconds > 0:
            self._client.setex(f"jwt:revoked:{jti}", ttl_seconds, "1")

    def is_jti_revoked(self, jti: str) -> bool:
        return bool(self._client.exists(f"jwt:revoked:{jti}"))

    def register_refresh_jti(self, jti: str, user_id: int, ttl_seconds: int) -> None:
        """Store active refresh JTI in whitelist so Redis restart invalidates old tokens (P1-7)."""
        if ttl_seconds > 0:
            self._client.setex(f"jwt:refresh:{jti}", ttl_seconds, str(user_id))

    def consume_refresh_jti(self, jti: str, expected_user_id: int, revoke_ttl_seconds: int) -> bool:
        """Atomically consume a single-use refresh JTI (prevents concurrent replay double-spend, P1-7)."""
        key = f"jwt:refresh:{jti}"
        # Atomic delete: only the first concurrent caller gets deleted == 1
        val = self._client.get(key)
        if val is None:
            return False
        if isinstance(val, bytes):
            val = val.decode("utf-8")
        if int(val) != expected_user_id:
            return False
        deleted = self._client.delete(key)
        if deleted != 1:
            return False
        if revoke_ttl_seconds > 0:
            self._client.setex(f"jwt:revoked:{jti}", revoke_ttl_seconds, "1")
        return True

    def revoke_refresh_jti(self, jti: str, ttl_seconds: int) -> None:
        self._client.delete(f"jwt:refresh:{jti}")
        self.revoke_jti(jti, ttl_seconds)

    def set_token_version(self, user_id: int, version: int) -> None:
        self._client.set(f"user:tv:{user_id}", str(version))

    def get_token_version(self, user_id: int) -> int | None:
        val = self._client.get(f"user:tv:{user_id}")
        if val is None:
            return None
        if isinstance(val, bytes):
            val = val.decode("utf-8")
        return int(val)


_redis_store: RedisStore | None = None


def init_redis(redis_url: str, custom_client: Any = None) -> RedisStore:
    global _redis_store
    if custom_client is not None:
        _redis_store = RedisStore(custom_client)
    else:
        client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2)
        _redis_store = RedisStore(client)
    return _redis_store


def get_redis_store() -> RedisStore:
    if _redis_store is None:
        from app.core.config import get_settings

        return init_redis(get_settings().REDIS_URL)
    return _redis_store

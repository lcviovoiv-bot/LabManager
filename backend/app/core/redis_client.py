from __future__ import annotations

import logging
from typing import Any

import redis

logger = logging.getLogger("labmanager.redis")


class RedisUnavailableError(Exception):
    """Raised when Redis is unreachable and the requested operation requires Redis consistency."""


class RedisStore:
    """Thin wrapper over Redis for JWT revocation, single-use refresh whitelist & instant token-version invalidation."""

    def __init__(self, client: Any) -> None:
        self._client = client

    @staticmethod
    def _wrap_redis_error(exc: Exception) -> RedisUnavailableError:
        return RedisUnavailableError(str(exc))

    def revoke_jti(self, jti: str, ttl_seconds: int) -> None:
        try:
            if ttl_seconds > 0 and jti:
                self._client.setex(f"jwt:revoked:{jti}", ttl_seconds, "1")
        except Exception as exc:
            raise self._wrap_redis_error(exc) from exc

    def is_jti_revoked(self, jti: str) -> bool:
        try:
            if not jti:
                return False
            return bool(self._client.exists(f"jwt:revoked:{jti}"))
        except Exception as exc:
            logger.warning("Redis unavailable during jti blacklist check, falling back to DB token_version: %s", exc)
            return False

    def register_refresh_jti(self, jti: str, user_id: int, ttl_seconds: int) -> None:
        """Store active refresh JTI in whitelist so Redis restart invalidates old tokens (P1-7)."""
        try:
            if ttl_seconds > 0:
                self._client.setex(f"jwt:refresh:{jti}", ttl_seconds, str(user_id))
        except Exception as exc:
            raise self._wrap_redis_error(exc) from exc

    def consume_refresh_jti(self, jti: str, expected_user_id: int, revoke_ttl_seconds: int) -> bool:
        """Atomically consume a single-use refresh JTI via GETDEL (prevents concurrent replay double-spend)."""
        key = f"jwt:refresh:{jti}"
        try:
            if hasattr(self._client, "getdel"):
                val = self._client.getdel(key)
                if val is None:
                    return False
                if isinstance(val, bytes):
                    val = val.decode("utf-8")
                if int(val) != expected_user_id:
                    # Restore if mismatched uid to avoid side effects
                    self._client.setex(key, max(1, revoke_ttl_seconds), val)
                    return False
                if revoke_ttl_seconds > 0:
                    self._client.setex(f"jwt:revoked:{jti}", revoke_ttl_seconds, "1")
                return True

            # Fallback for clients without GETDEL: Lua CAS via eval, else GET + conditional DELETE
            script = (
                "local v = redis.call('GET', KEYS[1]); "
                "if v and tonumber(v) == tonumber(ARGV[1]) then redis.call('DEL', KEYS[1]); return 1; else return 0; end"
            )
            deleted = self._client.eval(script, 1, key, str(expected_user_id))
            if int(deleted) != 1:
                return False
            if revoke_ttl_seconds > 0:
                self._client.setex(f"jwt:revoked:{jti}", revoke_ttl_seconds, "1")
            return True
        except Exception as exc:
            raise self._wrap_redis_error(exc) from exc

    def revoke_refresh_jti(self, jti: str, ttl_seconds: int) -> None:
        try:
            self._client.delete(f"jwt:refresh:{jti}")
            if ttl_seconds > 0 and jti:
                self._client.setex(f"jwt:revoked:{jti}", ttl_seconds, "1")
        except Exception as exc:
            raise self._wrap_redis_error(exc) from exc

    def set_token_version(self, user_id: int, version: int) -> None:
        try:
            self._client.set(f"user:tv:{user_id}", str(version))
        except Exception as exc:
            logger.warning("Redis unavailable during token_version cache update: %s", exc)

    def get_token_version(self, user_id: int) -> int | None:
        try:
            val = self._client.get(f"user:tv:{user_id}")
            if val is None:
                return None
            if isinstance(val, bytes):
                val = val.decode("utf-8")
            return int(val)
        except Exception as exc:
            logger.warning("Redis unavailable during token_version read: %s", exc)
            return None

    def check_login_rate_limit(self, key: str, limit: int, window_seconds: int) -> bool:
        """Return True if login attempt is allowed; increments failure counter with fixed-window TTL. Fail-open on Redis outage."""
        rkey = f"login:fail:{key}"
        script = (
            "local c = redis.call('INCR', KEYS[1]); "
            "if c == 1 then redis.call('EXPIRE', KEYS[1], tonumber(ARGV[1])); end; "
            "return c"
        )
        try:
            try:
                count = int(self._client.eval(script, 1, rkey, str(window_seconds)))
            except (AttributeError, NotImplementedError, redis.exceptions.ResponseError):
                count = int(self._client.incr(rkey))
                if count == 1:
                    self._client.expire(rkey, window_seconds)
            return count <= limit
        except Exception as exc:
            logger.warning("Redis unavailable during login rate limit check: %s", exc)
            return True

    def clear_login_rate_limit(self, key: str) -> None:
        try:
            self._client.delete(f"login:fail:{key}")
        except Exception:
            pass


_redis_store: RedisStore | None = None


def init_redis(redis_url: str, custom_client: Any = None) -> RedisStore:
    global _redis_store
    if custom_client is not None:
        _redis_store = RedisStore(custom_client)
    else:
        client = redis.Redis.from_url(redis_url, decode_responses=True, socket_connect_timeout=2, socket_timeout=3)
        _redis_store = RedisStore(client)
    return _redis_store


def get_redis_store() -> RedisStore:
    if _redis_store is None:
        from app.core.config import get_settings

        return init_redis(get_settings().REDIS_URL)
    return _redis_store

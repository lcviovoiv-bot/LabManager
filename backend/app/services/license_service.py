from __future__ import annotations

import base64
import hashlib
import json
import os
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.exceptions import AppError
from app.models.core import SysLicense

_UNKNOWN_SHA256 = hashlib.sha256(b"unknown").hexdigest()


@dataclass
class LicenseState:
    status: str  # ACTIVE | GRACE_PERIOD | READ_ONLY | UNLICENSED | CLOCK_ROLLBACK | INVALID
    read_only: bool
    reason: str
    license_id: str | None = None
    institution_name: str | None = None
    expire_at: str | None = None
    max_groups: int | None = None
    max_users: int | None = None
    days_remaining: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "status": self.status,
            "read_only": self.read_only,
            "readOnly": self.read_only,
            "reason": self.reason,
            "license_id": self.license_id,
            "licenseId": self.license_id,
            "institution_name": self.institution_name,
            "instanceName": self.institution_name,
            "expire_at": self.expire_at,
            "validUntil": self.expire_at[:10] if self.expire_at else None,
            "daysRemaining": self.days_remaining,
            "max_groups": self.max_groups,
            "maxGroups": self.max_groups,
            "max_users": self.max_users,
            "maxUsers": self.max_users,
        }


class LicenseService:
    """Offline RSA-2048 License verifier with 2-of-3 hardware fingerprint, 7-day drift/expiry grace period,
    anti-laundering clock-rollback guard, atomic heartbeat file writes, and 60s cache."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._cached_state: LicenseState | None = None
        self._cache_expires_at: float = 0.0

    def invalidate_cache(self) -> None:
        self._cached_state = None
        self._cache_expires_at = 0.0

    def read_host_fingerprint(self) -> dict[str, Any]:
        p = Path(self.settings.HOST_FINGERPRINT_PATH)
        if not p.exists():
            return {"dmiUuidHash": "", "nicMacHash": "", "diskUuidHash": ""}
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            if not isinstance(data, dict):
                raise ValueError("fingerprint root is not an object")
            return data
        except Exception:
            # Corrupted fingerprint file must never crash evaluation with HTTP 500; treat as 0-match drift
            return {"dmiUuidHash": "", "nicMacHash": "", "diskUuidHash": ""}

    def allowed_modules(self, db: Session) -> list[str]:
        lic = db.execute(select(SysLicense).order_by(SysLicense.id.desc())).scalars().first()
        if lic is None or not lic.modules:
            return ["ALL"]
        try:
            mods = json.loads(lic.modules)
            if isinstance(mods, list) and mods:
                return [str(m).strip().upper() for m in mods if str(m).strip()]
        except Exception:
            pass
        return ["ALL"]

    def _heartbeat_path(self) -> Path:
        return Path(self.settings.LICENSE_STORAGE_DIR) / "heartbeat.json"

    def _read_heartbeat_ts(self) -> datetime | None:
        p = self._heartbeat_path()
        if not p.exists():
            return None
        try:
            data = json.loads(p.read_text(encoding="utf-8"))
            ts = data.get("lastSeenUtc")
            if ts:
                dt = datetime.fromisoformat(ts.replace("Z", "+00:00"))
                return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        except Exception:
            return None
        return None

    def _write_heartbeat_ts(self, now_utc: datetime) -> None:
        p = self._heartbeat_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        # Unique temp file per write to prevent concurrent thread races (P1-5)
        fd, tmp_name = tempfile.mkstemp(dir=str(p.parent), prefix="hb-", suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                json.dump({"lastSeenUtc": now_utc.isoformat()}, fh, ensure_ascii=False)
            os.replace(tmp_name, p)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise

    def _get_high_water_mark(self, db: Session, existing_lic: SysLicense | None = None) -> datetime | None:
        candidates: list[datetime] = []
        lic = existing_lic or db.execute(select(SysLicense).order_by(SysLicense.id.desc())).scalars().first()
        if lic is not None and lic.last_run_time is not None:
            dt = lic.last_run_time
            candidates.append(dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc))
        file_ts = self._read_heartbeat_ts()
        if file_ts is not None:
            candidates.append(file_ts)
        return max(candidates) if candidates else None

    @staticmethod
    def canonical_payload_bytes(payload: dict[str, Any]) -> bytes:
        return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")

    def verify_rsa_signature(self, payload: dict[str, Any], signature_b64: str) -> bool:
        pem = self.settings.load_license_public_key_pem()
        if not pem:
            return False
        try:
            pub_key = serialization.load_pem_public_key(pem.encode("utf-8"))
            sig = base64.b64decode(signature_b64)
            pub_key.verify(
                sig,
                self.canonical_payload_bytes(payload),
                padding.PKCS1v15(),
                hashes.SHA256(),
            )
            return True
        except (InvalidSignature, ValueError, TypeError):
            return False

    @staticmethod
    def match_fingerprint(expected: dict[str, Any], actual: dict[str, Any]) -> bool:
        keys = ("dmiUuidHash", "nicMacHash", "diskUuidHash")
        matches = 0
        for k in keys:
            ev = (expected.get(k) or "").strip()
            av = (actual.get(k) or "").strip()
            if not ev or not av:
                continue
            if ev == _UNKNOWN_SHA256 or av == _UNKNOWN_SHA256:
                continue
            if ev == av:
                matches += 1
        return matches >= 2

    def upload_license(self, db: Session, license_doc: dict[str, Any], now_utc: datetime | None = None) -> LicenseState:
        payload = license_doc.get("payload")
        signature = license_doc.get("signature")
        if not isinstance(payload, dict) or not isinstance(signature, str):
            raise AppError(400, 40001, "License 格式无效：缺少 payload 或 signature")

        if not self.verify_rsa_signature(payload, signature):
            raise AppError(400, 40001, "License RSA 签名校验失败，拒绝导入")

        expected_fp = payload.get("hardwareFingerprint") or {}
        actual_fp = self.read_host_fingerprint()
        if not self.match_fingerprint(expected_fp, actual_fp):
            raise AppError(400, 40001, "宿主机硬件指纹不匹配（至少需命中 2/3 项有效特征）")

        expire_raw = payload.get("expireAt")
        if not expire_raw:
            raise AppError(400, 40001, "License 缺少 expireAt 字段")
        try:
            expire_dt = datetime.fromisoformat(str(expire_raw).replace("Z", "+00:00"))
        except (ValueError, TypeError) as exc:
            raise AppError(400, 40001, f"License expireAt 日期格式非法：{expire_raw}") from exc
        if expire_dt.tzinfo is None:
            expire_dt = expire_dt.replace(tzinfo=timezone.utc)

        now = now_utc or datetime.now(timezone.utc)

        # P0-2: Anti-clock-rollback laundering check BEFORE any DB/heartbeat mutation
        tolerance = timedelta(minutes=5)
        high_water = self._get_high_water_mark(db)
        if high_water is not None and now + tolerance < high_water:
            raise AppError(
                423,
                42301,
                "检测到系统时钟回拨，禁止通过重新导入 License 绕过防回拨只读保护",
                data={"licenseStatus": "CLOCK_ROLLBACK", "readOnly": True},
            )

        # P1-4: Reject already-expired licenses on upload
        if expire_dt < now:
            raise AppError(400, 40001, "该 License 已过有效期，拒绝导入")

        effective_last_run = max(now, high_water) if high_water is not None else now
        valid_from_raw = payload.get("validFrom")
        try:
            valid_from_date = (
                datetime.fromisoformat(str(valid_from_raw)[:10]).date()
                if valid_from_raw
                else now.date()
            )
        except (ValueError, TypeError) as exc:
            raise AppError(400, 40001, f"License validFrom 日期格式非法：{valid_from_raw}") from exc
        if valid_from_date > expire_dt.date():
            raise AppError(400, 40001, "License 生效日期 validFrom 不能晚于到期日期 expireAt")

        try:
            max_groups = int(payload.get("maxGroups") or 1)
            max_users = int(payload.get("maxUsers") or 50)
        except (ValueError, TypeError) as exc:
            raise AppError(400, 40001, "License maxGroups / maxUsers 必须是正整数") from exc
        if max_groups < 1 or max_users < 1:
            raise AppError(400, 40001, "License maxGroups / maxUsers 必须大于等于 1")

        payload_str = json.dumps(payload, ensure_ascii=False)
        fp_str = json.dumps(expected_fp, ensure_ascii=False)
        modules_str = json.dumps(payload.get("modules") or ["ALL"], ensure_ascii=False)

        db.add(
            SysLicense(
                instance_name=str(payload.get("institutionName") or "Unknown"),
                license_payload=payload_str,
                signature=signature,
                machine_factors=fp_str,
                max_groups=max_groups,
                max_users=max_users,
                modules=modules_str,
                valid_from=valid_from_date,
                valid_until=expire_dt.date(),
                last_run_time=effective_last_run.replace(tzinfo=None),
                grace_started_at=None,
                status="ACTIVE",
            )
        )
        db.commit()
        self._write_heartbeat_ts(effective_last_run)
        self.invalidate_cache()
        return self.evaluate(db, now_utc=now, force_refresh=True)

    def evaluate(
        self,
        db: Session,
        *,
        now_utc: datetime | None = None,
        force_refresh: bool = False,
    ) -> LicenseState:
        now_mono = time.monotonic()
        if not force_refresh and self._cached_state is not None and now_mono < self._cache_expires_at:
            return self._cached_state

        now = now_utc or datetime.now(timezone.utc)
        lic = db.execute(select(SysLicense).order_by(SysLicense.id.desc())).scalars().first()
        if lic is None:
            state = LicenseState(
                status="UNLICENSED",
                read_only=True,
                reason="系统尚未导入有效离线 License，已进入只读模式（允许查询、导出与导入授权）",
            )
            self._set_cache(state, now_mono)
            return state

        try:
            payload = json.loads(lic.license_payload)
            signature = lic.signature
            lic_id = str(payload.get("licenseId") or f"LIC-{lic.id}")
            expire_dt = datetime.fromisoformat(str(payload["expireAt"]).replace("Z", "+00:00"))
            if expire_dt.tzinfo is None:
                expire_dt = expire_dt.replace(tzinfo=timezone.utc)
        except Exception:
            state = LicenseState(status="INVALID", read_only=True, reason="License 数据损坏，已切换只读模式")
            self._set_cache(state, now_mono)
            return state

        days_remaining = max(0, (expire_dt - now).days)

        if not self.verify_rsa_signature(payload, signature):
            state = LicenseState(
                status="INVALID",
                read_only=True,
                reason="License 签名校验失败，已切换只读模式",
                license_id=lic_id,
            )
            self._set_cache(state, now_mono)
            return state

        # Monotonic clock-rollback check against DB last_run_time and host heartbeat file
        tolerance = timedelta(minutes=5)
        high_water = self._get_high_water_mark(db, lic)

        if high_water is not None and now + tolerance < high_water:
            state = LicenseState(
                status="CLOCK_ROLLBACK",
                read_only=True,
                reason="检测到系统时钟异常回拨，已触发防篡改只读保护",
                license_id=lic_id,
                institution_name=lic.instance_name,
                expire_at=expire_dt.isoformat(),
                max_groups=lic.max_groups,
                max_users=lic.max_users,
                days_remaining=days_remaining,
            )
            self._set_cache(state, now_mono)
            return state

        if high_water is None or now > high_water:
            lic.last_run_time = now.replace(tzinfo=None)
            db.commit()
            self._write_heartbeat_ts(now)

        # P1-4: 7-day hardware fingerprint drift grace period using grace_started_at
        fp_matched = self.match_fingerprint(payload.get("hardwareFingerprint") or {}, self.read_host_fingerprint())
        if not fp_matched:
            if lic.grace_started_at is None:
                lic.grace_started_at = now.replace(tzinfo=None)
                lic.status = "GRACE"
                db.commit()
            grace_start = (
                lic.grace_started_at
                if lic.grace_started_at.tzinfo
                else lic.grace_started_at.replace(tzinfo=timezone.utc)
            )
            drift_grace_end = grace_start + timedelta(days=self.settings.LICENSE_GRACE_DAYS)
            if now <= drift_grace_end:
                state = LicenseState(
                    status="GRACE_PERIOD",
                    read_only=False,
                    reason=f"检测到宿主机硬件变更，已进入 {self.settings.LICENSE_GRACE_DAYS} 天宽限期，请及时申请更换 License",
                    license_id=lic_id,
                    institution_name=lic.instance_name,
                    expire_at=expire_dt.isoformat(),
                    max_groups=lic.max_groups,
                    max_users=lic.max_users,
                    days_remaining=days_remaining,
                )
            else:
                state = LicenseState(
                    status="READ_ONLY",
                    read_only=True,
                    reason="宿主机硬件指纹漂移已超过宽限期，系统已降级为只读与导出模式",
                    license_id=lic_id,
                    institution_name=lic.instance_name,
                    expire_at=expire_dt.isoformat(),
                    max_groups=lic.max_groups,
                    max_users=lic.max_users,
                    days_remaining=days_remaining,
                )
            self._set_cache(state, now_mono)
            return state
        elif lic.grace_started_at is not None:
            lic.grace_started_at = None
            db.commit()

        if lic.valid_from is not None and now.date() < lic.valid_from:
            state = LicenseState(
                status="NOT_YET_VALID",
                read_only=True,
                reason=f"授权尚未到生效日期（生效日 {lic.valid_from.isoformat()}），暂处于只读保护模式",
                license_id=lic_id,
                institution_name=lic.instance_name,
                expire_at=expire_dt.isoformat(),
                max_groups=lic.max_groups,
                max_users=lic.max_users,
                days_remaining=days_remaining,
            )
            self._set_cache(state, now_mono)
            return state

        grace_end = expire_dt + timedelta(days=self.settings.LICENSE_GRACE_DAYS)

        if now <= expire_dt:
            state = LicenseState(
                status="ACTIVE",
                read_only=False,
                reason="授权正常",
                license_id=lic_id,
                institution_name=lic.instance_name,
                expire_at=expire_dt.isoformat(),
                max_groups=lic.max_groups,
                max_users=lic.max_users,
                days_remaining=days_remaining,
            )
        elif now <= grace_end:
            state = LicenseState(
                status="GRACE_PERIOD",
                read_only=False,
                reason=f"授权已过期，当前处于 {self.settings.LICENSE_GRACE_DAYS} 天宽限期内，请尽快续期",
                license_id=lic_id,
                institution_name=lic.instance_name,
                expire_at=expire_dt.isoformat(),
                max_groups=lic.max_groups,
                max_users=lic.max_users,
                days_remaining=0,
            )
        else:
            state = LicenseState(
                status="READ_ONLY",
                read_only=True,
                reason="授权已超过宽限期，系统已降级为永久只读与导出模式",
                license_id=lic_id,
                institution_name=lic.instance_name,
                expire_at=expire_dt.isoformat(),
                max_groups=lic.max_groups,
                max_users=lic.max_users,
                days_remaining=0,
            )

        self._set_cache(state, now_mono)
        return state

    def _set_cache(self, state: LicenseState, now_mono: float) -> None:
        self._cached_state = state
        self._cache_expires_at = now_mono + self.settings.LICENSE_CACHE_TTL_SECONDS

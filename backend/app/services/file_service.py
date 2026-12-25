from __future__ import annotations

import base64
import hashlib
import html
import json
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import jwt
from sqlalchemy import or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models.core import SysAuditLog, SysGroupMember, SysUser
from app.models.ext import FileFolder, FileObject, FileVersion
from app.utils.time_util import iso_utc


def _storage_root() -> Path:
    root = Path(get_settings().FILE_STORAGE_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_filename(name: str) -> str:
    cleaned = Path(name or "unnamed.bin").name.strip()
    if not cleaned or cleaned in (".", ".."):
        return "unnamed.bin"
    return cleaned[:255]


def _resolve_object_path(object_key: str) -> Path:
    root = _storage_root().resolve()
    candidate = (root / object_key).resolve()
    if not candidate.is_relative_to(root):
        raise AppError(400, 40001, "非法文件路径")
    return candidate


def _write_object(object_key: str, raw_bytes: bytes) -> Path:
    dest = _resolve_object_path(object_key)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw_bytes)
    return dest


def _serialize_file(f: FileObject) -> dict[str, Any]:
    original_name = f.file_name
    prefix = f"__del{f.id}__"
    if f.is_deleted == 1 and original_name.startswith(prefix):
        original_name = original_name[len(prefix):]
    return {
        "id": f.id,
        "folderId": f.folder_id,
        "fileName": original_name,
        "storageName": f.file_name,
        "mimeType": f.mime_type,
        "sizeBytes": f.size_bytes,
        "sha256": f.sha256,
        "currentVersion": f.current_version,
        "watermarkEnabled": bool(f.watermark_enabled),
        "isDeleted": f.is_deleted == 1,
        "uploadedBy": f.uploaded_by,
        "createdAt": iso_utc(f.created_at),
    }


class FileService:
    """M2 组内共享文件、版本历史与动态水印预览服务."""

    @staticmethod
    def create_folder(
        db: Session,
        group_id: int,
        user_id: int,
        name: str,
        parent_id: int | None = None,
    ) -> dict[str, Any]:
        cleaned = name.strip()
        if not cleaned:
            raise AppError(400, 40001, "文件夹名称不能为空")
        if parent_id is not None:
            parent = db.execute(
                select(FileFolder).where(FileFolder.id == parent_id, FileFolder.group_id == group_id)
            ).scalar_one_or_none()
            if parent is None:
                raise AppError(404, 40401, "父目录不存在或不属于当前课题组")

        sibling_stmt = select(FileFolder.id).where(
            FileFolder.group_id == group_id,
            FileFolder.name == cleaned,
        )
        if parent_id is None:
            sibling_stmt = sibling_stmt.where(FileFolder.parent_id.is_(None))
        else:
            sibling_stmt = sibling_stmt.where(FileFolder.parent_id == parent_id)
        if db.execute(sibling_stmt).first() is not None:
            raise AppError(409, 40901, f"同级目录下已存在同名文件夹「{cleaned}」")

        folder = FileFolder(
            group_id=group_id,
            parent_id=parent_id,
            name=cleaned,
            created_by=user_id,
        )
        db.add(folder)
        db.commit()
        db.refresh(folder)
        return {
            "id": folder.id,
            "parentId": folder.parent_id,
            "name": folder.name,
            "createdBy": folder.created_by,
        }

    @staticmethod
    def list_folders(db: Session, group_id: int) -> list[dict[str, Any]]:
        rows = db.execute(
            select(FileFolder).where(FileFolder.group_id == group_id).order_by(FileFolder.id.asc())
        ).scalars().all()
        return [
            {"id": f.id, "parentId": f.parent_id, "name": f.name, "createdBy": f.created_by}
            for f in rows
        ]

    @staticmethod
    def upload_file(
        db: Session,
        group_id: int,
        user_id: int,
        filename: str,
        mime_type: str | None,
        raw_bytes: bytes,
        folder_id: int | None = None,
        watermark_enabled: bool = True,
    ) -> dict[str, Any]:
        if not raw_bytes:
            raise AppError(400, 40001, "上传文件内容为空")
        max_mb = get_settings().MAX_UPLOAD_MB
        if len(raw_bytes) > max_mb * 1024 * 1024:
            raise AppError(400, 40001, f"文件体积超过 {max_mb}MB 上限")

        if folder_id is not None:
            folder = db.execute(
                select(FileFolder).where(FileFolder.id == folder_id, FileFolder.group_id == group_id)
            ).scalar_one_or_none()
            if folder is None:
                raise AppError(404, 40401, "目标文件夹不存在或不属于当前课题组")

        safe_name = _safe_filename(filename)
        folder_key = int(folder_id or 0)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        mime = mime_type or "application/octet-stream"

        # Retry loop with DB unique constraint (group_id, folder_key, file_name) + CAS current_version
        # so concurrent uploads of the same filename never lose a version or produce duplicate file rows.
        last_exc: Exception | None = None
        for _attempt in range(8):
            fobj = db.execute(
                select(FileObject)
                .where(
                    FileObject.group_id == group_id,
                    FileObject.folder_key == folder_key,
                    FileObject.file_name == safe_name,
                    FileObject.is_deleted == 0,
                )
                .execution_options(populate_existing=True)
            ).scalar_one_or_none()

            if fobj is None:
                fobj = FileObject(
                    group_id=group_id,
                    folder_id=folder_id,
                    folder_key=folder_key,
                    file_name=safe_name,
                    mime_type=mime,
                    size_bytes=len(raw_bytes),
                    sha256=digest,
                    current_version=1,
                    watermark_enabled=1 if watermark_enabled else 0,
                    is_deleted=0,
                    uploaded_by=user_id,
                )
                db.add(fobj)
                try:
                    db.flush()
                except IntegrityError as exc:
                    db.rollback()
                    last_exc = exc
                    continue
                version_no = 1
            else:
                expected_cv = int(fobj.current_version)
                version_no = expected_cv + 1
                claim = db.execute(
                    update(FileObject)
                    .where(
                        FileObject.id == fobj.id,
                        FileObject.group_id == group_id,
                        FileObject.is_deleted == 0,
                        FileObject.current_version == expected_cv,
                    )
                    .values(
                        current_version=version_no,
                        size_bytes=len(raw_bytes),
                        sha256=digest,
                        mime_type=mime,
                        uploaded_by=user_id,
                    )
                )
                if claim.rowcount != 1:
                    db.rollback()
                    continue

            fobj_id = fobj.id
            object_key = f"g{group_id}/f{fobj_id}/v{version_no}_{secrets.token_hex(4)}_{safe_name}"
            dest = _write_object(object_key, raw_bytes)
            db.add(
                FileVersion(
                    group_id=group_id,
                    file_id=fobj_id,
                    version_no=version_no,
                    object_key=object_key,
                    size_bytes=len(raw_bytes),
                    sha256=digest,
                    uploaded_by=user_id,
                )
            )
            try:
                db.commit()
            except IntegrityError as exc:
                db.rollback()
                dest.unlink(missing_ok=True)
                last_exc = exc
                continue
            except Exception:
                db.rollback()
                dest.unlink(missing_ok=True)
                raise

            db.expire_all()
            fresh = db.get(FileObject, fobj_id)
            return _serialize_file(fresh)

        raise AppError(409, 40901, "同名文件正在被并发上传，请稍后重试") from last_exc

    @staticmethod
    def list_files(
        db: Session,
        group_id: int,
        folder_id: int | None = None,
        is_deleted: bool = False,
    ) -> list[dict[str, Any]]:
        stmt = select(FileObject).where(
            FileObject.group_id == group_id,
            FileObject.is_deleted == (1 if is_deleted else 0),
        )
        if folder_id is not None and not is_deleted:
            stmt = stmt.where(FileObject.folder_id == folder_id)
        rows = db.execute(stmt.order_by(FileObject.id.desc())).scalars().all()
        return [_serialize_file(f) for f in rows]

    @staticmethod
    def _get_file_or_404(
        db: Session, group_id: int, file_id: int, include_deleted: bool = False
    ) -> FileObject:
        fobj = db.execute(
            select(FileObject).where(FileObject.id == file_id, FileObject.group_id == group_id)
        ).scalar_one_or_none()
        if fobj is None or (fobj.is_deleted == 1 and not include_deleted):
            raise AppError(404, 40401, "文件不存在或不属于当前课题组")
        return fobj

    @staticmethod
    def get_version_bytes(
        db: Session,
        group_id: int,
        file_id: int,
        version_no: int | None = None,
        include_deleted: bool = False,
    ) -> tuple[FileObject, FileVersion, bytes]:
        fobj = FileService._get_file_or_404(db, group_id, file_id, include_deleted=include_deleted)
        target_ver = version_no if version_no is not None else fobj.current_version
        ver = db.execute(
            select(FileVersion).where(
                FileVersion.file_id == fobj.id,
                FileVersion.version_no == target_ver,
            )
        ).scalar_one_or_none()
        if ver is None:
            raise AppError(404, 40401, "文件版本记录缺失")
        path = _resolve_object_path(ver.object_key)
        if not path.exists():
            raise AppError(404, 40401, "底层存储文件已丢失")
        return fobj, ver, path.read_bytes()

    @staticmethod
    def get_file_bytes(db: Session, group_id: int, file_id: int) -> tuple[FileObject, bytes]:
        fobj, _ver, raw = FileService.get_version_bytes(db, group_id, file_id)
        return fobj, raw

    @staticmethod
    def list_versions(db: Session, group_id: int, file_id: int) -> list[dict[str, Any]]:
        fobj = FileService._get_file_or_404(db, group_id, file_id)
        rows = db.execute(
            select(FileVersion, SysUser.real_name)
            .outerjoin(SysUser, SysUser.id == FileVersion.uploaded_by)
            .where(FileVersion.file_id == fobj.id)
            .order_by(FileVersion.version_no.desc())
        ).all()
        return [
            {
                "id": v.id,
                "versionNo": v.version_no,
                "sizeBytes": v.size_bytes,
                "sha256": v.sha256,
                "uploadedBy": v.uploaded_by,
                "uploaderName": rname or "",
                "createdAt": iso_utc(v.created_at),
                "isCurrent": v.version_no == fobj.current_version,
            }
            for v, rname in rows
        ]

    @staticmethod
    def restore_version(
        db: Session,
        group_id: int,
        file_id: int,
        version_no: int,
        user_id: int,
    ) -> dict[str, Any]:
        fobj = FileService._get_file_or_404(db, group_id, file_id)
        folder_id = fobj.folder_id
        file_name = fobj.file_name
        watermark_enabled = bool(fobj.watermark_enabled)
        _f, _v, raw = FileService.get_version_bytes(db, group_id, file_id, version_no=version_no)
        data = FileService.upload_file(
            db=db,
            group_id=group_id,
            user_id=user_id,
            filename=file_name,
            mime_type=fobj.mime_type,
            raw_bytes=raw,
            folder_id=folder_id,
            watermark_enabled=watermark_enabled,
        )
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=user_id,
                action="FILE_VERSION_RESTORE",
                resource_type="FILE_OBJECT",
                resource_id=str(file_id),
                detail=json.dumps(
                    {"fromVersion": version_no, "newVersion": data["currentVersion"]}, ensure_ascii=False
                ),
            )
        )
        db.commit()
        return data

    @staticmethod
    def soft_delete_file(
        db: Session, group_id: int, file_id: int, user_id: int, role_code: str
    ) -> dict[str, Any]:
        fobj = FileService._get_file_or_404(db, group_id, file_id)
        if fobj.uploaded_by != user_id and role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "仅上传者本人或课题组管理员可删除该文件")
        original_name = fobj.file_name
        tomb_name = f"__del{fobj.id}__{original_name[:220]}"
        # Retry in the unlikely event of a filename collision on rename
        fobj.is_deleted = 1
        fobj.file_name = tomb_name
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=user_id,
                action="FILE_DELETE",
                resource_type="FILE_OBJECT",
                resource_id=str(fobj.id),
                detail=json.dumps({"fileName": original_name}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(fobj)
        return _serialize_file(fobj)

    @staticmethod
    def restore_deleted_file(
        db: Session, group_id: int, file_id: int, user_id: int, role_code: str
    ) -> dict[str, Any]:
        fobj = FileService._get_file_or_404(db, group_id, file_id, include_deleted=True)
        if fobj.is_deleted != 1:
            raise AppError(409, 40901, "该文件不在回收站中")
        if fobj.uploaded_by != user_id and role_code not in ("PI", "GROUP_ADMIN"):
            raise AppError(403, 40301, "仅上传者本人或课题组管理员可还原该文件")
        prefix = f"__del{fobj.id}__"
        original_name = fobj.file_name[len(prefix):] if fobj.file_name.startswith(prefix) else fobj.file_name
        conflict = db.execute(
            select(FileObject.id).where(
                FileObject.group_id == group_id,
                FileObject.folder_key == fobj.folder_key,
                FileObject.file_name == original_name,
                FileObject.is_deleted == 0,
            )
        ).first()
        if conflict is not None:
            raise AppError(409, 40901, f"原目录下已存在同名文件「{original_name}」，请先重命名后再还原")
        fobj.file_name = original_name
        fobj.is_deleted = 0
        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=user_id,
                action="FILE_RESTORE",
                resource_type="FILE_OBJECT",
                resource_id=str(fobj.id),
                detail=json.dumps({"fileName": original_name}, ensure_ascii=False),
            )
        )
        db.commit()
        db.refresh(fobj)
        return _serialize_file(fobj)

    @staticmethod
    def build_watermark_preview(
        db: Session,
        group_id: int,
        file_id: int,
        user_id: int,
        username: str,
        real_name: str,
    ) -> dict[str, Any]:
        fobj = FileService._get_file_or_404(db, group_id, file_id)

        now = datetime.now(timezone.utc)
        watermark_text = f"{real_name} ({username}) · G{group_id} · {now.strftime('%Y-%m-%d %H:%M UTC')}"
        settings = get_settings()
        user_obj = db.get(SysUser, user_id)
        token_ver = int(user_obj.token_version) if user_obj is not None else 1
        preview_token = jwt.encode(
            {
                "typ": "file_preview",
                "fid": fobj.id,
                "gid": group_id,
                "uid": user_id,
                "tv": token_ver,
                "wm": watermark_text,
                "exp": int((now + timedelta(minutes=15)).timestamp()),
            },
            settings.JWT_SECRET,
            algorithm="HS256",
        )
        internal_base = settings.BACKEND_INTERNAL_URL.rstrip("/")
        download_url = f"{internal_base}/api/v1/files/{fobj.id}/download?token={preview_token}"
        encoded_download = base64.urlsafe_b64encode(download_url.encode("utf-8")).decode("ascii")

        db.add(
            SysAuditLog(
                group_id=group_id,
                operator_id=user_id,
                action="FILE_PREVIEW",
                resource_type="FILE_OBJECT",
                resource_id=str(fobj.id),
                detail=json.dumps({"fileName": fobj.file_name, "watermark": watermark_text}, ensure_ascii=False),
            )
        )
        db.commit()

        return {
            "fileId": fobj.id,
            "fileName": fobj.file_name,
            "mimeType": fobj.mime_type,
            "currentVersion": fobj.current_version,
            "watermarkEnabled": bool(fobj.watermark_enabled),
            "watermarkText": watermark_text,
            "previewToken": preview_token,
            "previewUrl": f"/preview/onlinePreview?url={encoded_download}",
            "watermarkSvgUrl": f"/api/v1/files/{fobj.id}/watermark.svg",
            # Local download URL carrying short-lived preview token so in-app iframe/img preview works
            # without exposing long-lived access tokens in query strings.
            "inlinePreviewUrl": f"/api/v1/files/{fobj.id}/download?token={preview_token}",
        }

    @staticmethod
    def verify_preview_token(token: str, expected_file_id: int, db: Session | None = None) -> int:
        settings = get_settings()
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError as exc:
            raise AppError(401, 40101, "预览令牌无效或已过期") from exc
        if payload.get("typ") != "file_preview" or int(payload.get("fid", -1)) != expected_file_id:
            raise AppError(403, 40301, "预览令牌与目标文件不匹配")
        gid = int(payload["gid"])
        if db is not None:
            uid = int(payload.get("uid") or 0)
            tv = payload.get("tv")
            user = db.get(SysUser, uid)
            if user is None or user.status != 1 or tv is None or int(tv) < int(user.token_version):
                raise AppError(401, 40101, "预览令牌已失效，请重新获取预览链接")
            mem = db.execute(
                select(SysGroupMember.id).where(
                    SysGroupMember.group_id == gid,
                    SysGroupMember.user_id == uid,
                    SysGroupMember.status == 1,
                )
            ).scalar_one_or_none()
            if mem is None:
                raise AppError(403, 40301, "成员已不在当前课题组，预览权限已失效")
        return gid

    @staticmethod
    def render_watermark_svg(watermark_text: str) -> str:
        safe = html.escape(watermark_text)
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="360" height="200">'
            '<g transform="rotate(-24 180 100)" opacity="0.16">'
            f'<text x="20" y="105" font-family="sans-serif" font-size="14" fill="#1f2937">{safe}</text>'
            "</g></svg>"
        )

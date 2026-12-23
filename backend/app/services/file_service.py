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
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppError
from app.models.core import SysAuditLog
from app.models.ext import FileFolder, FileObject, FileVersion


def _storage_root() -> Path:
    root = Path(get_settings().FILE_STORAGE_DIR)
    root.mkdir(parents=True, exist_ok=True)
    return root


def _safe_filename(name: str) -> str:
    cleaned = Path(name or "unnamed.bin").name.strip()
    if not cleaned or cleaned in (".", ".."):
        return "unnamed.bin"
    return cleaned[:255]


class FileService:
    """M10 组内共享文件、版本历史与动态水印预览服务."""

    @staticmethod
    def create_folder(
        db: Session,
        group_id: int,
        user_id: int,
        name: str,
        parent_id: int | None = None,
    ) -> dict[str, Any]:
        if parent_id is not None:
            parent = db.execute(
                select(FileFolder).where(FileFolder.id == parent_id, FileFolder.group_id == group_id)
            ).scalar_one_or_none()
            if parent is None:
                raise AppError(404, 40401, "父目录不存在或不属于当前课题组")

        folder = FileFolder(
            group_id=group_id,
            parent_id=parent_id,
            name=name.strip(),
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
        digest = hashlib.sha256(raw_bytes).hexdigest()

        existing = db.execute(
            select(FileObject).where(
                FileObject.group_id == group_id,
                FileObject.folder_id == folder_id,
                FileObject.file_name == safe_name,
            )
        ).scalar_one_or_none()

        if existing is None:
            fobj = FileObject(
                group_id=group_id,
                folder_id=folder_id,
                file_name=safe_name,
                mime_type=mime_type or "application/octet-stream",
                size_bytes=len(raw_bytes),
                sha256=digest,
                current_version=1,
                watermark_enabled=1 if watermark_enabled else 0,
                uploaded_by=user_id,
            )
            db.add(fobj)
            db.flush()
            version_no = 1
        else:
            version_no = existing.current_version + 1
            existing.current_version = version_no
            existing.size_bytes = len(raw_bytes)
            existing.sha256 = digest
            existing.mime_type = mime_type or existing.mime_type
            existing.uploaded_by = user_id
            fobj = existing

        object_key = f"g{group_id}/f{fobj.id}/v{version_no}_{secrets.token_hex(4)}_{safe_name}"
        dest = _storage_root() / object_key
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw_bytes)

        ver = FileVersion(
            group_id=group_id,
            file_id=fobj.id,
            version_no=version_no,
            object_key=object_key,
            size_bytes=len(raw_bytes),
            uploaded_by=user_id,
        )
        db.add(ver)
        db.commit()
        db.refresh(fobj)
        return {
            "id": fobj.id,
            "folderId": fobj.folder_id,
            "fileName": fobj.file_name,
            "mimeType": fobj.mime_type,
            "sizeBytes": fobj.size_bytes,
            "sha256": fobj.sha256,
            "currentVersion": fobj.current_version,
            "watermarkEnabled": bool(fobj.watermark_enabled),
        }

    @staticmethod
    def list_files(db: Session, group_id: int, folder_id: int | None = None) -> list[dict[str, Any]]:
        stmt = select(FileObject).where(FileObject.group_id == group_id)
        if folder_id is not None:
            stmt = stmt.where(FileObject.folder_id == folder_id)
        rows = db.execute(stmt.order_by(FileObject.id.desc())).scalars().all()
        return [
            {
                "id": f.id,
                "folderId": f.folder_id,
                "fileName": f.file_name,
                "mimeType": f.mime_type,
                "sizeBytes": f.size_bytes,
                "sha256": f.sha256,
                "currentVersion": f.current_version,
                "watermarkEnabled": bool(f.watermark_enabled),
            }
            for f in rows
        ]

    @staticmethod
    def get_file_bytes(db: Session, group_id: int, file_id: int) -> tuple[FileObject, bytes]:
        fobj = db.execute(
            select(FileObject).where(FileObject.id == file_id, FileObject.group_id == group_id)
        ).scalar_one_or_none()
        if fobj is None:
            raise AppError(404, 40401, "文件不存在或不属于当前课题组")
        ver = db.execute(
            select(FileVersion).where(
                FileVersion.file_id == fobj.id,
                FileVersion.version_no == fobj.current_version,
            )
        ).scalar_one_or_none()
        if ver is None:
            raise AppError(404, 40401, "文件版本记录缺失")
        path = _storage_root() / ver.object_key
        if not path.exists():
            raise AppError(404, 40401, "底层存储文件已丢失")
        return fobj, path.read_bytes()

    @staticmethod
    def build_watermark_preview(
        db: Session,
        group_id: int,
        file_id: int,
        user_id: int,
        username: str,
        real_name: str,
    ) -> dict[str, Any]:
        fobj = db.execute(
            select(FileObject).where(FileObject.id == file_id, FileObject.group_id == group_id)
        ).scalar_one_or_none()
        if fobj is None:
            raise AppError(404, 40401, "文件不存在或不属于当前课题组")

        now = datetime.now(timezone.utc)
        watermark_text = f"{real_name} ({username}) · G{group_id} · {now.strftime('%Y-%m-%d %H:%M UTC')}"
        settings = get_settings()
        preview_token = jwt.encode(
            {
                "typ": "file_preview",
                "fid": fobj.id,
                "gid": group_id,
                "uid": user_id,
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
            "currentVersion": fobj.current_version,
            "watermarkEnabled": bool(fobj.watermark_enabled),
            "watermarkText": watermark_text,
            "previewToken": preview_token,
            "previewUrl": f"/preview/onlinePreview?url={encoded_download}",
            "watermarkSvgUrl": f"/api/v1/files/{fobj.id}/watermark.svg",
        }

    @staticmethod
    def verify_preview_token(token: str, expected_file_id: int) -> int:
        settings = get_settings()
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
        except jwt.PyJWTError as exc:
            raise AppError(401, 40101, "预览令牌无效或已过期") from exc
        if payload.get("typ") != "file_preview" or int(payload.get("fid", -1)) != expected_file_id:
            raise AppError(403, 40301, "预览令牌与目标文件不匹配")
        return int(payload["gid"])

    @staticmethod
    def render_watermark_svg(watermark_text: str) -> str:
        safe = html.escape(watermark_text)
        return (
            '<svg xmlns="http://www.w3.org/2000/svg" width="360" height="200">'
            '<g transform="rotate(-24 180 100)" opacity="0.16">'
            f'<text x="20" y="105" font-family="sans-serif" font-size="14" fill="#1f2937">{safe}</text>'
            "</g></svg>"
        )

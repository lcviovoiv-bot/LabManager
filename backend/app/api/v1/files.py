from __future__ import annotations

import base64
import json
import re
from urllib.parse import parse_qs, quote, urlparse

import jwt
from fastapi import APIRouter, Depends, File, Form, Header, Request, UploadFile
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.api.deps import (
    TenantContext,
    _bearer_scheme,
    get_current_user,
    get_tenant_context,
    require_writable_license,
)
from app.core.config import Settings, get_settings
from app.core.database import get_db
from app.core.exceptions import AppError, ok
from app.core.redis_client import RedisStore, get_redis_store
from app.models.core import SysAuditLog
from app.services.file_service import FileService

router = APIRouter(prefix="/files", tags=["Files"])


class CreateFolderRequest(BaseModel):
    name: str = Field(min_length=1, max_length=128)
    parentId: int | None = None


@router.post("/folders", dependencies=[Depends(require_writable_license)])
def create_folder(
    req: CreateFolderRequest,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.create_folder(db, ctx.group_id, ctx.user.user_id, req.name, req.parentId))


@router.get("/folders")
def list_folders(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.list_folders(db, ctx.group_id))


_BLOCKED_UPLOAD_EXTS = {
    ".html", ".htm", ".xhtml", ".svg", ".svgz",
    ".js", ".mjs", ".cjs", ".vbs",
    ".exe", ".dll", ".msi", ".com", ".scr",
    ".sh", ".bash", ".zsh", ".bat", ".cmd", ".ps1",
    ".php", ".phtml", ".jsp", ".jspx", ".asp", ".aspx",
}
_BLOCKED_UPLOAD_MIMES = {
    "text/html", "application/xhtml+xml", "image/svg+xml",
    "application/javascript", "text/javascript", "application/x-javascript",
    "application/x-sh", "application/x-shellscript", "application/x-msdownload",
    "application/x-php", "text/x-php",
}
_UPLOAD_CHUNK_SIZE = 1024 * 1024


async def _read_upload_bounded(file: UploadFile, max_mb: int) -> bytes:
    max_bytes = max_mb * 1024 * 1024
    chunks: list[bytes] = []
    total = 0
    while True:
        chunk = await file.read(_UPLOAD_CHUNK_SIZE)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise AppError(400, 40001, f"文件体积超过 {max_mb}MB 上限")
        chunks.append(chunk)
    return b"".join(chunks)


def _validate_upload_type(filename: str, content_type: str | None) -> None:
    lower_name = (filename or "").strip().lower()
    for ext in _BLOCKED_UPLOAD_EXTS:
        if lower_name.endswith(ext):
            raise AppError(400, 40001, f"安全策略拦截：禁止上传可执行或脚本类文件（{ext}）")
    mime_base = (content_type or "").split(";", 1)[0].strip().lower()
    if mime_base in _BLOCKED_UPLOAD_MIMES:
        raise AppError(400, 40001, f"安全策略拦截：禁止上传该 MIME 类型文件（{mime_base}）")


@router.post("/upload", dependencies=[Depends(require_writable_license)])
async def upload_file(
    file: UploadFile = File(...),
    folderId: int | None = Form(default=None),
    watermarkEnabled: bool = Form(default=True),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    fname = file.filename or "unnamed.bin"
    _validate_upload_type(fname, file.content_type)
    raw = await _read_upload_bounded(file, settings.MAX_UPLOAD_MB)
    data = FileService.upload_file(
        db=db,
        group_id=ctx.group_id,
        user_id=ctx.user.user_id,
        filename=fname,
        mime_type=file.content_type,
        raw_bytes=raw,
        folder_id=folderId,
        watermark_enabled=watermarkEnabled,
    )
    return ok(data)


@router.get("/recycle-bin")
def list_recycle_bin(
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.list_files(db, ctx.group_id, is_deleted=True))


_PREVIEW_DOWNLOAD_PATH_RE = re.compile(r"^/api/v1/files/(\d+)/download$")


@router.get("/preview-auth")
def preview_auth(
    x_original_uri: str | None = Header(default=None, alias="X-Original-URI"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
):
    """Nginx auth_request endpoint for /preview/ (kkFileView) preventing unauthenticated & Bearer SSRF."""
    if not x_original_uri:
        raise AppError(401, 40101, "缺少文件预览鉴权凭据")

    parsed_orig = urlparse(x_original_uri)
    url_vals = parse_qs(parsed_orig.query).get("url")
    if not url_vals:
        raise AppError(401, 40101, "缺少预览目标参数")

    b64_raw = url_vals[0].strip()
    try:
        padded = b64_raw + "=" * ((4 - len(b64_raw) % 4) % 4)
        decoded_url = base64.urlsafe_b64decode(padded).decode("utf-8")
    except Exception:
        raise AppError(403, 40301, "预览目标地址编码非法")

    expected_base = settings.BACKEND_INTERNAL_URL.rstrip("/")
    parsed_target = urlparse(decoded_url)
    parsed_expected = urlparse(expected_base)
    if parsed_target.scheme != parsed_expected.scheme or parsed_target.netloc != parsed_expected.netloc:
        raise AppError(403, 40301, "拒绝非本服务受信任域名的预览请求（SSRF 防护）")

    m = _PREVIEW_DOWNLOAD_PATH_RE.match(parsed_target.path or "")
    if not m:
        raise AppError(403, 40301, "预览目标路径非法")

    file_id = int(m.group(1))
    token_vals = parse_qs(parsed_target.query).get("token")
    if not token_vals or not token_vals[0]:
        raise AppError(401, 40101, "预览目标缺少有效签名 Token")

    FileService.verify_preview_token(token_vals[0], file_id, db=db)
    return Response(status_code=204)


@router.get("")
def list_files(
    folderId: int | None = None,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.list_files(db, ctx.group_id, folderId))


@router.get("/{file_id}/preview-token")
def get_preview_token(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    data = FileService.build_watermark_preview(
        db=db,
        group_id=ctx.group_id,
        file_id=file_id,
        user_id=ctx.user.user_id,
        username=ctx.user.username,
        real_name=ctx.user.real_name,
    )
    return ok(data)


@router.get("/{file_id}/watermark.svg")
def get_watermark_svg(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    preview = FileService.build_watermark_preview(
        db=db,
        group_id=ctx.group_id,
        file_id=file_id,
        user_id=ctx.user.user_id,
        username=ctx.user.username,
        real_name=ctx.user.real_name,
    )
    svg = FileService.render_watermark_svg(preview["watermarkText"])
    return Response(content=svg.encode("utf-8"), media_type="image/svg+xml")


def _resolve_download_context(
    file_id: int,
    request: Request,
    token: str | None,
    credentials: HTTPAuthorizationCredentials | None,
    x_group_id: str | None,
    db: Session,
    settings: Settings,
    redis_store: RedisStore,
) -> tuple[int, int]:
    """Return (group_id, operator_user_id) for token or Bearer authenticated download."""
    if token:
        group_id = FileService.verify_preview_token(token, file_id, db=db)
        try:
            payload = jwt.decode(token, settings.JWT_SECRET, algorithms=["HS256"])
            operator_id = int(payload.get("uid") or 0)
        except Exception:
            operator_id = 0
        return group_id, operator_id
    user = get_current_user(credentials=credentials, settings=settings, db=db, redis_store=redis_store)
    ctx = get_tenant_context(request=request, x_group_id=x_group_id, user=user, db=db)
    return ctx.group_id, ctx.user.user_id


_UNSAFE_INLINE_MIMES = {
    "text/html",
    "application/xhtml+xml",
    "image/svg+xml",
    "application/javascript",
    "text/javascript",
}


def _file_response(raw: bytes, filename: str, mime_type: str | None) -> Response:
    encoded_name = quote(filename)
    normalized_mime = (mime_type or "application/octet-stream").split(";")[0].strip().lower()
    headers = {
        "Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}",
        "X-Content-Type-Options": "nosniff",
    }
    if normalized_mime in _UNSAFE_INLINE_MIMES or filename.lower().endswith((".html", ".htm", ".svg", ".xhtml", ".js")):
        normalized_mime = "application/octet-stream"
        headers["Content-Security-Policy"] = "sandbox"
    return Response(
        content=raw,
        media_type=normalized_mime,
        headers=headers,
    )


@router.get("/{file_id}/download")
def download_file(
    file_id: int,
    request: Request,
    token: str | None = None,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    x_group_id: str | None = Header(default=None, alias="X-Group-Id"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    group_id, operator_id = _resolve_download_context(
        file_id, request, token, credentials, x_group_id, db, settings, redis_store
    )
    fobj, ver, raw = FileService.get_version_bytes(db, group_id, file_id)
    db.add(
        SysAuditLog(
            group_id=group_id,
            operator_id=operator_id,
            action="FILE_DOWNLOAD",
            resource_type="FILE_OBJECT",
            resource_id=str(file_id),
            detail=json.dumps(
                {"fileName": fobj.file_name, "versionNo": ver.version_no, "viaToken": bool(token)},
                ensure_ascii=False,
            ),
        )
    )
    db.commit()
    return _file_response(raw, fobj.file_name, fobj.mime_type)


@router.get("/{file_id}/versions")
def list_file_versions(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.list_versions(db, ctx.group_id, file_id))


@router.get("/{file_id}/versions/{version_no}/download")
def download_file_version(
    file_id: int,
    version_no: int,
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(_bearer_scheme),
    x_group_id: str | None = Header(default=None, alias="X-Group-Id"),
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
    redis_store: RedisStore = Depends(get_redis_store),
):
    group_id, operator_id = _resolve_download_context(
        file_id, request, None, credentials, x_group_id, db, settings, redis_store
    )
    fobj, ver, raw = FileService.get_version_bytes(db, group_id, file_id, version_no=version_no)
    db.add(
        SysAuditLog(
            group_id=group_id,
            operator_id=operator_id,
            action="FILE_DOWNLOAD",
            resource_type="FILE_OBJECT",
            resource_id=str(file_id),
            detail=json.dumps({"fileName": fobj.file_name, "versionNo": ver.version_no}, ensure_ascii=False),
        )
    )
    db.commit()
    return _file_response(raw, fobj.file_name, fobj.mime_type)


@router.post("/{file_id}/versions/{version_no}/restore", dependencies=[Depends(require_writable_license)])
def restore_file_version(
    file_id: int,
    version_no: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.restore_version(db, ctx.group_id, file_id, version_no, ctx.user.user_id))


@router.post("/{file_id}/delete", dependencies=[Depends(require_writable_license)])
def soft_delete_file_post(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.soft_delete_file(db, ctx.group_id, file_id, ctx.user.user_id, ctx.role_code))


@router.delete("/{file_id}", dependencies=[Depends(require_writable_license)])
def soft_delete_file_delete(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.soft_delete_file(db, ctx.group_id, file_id, ctx.user.user_id, ctx.role_code))


@router.post("/{file_id}/restore", dependencies=[Depends(require_writable_license)])
def restore_deleted_file(
    file_id: int,
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    return ok(FileService.restore_deleted_file(db, ctx.group_id, file_id, ctx.user.user_id, ctx.role_code))

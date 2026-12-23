from __future__ import annotations

from urllib.parse import quote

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
from app.core.exceptions import ok
from app.core.redis_client import RedisStore, get_redis_store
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


@router.post("/upload", dependencies=[Depends(require_writable_license)])
async def upload_file(
    file: UploadFile = File(...),
    folderId: int | None = Form(default=None),
    watermarkEnabled: bool = Form(default=True),
    ctx: TenantContext = Depends(get_tenant_context),
    db: Session = Depends(get_db),
):
    raw = await file.read()
    data = FileService.upload_file(
        db=db,
        group_id=ctx.group_id,
        user_id=ctx.user.user_id,
        filename=file.filename or "unnamed.bin",
        mime_type=file.content_type,
        raw_bytes=raw,
        folder_id=folderId,
        watermark_enabled=watermarkEnabled,
    )
    return ok(data)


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
    if token:
        group_id = FileService.verify_preview_token(token, file_id)
    else:
        user = get_current_user(credentials=credentials, settings=settings, db=db, redis_store=redis_store)
        ctx = get_tenant_context(request=request, x_group_id=x_group_id, user=user, db=db)
        group_id = ctx.group_id

    fobj, raw = FileService.get_file_bytes(db, group_id, file_id)
    encoded_name = quote(fobj.file_name)
    return Response(
        content=raw,
        media_type=fobj.mime_type or "application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{encoded_name}"},
    )

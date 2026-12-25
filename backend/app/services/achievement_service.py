from __future__ import annotations

import csv
import io
import re
from datetime import date
from typing import Any

from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.exceptions import AppError
from app.models.ext import Achievement
from app.models.lab import Project
from app.utils.csv_safe import sanitize_csv_row

_VALID_TYPES = ("PAPER", "PATENT", "AWARD", "OTHER")


def normalize_identifier(raw: str | None) -> str | None:
    if not raw or not raw.strip():
        return None
    s = raw.strip()
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s.strip().lower()


def normalize_title(raw: str) -> str:
    return re.sub(r"\s+", " ", raw.strip()).lower()


def _serialize(a: Achievement) -> dict[str, Any]:
    return {
        "id": a.id,
        "groupId": a.group_id,
        "projectId": a.project_id,
        "type": a.type,
        "title": a.title,
        "identifier": a.identifier,
        "authors": a.authors,
        "venue": a.venue,
        "publishDate": a.publish_date.isoformat() if a.publish_date else None,
        "createdAt": a.created_at.isoformat() if a.created_at else None,
    }


class AchievementService:
    """M9 科研成果登记、组内 DOI/专利号与标题查重及导出服务."""

    @staticmethod
    def check_duplicate(
        db: Session,
        group_id: int,
        identifier: str | None = None,
        title: str | None = None,
    ) -> dict[str, Any]:
        norm_id = normalize_identifier(identifier)
        norm_title = normalize_title(title)[:255] if title and title.strip() else None

        if norm_id:
            hit = db.execute(
                select(Achievement).where(
                    Achievement.group_id == group_id,
                    or_(
                        Achievement.norm_identifier == norm_id,
                        Achievement.identifier == norm_id,
                    ),
                )
            ).scalars().first()
            if hit is None:
                # Fallback for legacy rows with non-normalized identifier strings
                legacy_rows = db.execute(
                    select(Achievement).where(
                        Achievement.group_id == group_id,
                        Achievement.norm_identifier.is_(None),
                        Achievement.identifier.is_not(None),
                    )
                ).scalars().all()
                hit = next((r for r in legacy_rows if normalize_identifier(r.identifier) == norm_id), None)
            if hit is not None:
                return {
                    "duplicate": True,
                    "matchedId": hit.id,
                    "reason": f"DOI/专利号 {hit.identifier} 已在成果 #{hit.id} 登记",
                }

        if norm_title:
            hit = db.execute(
                select(Achievement).where(
                    Achievement.group_id == group_id,
                    Achievement.norm_title == norm_title,
                )
            ).scalars().first()
            if hit is not None:
                return {
                    "duplicate": True,
                    "matchedId": hit.id,
                    "reason": f"同名成果《{hit.title}》已在 #{hit.id} 登记",
                }
        return {"duplicate": False, "matchedId": None, "reason": None}

    @classmethod
    def create_achievement(
        cls,
        db: Session,
        group_id: int,
        ach_type: str,
        title: str,
        identifier: str | None = None,
        authors: str | None = None,
        venue: str | None = None,
        publish_date: date | None = None,
        project_id: int | None = None,
        file_object_key: str | None = None,
    ) -> dict[str, Any]:
        t = ach_type.strip().upper()
        if t not in _VALID_TYPES:
            raise AppError(400, 40001, f"成果类型仅支持 {', '.join(_VALID_TYPES)}")

        if project_id is not None:
            proj = db.execute(
                select(Project).where(Project.id == project_id, Project.group_id == group_id)
            ).scalar_one_or_none()
            if proj is None:
                raise AppError(404, 40401, "关联课题不存在或不属于当前课题组")

        if file_object_key:
            key_clean = file_object_key.strip()
            if ".." in key_clean or (key_clean.startswith("group_") and not key_clean.startswith(f"group_{group_id}/")):
                raise AppError(403, 40301, "越权拦截：成果附件引用的文件对象不属于当前课题组")

        dup = cls.check_duplicate(db, group_id, identifier=identifier, title=title)
        if dup["duplicate"]:
            raise AppError(409, 40901, f"成果查重拦截：{dup['reason']}")

        norm_id = normalize_identifier(identifier)
        norm_t = (normalize_title(title) or "untitled")[:255]
        ach = Achievement(
            group_id=group_id,
            project_id=project_id,
            type=t,
            title=title.strip(),
            identifier=norm_id,
            norm_identifier=norm_id,
            norm_title=norm_t,
            authors=authors.strip() if authors else None,
            venue=venue.strip() if venue else None,
            publish_date=publish_date,
            file_object_key=file_object_key,
        )
        db.add(ach)
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise AppError(409, 40901, "成果查重拦截：本组已登记相同 DOI/专利号或同名成果") from exc
        db.refresh(ach)
        return _serialize(ach)

    @staticmethod
    def list_achievements(db: Session, group_id: int, ach_type: str | None = None) -> list[dict[str, Any]]:
        stmt = select(Achievement).where(Achievement.group_id == group_id)
        if ach_type and ach_type.strip():
            stmt = stmt.where(Achievement.type == ach_type.strip().upper())
        rows = db.execute(stmt.order_by(Achievement.id.desc())).scalars().all()
        return [_serialize(r) for r in rows]

    @staticmethod
    def export_csv(db: Session, group_id: int) -> str:
        rows = db.execute(
            select(Achievement).where(Achievement.group_id == group_id).order_by(Achievement.id.asc())
        ).scalars().all()
        buf = io.StringIO()
        buf.write("\ufeff")
        writer = csv.writer(buf)
        writer.writerow(["ID", "类型", "成果标题", "DOI/专利号", "作者", "发表载体/期刊", "发表日期"])
        for r in rows:
            writer.writerow(
                sanitize_csv_row(
                    [
                        r.id,
                        r.type,
                        r.title,
                        r.identifier or "",
                        r.authors or "",
                        r.venue or "",
                        r.publish_date.isoformat() if r.publish_date else "",
                    ]
                )
            )
        return buf.getvalue()

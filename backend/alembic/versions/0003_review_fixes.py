"""Review hardening 0003: experiment payload text, progress period uniqueness, file unique folder key & soft-delete, achievement normalized uniques, stock claim idempotency.

Revision ID: 0003_review_fixes
Revises: 0002_v2_hardening
Create Date: 2026-12-23
"""
from __future__ import annotations

import re

from alembic import op
import sqlalchemy as sa

revision = "0003_review_fixes"
down_revision = "0002_v2_hardening"
branch_labels = None
depends_on = None

BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def _norm_identifier(raw: str | None) -> str | None:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip()
    s = re.sub(r"^https?://(?:dx\.)?doi\.org/", "", s, flags=re.I)
    s = re.sub(r"^doi:\s*", "", s, flags=re.I)
    return s.strip().lower()[:128] or None


def _norm_title(raw: str | None) -> str:
    return re.sub(r"\s+", " ", str(raw or "").strip()).lower()[:255]


def upgrade() -> None:
    # 1. Persist experiment data text payload (previously hashed & discarded)
    op.add_column("experiment_data", sa.Column("payload_text", sa.Text(), nullable=True))

    # 2. File object: folder_key=COALESCE(folder_id,0) so NULL folder still participates in unique index
    op.add_column("file_object", sa.Column("folder_key", sa.BigInteger(), nullable=False, server_default="0"))
    op.add_column("file_object", sa.Column("is_deleted", sa.SmallInteger(), nullable=False, server_default="0"))
    bind = op.get_bind()
    meta = sa.MetaData()
    fo_tbl = sa.Table("file_object", meta, autoload_with=bind)
    for row in bind.execute(sa.select(fo_tbl.c.id, fo_tbl.c.group_id, fo_tbl.c.folder_id, fo_tbl.c.file_name)).fetchall():
        bind.execute(
            sa.update(fo_tbl)
            .where(fo_tbl.c.id == row.id)
            .values(folder_key=int(row.folder_id or 0))
        )

    # De-duplicate legacy active filenames before creating the unique index (defensive for dirty DBs)
    seen_keys: set[tuple[int, int, str]] = set()
    for row in bind.execute(
        sa.select(fo_tbl.c.id, fo_tbl.c.group_id, fo_tbl.c.folder_key, fo_tbl.c.file_name).order_by(fo_tbl.c.id.asc())
    ).fetchall():
        key = (int(row.group_id), int(row.folder_key), row.file_name)
        if key in seen_keys:
            new_name = f"{row.file_name[:210]}_dup{row.id}"
            bind.execute(sa.update(fo_tbl).where(fo_tbl.c.id == row.id).values(file_name=new_name))
        else:
            seen_keys.add(key)

    op.create_index(
        "uk_file_group_folder_name",
        "file_object",
        ["group_id", "folder_key", "file_name"],
        unique=True,
    )

    # 3. File version sha256 for metadata consistency
    op.add_column("file_version", sa.Column("sha256", sa.String(64), nullable=True))

    # 4. Progress report: (project_id, author_id, period) uniqueness to prevent duplicate FEFO deductions
    pr_tbl = sa.Table("progress_report", meta, autoload_with=bind)
    seen_periods: set[tuple[int, int, str]] = set()
    for row in bind.execute(
        sa.select(pr_tbl.c.id, pr_tbl.c.project_id, pr_tbl.c.author_id, pr_tbl.c.period).order_by(pr_tbl.c.id.asc())
    ).fetchall():
        key = (int(row.project_id), int(row.author_id), row.period)
        if key in seen_periods:
            new_period = f"{row.period[:20]}_dup{row.id}"[:32]
            bind.execute(sa.update(pr_tbl).where(pr_tbl.c.id == row.id).values(period=new_period))
        else:
            seen_periods.add(key)

    with op.batch_alter_table("progress_report") as batch_op:
        batch_op.create_unique_constraint(
            "uk_progress_project_author_period",
            ["project_id", "author_id", "period"],
        )

    # 5. Achievement normalized unique columns (NULL norm_identifier permits multiple achievements without DOI)
    op.add_column("achievement", sa.Column("norm_identifier", sa.String(128), nullable=True))
    op.add_column("achievement", sa.Column("norm_title", sa.String(255), nullable=True))
    ach_tbl = sa.Table("achievement", meta, autoload_with=bind)
    seen_ids: set[tuple[int, str]] = set()
    seen_titles: set[tuple[int, str]] = set()
    for row in bind.execute(
        sa.select(ach_tbl.c.id, ach_tbl.c.group_id, ach_tbl.c.title, ach_tbl.c.identifier).order_by(ach_tbl.c.id.asc())
    ).fetchall():
        nid = _norm_identifier(row.identifier)
        nt = _norm_title(row.title)
        if nid is not None and (int(row.group_id), nid) in seen_ids:
            nid = None
        elif nid is not None:
            seen_ids.add((int(row.group_id), nid))
        if (int(row.group_id), nt) in seen_titles:
            nt = f"{nt[:230]}#{row.id}"[:255]
        else:
            seen_titles.add((int(row.group_id), nt))
        bind.execute(
            sa.update(ach_tbl)
            .where(ach_tbl.c.id == row.id)
            .values(norm_identifier=nid, norm_title=nt or "untitled")
        )

    op.execute(sa.text("UPDATE achievement SET norm_title = 'untitled' WHERE norm_title IS NULL"))
    if bind.dialect.name != "sqlite":
        op.execute(sa.text("ALTER TABLE achievement MODIFY COLUMN norm_title VARCHAR(255) NOT NULL"))
    else:
        with op.batch_alter_table("achievement") as batch_op:
            batch_op.alter_column("norm_title", existing_type=sa.String(255), nullable=False)

    op.create_index("uk_ach_group_identifier", "achievement", ["group_id", "norm_identifier"], unique=True)
    op.create_index("uk_ach_group_norm_title", "achievement", ["group_id", "norm_title"], unique=True)

    # 6. Stock direct-claim idempotency store
    op.create_table(
        "stock_idempotency",
        sa.Column("id", BIGINT_PK, primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False),
        sa.Column("result_json", sa.Text(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
        sa.UniqueConstraint("group_id", "idempotency_key", name="uk_stock_idem_group_key"),
    )


def downgrade() -> None:
    op.drop_table("stock_idempotency")

    op.drop_index("uk_ach_group_norm_title", table_name="achievement")
    op.drop_index("uk_ach_group_identifier", table_name="achievement")
    with op.batch_alter_table("achievement") as batch_op:
        batch_op.drop_column("norm_title")
        batch_op.drop_column("norm_identifier")

    with op.batch_alter_table("progress_report") as batch_op:
        batch_op.drop_constraint("uk_progress_project_author_period", type_="unique")

    op.drop_column("file_version", "sha256")

    op.drop_index("uk_file_group_folder_name", table_name="file_object")
    with op.batch_alter_table("file_object") as batch_op:
        batch_op.drop_column("is_deleted")
        batch_op.drop_column("folder_key")

    with op.batch_alter_table("experiment_data") as batch_op:
        batch_op.drop_column("payload_text")

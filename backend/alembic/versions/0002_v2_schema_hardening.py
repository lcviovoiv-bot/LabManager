"""V2 schema hardening: file tables, token_version, freeze_released, reversed_amount, budget CHECKs, tenant-scoped unique indexes.

Revision ID: 0002_v2_hardening
Revises: 0001_v1_init
Create Date: 2026-12-23
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0002_v2_hardening"
down_revision = "0001_v1_init"
branch_labels = None
depends_on = None

# Use BIGINT on MySQL 8.0 (matches BIGINT foreign keys, avoids ERROR 3780) and INTEGER on SQLite (AUTOINCREMENT).
BIGINT_PK = sa.BigInteger().with_variant(sa.Integer(), "sqlite")


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name

    # 1. Add missing V2.0 shared file tables: file_folder, file_object, file_version
    op.create_table(
        "file_folder",
        sa.Column("id", BIGINT_PK, primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("parent_id", sa.BigInteger(), nullable=True),
        sa.Column("name", sa.String(128), nullable=False),
        sa.Column("created_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("idx_file_folder_group_parent", "file_folder", ["group_id", "parent_id"])

    op.create_table(
        "file_object",
        sa.Column("id", BIGINT_PK, primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("folder_id", sa.BigInteger(), nullable=True),
        sa.Column("file_name", sa.String(255), nullable=False),
        sa.Column("mime_type", sa.String(128), nullable=True),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("sha256", sa.String(64), nullable=True),
        sa.Column("current_version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("watermark_enabled", sa.SmallInteger(), nullable=False, server_default="1"),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("idx_file_object_group_folder", "file_object", ["group_id", "folder_id"])

    op.create_table(
        "file_version",
        sa.Column("id", BIGINT_PK, primary_key=True, autoincrement=True),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("file_id", sa.BigInteger(), nullable=False),
        sa.Column("version_no", sa.Integer(), nullable=False),
        sa.Column("object_key", sa.String(512), nullable=False),
        sa.Column("size_bytes", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("uploaded_by", sa.BigInteger(), nullable=False),
        sa.Column("created_at", sa.DateTime(), server_default=sa.text("CURRENT_TIMESTAMP"), nullable=False),
    )
    op.create_index("uk_file_version", "file_version", ["file_id", "version_no"], unique=True)

    # 2. Add token_version to sys_user for instant offboarding/kickout invalidation
    op.add_column(
        "sys_user",
        sa.Column("token_version", sa.Integer(), nullable=False, server_default="1"),
    )

    # 3. Track freeze release on purchase_request (fixes P0 double-release bug)
    op.add_column(
        "purchase_request",
        sa.Column("freeze_released", sa.SmallInteger(), nullable=False, server_default="0"),
    )

    # 4. Track cumulative reversed_amount on reimbursement (fixes P0 partial reversal invoice_no reuse)
    op.add_column(
        "reimbursement",
        sa.Column("reversed_amount", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
    )

    # 5. Scope instrument.asset_code and stock_batch.batch_code unique indexes by group_id (P1-9)
    if dialect == "sqlite":
        op.execute(sa.text("DROP INDEX IF EXISTS `instrument_uk_inst_asset_code`"))
        op.execute(sa.text("DROP INDEX IF EXISTS `stock_batch_uk_batch_code`"))
    else:
        op.drop_index("uk_inst_asset_code", table_name="instrument")
        op.drop_index("uk_batch_code", table_name="stock_batch")

    op.create_index("uk_group_inst_asset_code", "instrument", ["group_id", "asset_code"], unique=True)
    op.create_index("uk_group_batch_code", "stock_batch", ["group_id", "batch_code"], unique=True)

    # 6. Add non-negative and total-budget CHECK constraints on budget_item (MySQL 8.0.16+ enforces CHECK)
    if dialect != "sqlite":
        op.execute(
            sa.text(
                "ALTER TABLE budget_item "
                "ADD CONSTRAINT chk_budget_non_negative "
                "CHECK (budget_amount >= 0 AND frozen_amount >= 0 AND used_amount >= 0 "
                "AND frozen_amount + used_amount <= budget_amount)"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    if dialect != "sqlite":
        op.execute(sa.text("ALTER TABLE budget_item DROP CHECK chk_budget_non_negative"))

    op.drop_index("uk_group_batch_code", table_name="stock_batch")
    op.drop_index("uk_group_inst_asset_code", table_name="instrument")
    if dialect == "sqlite":
        op.execute(sa.text("CREATE UNIQUE INDEX IF NOT EXISTS `instrument_uk_inst_asset_code` ON `instrument` (asset_code)"))
        op.execute(sa.text("CREATE UNIQUE INDEX IF NOT EXISTS `stock_batch_uk_batch_code` ON `stock_batch` (batch_code)"))
    else:
        op.create_index("uk_inst_asset_code", "instrument", ["asset_code"], unique=True)
        op.create_index("uk_batch_code", "stock_batch", ["batch_code"], unique=True)

    op.drop_column("reimbursement", "reversed_amount")
    op.drop_column("purchase_request", "freeze_released")
    op.drop_column("sys_user", "token_version")
    op.drop_table("file_version")
    op.drop_table("file_object")
    op.drop_table("file_folder")

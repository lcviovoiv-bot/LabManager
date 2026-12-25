"""S3 release hardening 0005: include CANCELLED in reimbursement active invoice uniqueness (MySQL + SQLite).

Revision ID: 0005_s3_reimb_cancel_flag
Revises: 0004_p0_hardening
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0005_s3_reimb_cancel_flag"
down_revision = "0004_p0_hardening"
branch_labels = None
depends_on = None


def upgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "mysql":
        op.execute(
            sa.text(
                "ALTER TABLE reimbursement MODIFY COLUMN active_flag TINYINT "
                "GENERATED ALWAYS AS (IF(status IN ('REJECTED', 'REVERSED', 'CANCELLED'), NULL, 1)) STORED "
                "COMMENT '仅有效/在途单参与唯一防重'"
            )
        )
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text("DROP INDEX IF EXISTS `reimbursement_uk_active_invoice_no`"))
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS `reimbursement_uk_active_invoice_no` "
                "ON `reimbursement` (`invoice_no`) "
                "WHERE status NOT IN ('REJECTED', 'REVERSED', 'CANCELLED')"
            )
        )


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "mysql":
        op.execute(
            sa.text(
                "ALTER TABLE reimbursement MODIFY COLUMN active_flag TINYINT "
                "GENERATED ALWAYS AS (IF(status IN ('REJECTED', 'REVERSED'), NULL, 1)) STORED "
                "COMMENT '仅有效/在途单参与唯一防重'"
            )
        )
    elif bind.dialect.name == "sqlite":
        op.execute(sa.text("DROP INDEX IF EXISTS `reimbursement_uk_active_invoice_no`"))
        op.execute(
            sa.text(
                "CREATE UNIQUE INDEX IF NOT EXISTS `reimbursement_uk_active_invoice_no` "
                "ON `reimbursement` (`invoice_no`, `active_flag`)"
            )
        )

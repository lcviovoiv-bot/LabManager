"""S3 release hardening 0005: include CANCELLED in reimbursement.active_flag generated column on MySQL.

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

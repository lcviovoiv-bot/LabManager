"""P0 hardening 0004: add frozen_remaining to purchase_request for partial release & reversal refill.

Revision ID: 0004_p0_hardening
Revises: 0003_review_fixes
Create Date: 2026-12-25
"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa

revision = "0004_p0_hardening"
down_revision = "0003_review_fixes"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "purchase_request",
        sa.Column("frozen_remaining", sa.Numeric(14, 2), nullable=False, server_default="0.00"),
    )
    op.execute(
        sa.text(
            "UPDATE purchase_request "
            "SET frozen_remaining = estimated_amount "
            "WHERE status IN ('APPROVED', 'ORDERED', 'ARRIVED', 'ACCEPTED') AND freeze_released = 0"
        )
    )


def downgrade() -> None:
    with op.batch_alter_table("purchase_request") as batch_op:
        batch_op.drop_column("frozen_remaining")

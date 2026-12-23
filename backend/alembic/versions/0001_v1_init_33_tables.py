"""V1 initial schema covering all 33 core tables.

Revision ID: 0001_v1_init
Revises:
Create Date: 2026-12-23
"""
from __future__ import annotations

import re
from pathlib import Path

from alembic import op
import sqlalchemy as sa

revision = "0001_v1_init"
down_revision = None
branch_labels = None
depends_on = None


def _locate_v1_sql() -> Path:
    candidates = [
        Path(__file__).resolve().parents[3] / "db" / "migrations" / "V1__init_schema.sql",
        Path("/app/db/migrations/V1__init_schema.sql"),
    ]
    for path in candidates:
        if path.exists():
            return path
    raise FileNotFoundError("Cannot locate db/migrations/V1__init_schema.sql")


def _split_sql_statements(raw_sql: str) -> list[str]:
    cleaned_lines = []
    for line in raw_sql.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("--"):
            continue
        cleaned_lines.append(line)
    joined = "\n".join(cleaned_lines)
    stmts = []
    for part in joined.split(";"):
        stmt = part.strip()
        if not stmt:
            continue
        upper = stmt.upper()
        if upper.startswith("SET NAMES") or upper.startswith("SET FOREIGN_KEY_CHECKS"):
            continue
        stmts.append(stmt)
    return stmts


def _mysql_create_to_sqlite(stmt: str) -> list[str]:
    """Translate a MySQL CREATE TABLE DDL statement into valid SQLite DDL + indexes."""
    last_paren = stmt.rfind(")")
    if last_paren == -1:
        return [stmt]
    body_prefix = stmt[: last_paren + 1]

    m_tbl = re.match(r"CREATE\s+TABLE\s+(?:IF\s+NOT\s+EXISTS\s+)?`?(\w+)`?\s*\(", body_prefix, re.I)
    if not m_tbl:
        return [body_prefix]
    table_name = m_tbl.group(1)

    inner = body_prefix[m_tbl.end() : -1]
    raw_lines = [line.strip().rstrip(",") for line in inner.splitlines() if line.strip()]

    col_defs: list[str] = []
    extra_indexes: list[str] = []
    has_auto_pk = False

    for line in raw_lines:
        line_clean = re.sub(r"\bCOMMENT\s+'(?:[^'\\]|\\.)*'", "", line, flags=re.I).strip()
        m_uk = re.match(r"^UNIQUE\s+(?:KEY|INDEX)\s+`?(\w+)`?\s*\((.+)\)$", line_clean, re.I)
        if m_uk:
            idx_name, cols = m_uk.group(1), m_uk.group(2)
            extra_indexes.append(
                f"CREATE UNIQUE INDEX IF NOT EXISTS `{table_name}_{idx_name}` ON `{table_name}` ({cols})"
            )
            continue
        m_k = re.match(r"^(?:KEY|INDEX)\s+`?(\w+)`?\s*\((.+)\)$", line_clean, re.I)
        if m_k:
            idx_name, cols = m_k.group(1), m_k.group(2)
            extra_indexes.append(
                f"CREATE INDEX IF NOT EXISTS `{table_name}_{idx_name}` ON `{table_name}` ({cols})"
            )
            continue

        if has_auto_pk and re.match(r"^PRIMARY\s+KEY\s*\(\s*`?id`?\s*\)$", line_clean, re.I):
            continue

        if re.search(r"\bAUTO_INCREMENT\b", line_clean, re.I):
            has_auto_pk = True
            line_clean = re.sub(
                r"\b(?:BIG)?INT(?:\(\d+\))?\s+(?:UNSIGNED\s+)?(?:NOT\s+NULL\s+)?AUTO_INCREMENT(?:\s+PRIMARY\s+KEY)?\b",
                "INTEGER PRIMARY KEY AUTOINCREMENT",
                line_clean,
                flags=re.I,
            )

        line_clean = re.sub(r"\bON\s+UPDATE\s+CURRENT_TIMESTAMP(?:\(\d+\))?\b", "", line_clean, flags=re.I)
        line_clean = re.sub(r"\bUNSIGNED\b", "", line_clean, flags=re.I)
        line_clean = re.sub(r"\bTINYINT\(\d+\)\b", "INTEGER", line_clean, flags=re.I)
        line_clean = re.sub(r"\bJSON\b", "TEXT", line_clean, flags=re.I)
        line_clean = re.sub(
            r"\bGENERATED\s+ALWAYS\s+AS\s*\((.+?)\)\s+STORED\b",
            lambda m: "GENERATED ALWAYS AS (" + re.sub(r"(?i)\bIF\s*\(", "IIF(", m.group(1)) + ") VIRTUAL",
            line_clean,
            flags=re.I,
        )
        line_clean = re.sub(
            r"DEFAULT\s+CURRENT_TIMESTAMP\(\d+\)",
            "DEFAULT CURRENT_TIMESTAMP",
            line_clean,
            flags=re.I,
        )
        col_defs.append(line_clean)

    create_sql = f"CREATE TABLE IF NOT EXISTS `{table_name}` (\n  " + ",\n  ".join(col_defs) + "\n)"
    return [create_sql, *extra_indexes]


def upgrade() -> None:
    bind = op.get_bind()
    dialect = bind.dialect.name
    raw_sql = _locate_v1_sql().read_text(encoding="utf-8")
    statements = _split_sql_statements(raw_sql)

    for stmt in statements:
        if dialect == "sqlite":
            for sqlite_stmt in _mysql_create_to_sqlite(stmt):
                op.execute(sa.text(sqlite_stmt))
        else:
            op.execute(sa.text(stmt))


def downgrade() -> None:
    tables = [
        "approval_task",
        "approval_instance",
        "approval_flow",
        "achievement",
        "stock_usage",
        "stock_batch",
        "material",
        "reservation",
        "instrument",
        "reimbursement",
        "purchase_quote",
        "purchase_request",
        "budget_ledger",
        "budget_item",
        "fund",
        "project_handover",
        "progress_report",
        "experiment_data",
        "experiment_step",
        "project",
        "leave_request",
        "student_profile",
        "notice",
        "notification",
        "sys_outbox_task",
        "sys_audit_log",
        "sys_license",
        "sys_group_member",
        "sys_role_permission",
        "sys_permission",
        "sys_role",
        "sys_user",
        "sys_group",
    ]
    for tbl in tables:
        op.execute(sa.text(f"DROP TABLE IF EXISTS `{tbl}`"))

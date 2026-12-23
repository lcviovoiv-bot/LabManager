from __future__ import annotations

from sqlalchemy import inspect

from app.core.database import get_engine

EXPECTED_V1_33_TABLES = {
    "sys_group",
    "sys_user",
    "sys_role",
    "sys_permission",
    "sys_role_permission",
    "sys_group_member",
    "sys_license",
    "sys_audit_log",
    "sys_outbox_task",
    "notification",
    "notice",
    "student_profile",
    "leave_request",
    "project",
    "experiment_step",
    "experiment_data",
    "progress_report",
    "project_handover",
    "fund",
    "budget_item",
    "budget_ledger",
    "purchase_request",
    "purchase_quote",
    "reimbursement",
    "instrument",
    "reservation",
    "material",
    "stock_batch",
    "stock_usage",
    "achievement",
    "approval_flow",
    "approval_instance",
    "approval_task",
}

EXPECTED_V2_TABLES = {"file_folder", "file_object", "file_version"}


def test_alembic_creates_all_36_tables_and_hardened_columns(test_env):
    insp = inspect(get_engine())
    tables = set(insp.get_table_names())

    missing_v1 = EXPECTED_V1_33_TABLES - tables
    missing_v2 = EXPECTED_V2_TABLES - tables
    assert not missing_v1, f"Missing V1 tables: {missing_v1}"
    assert not missing_v2, f"Missing V2 tables: {missing_v2}"

    user_cols = {c["name"] for c in insp.get_columns("sys_user")}
    assert "token_version" in user_cols

    pr_cols = {c["name"] for c in insp.get_columns("purchase_request")}
    assert "freeze_released" in pr_cols

    reimb_cols = {c["name"] for c in insp.get_columns("reimbursement")}
    assert "reversed_amount" in reimb_cols

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import BigInteger, Date, DateTime, ForeignKey, Integer, Numeric, SmallInteger, String, func
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base

BIGINT_PK = BigInteger().with_variant(Integer(), "sqlite")


class Fund(Base):
    __tablename__ = "fund"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fund_code: Mapped[str] = mapped_column(String(64), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    source_type: Mapped[str] = mapped_column(String(32), nullable=False)
    total_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    owner_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class BudgetItem(Base):
    __tablename__ = "budget_item"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    fund_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("fund.id"), nullable=False)
    category: Mapped[str] = mapped_column(String(64), nullable=False)
    budget_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    frozen_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    used_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class BudgetLedger(Base):
    __tablename__ = "budget_ledger"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    budget_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("budget_item.id"), nullable=False)
    biz_type: Mapped[str] = mapped_column(String(32), nullable=False)  # FREEZE / UNFREEZE / CONSUME / REVERSAL
    ref_type: Mapped[str] = mapped_column(String(32), nullable=False)  # PURCHASE / REIMBURSEMENT
    ref_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    balance_after: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    remark: Mapped[str | None] = mapped_column(String(255), nullable=True)
    operator_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class PurchaseRequest(Base):
    __tablename__ = "purchase_request"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    project_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    budget_item_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    applicant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    purchase_type: Mapped[str] = mapped_column(String(32), nullable=False)
    estimated_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    actual_amount: Mapped[Decimal | None] = mapped_column(Numeric(14, 2), nullable=True)
    supplier_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    freeze_released: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)
    frozen_remaining: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)


class PurchaseQuote(Base):
    __tablename__ = "purchase_quote"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    purchase_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("purchase_request.id"), nullable=False)
    supplier_name: Mapped[str] = mapped_column(String(255), nullable=False)
    quote_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    file_object_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    is_selected: Mapped[int] = mapped_column(SmallInteger, default=0, nullable=False)


class Reimbursement(Base):
    __tablename__ = "reimbursement"

    id: Mapped[int] = mapped_column(BIGINT_PK, primary_key=True, autoincrement=True)
    group_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    budget_item_id: Mapped[int] = mapped_column(BigInteger, ForeignKey("budget_item.id"), nullable=False)
    purchase_id: Mapped[int | None] = mapped_column(BigInteger, nullable=True)
    applicant_id: Mapped[int] = mapped_column(BigInteger, nullable=False)
    invoice_no: Mapped[str] = mapped_column(String(64), nullable=False)
    invoice_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    seller_name: Mapped[str | None] = mapped_column(String(255), nullable=True)
    source_channel: Mapped[str] = mapped_column(String(16), default="EINVOICE", nullable=False)
    amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), nullable=False)
    reversed_amount: Mapped[Decimal] = mapped_column(Numeric(14, 2), default=Decimal("0.00"), nullable=False)
    status: Mapped[str] = mapped_column(String(24), default="PENDING", nullable=False)
    file_object_key: Mapped[str | None] = mapped_column(String(255), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, server_default=func.now(), nullable=False)

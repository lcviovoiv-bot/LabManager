from __future__ import annotations

from typing import Any

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.ext import Instrument
from app.models.finance import Fund, PurchaseRequest, Reimbursement
from app.models.lab import Material, Project, Reservation, StockUsage


class OffboardService:
    """成员离组清退 4 项强制 Checklist（V2.0 第 4.4 & 7.4 节）：
    1. 负责的在研课题已交接或结题（无 INITIATED / ACTIVE / PAUSED 课题）；
    2. 无未完结的报销单（PENDING）或在途采购单（PENDING/APPROVED/ORDERED/ARRIVED）；
    3. 无未归还或已预约的仪器（PENDING / CONFIRMED）；
    4. 无未核销的管控危化品差异记录（hazard_level >= 2 且 PENDING_RECONCILE）。
    """

    @staticmethod
    def evaluate_checklist(db: Session, group_id: int, member_user_id: int) -> dict[str, Any]:
        active_projects = db.execute(
            select(func.count(Project.id)).where(
                Project.group_id == group_id,
                Project.owner_id == member_user_id,
                Project.status.in_(("INITIATED", "ACTIVE", "PAUSED")),
            )
        ).scalar_one()

        pending_reimbs = db.execute(
            select(func.count(Reimbursement.id)).where(
                Reimbursement.group_id == group_id,
                Reimbursement.applicant_id == member_user_id,
                Reimbursement.status.in_(("PENDING", "APPROVED")),
            )
        ).scalar_one()

        pending_purchases = db.execute(
            select(func.count(PurchaseRequest.id)).where(
                PurchaseRequest.group_id == group_id,
                PurchaseRequest.applicant_id == member_user_id,
                PurchaseRequest.status.in_(("PENDING", "APPROVED", "ORDERED", "ARRIVED")),
            )
        ).scalar_one()

        active_reservations = db.execute(
            select(func.count(Reservation.id)).where(
                Reservation.group_id == group_id,
                Reservation.user_id == member_user_id,
                Reservation.status.in_(("PENDING", "CONFIRMED")),
            )
        ).scalar_one()

        # Check both PENDING_RECONCILE discrepancies and PENDING_APPROVAL controlled reagent claims
        pending_hazardous = db.execute(
            select(func.count(StockUsage.id))
            .where(
                StockUsage.group_id == group_id,
                StockUsage.operator_id == member_user_id,
                StockUsage.usage_status.in_(("PENDING_RECONCILE", "PENDING_APPROVAL")),
            )
        ).scalar_one()

        managed_instruments = db.execute(
            select(func.count(Instrument.id)).where(
                Instrument.group_id == group_id,
                Instrument.manager_id == member_user_id,
                Instrument.status != "DISABLED",
            )
        ).scalar_one()

        owned_funds = db.execute(
            select(func.count(Fund.id)).where(
                Fund.group_id == group_id,
                Fund.owner_id == member_user_id,
            )
        ).scalar_one()

        items = [
            {
                "key": "activeProjects",
                "label": "在研课题交接",
                "blockingCount": int(active_projects),
                "passed": active_projects == 0,
            },
            {
                "key": "pendingFinance",
                "label": "在途报销/采购清零",
                "blockingCount": int(pending_reimbs + pending_purchases),
                "passed": (pending_reimbs + pending_purchases) == 0,
            },
            {
                "key": "activeReservations",
                "label": "仪器预约归还清零",
                "blockingCount": int(active_reservations),
                "passed": active_reservations == 0,
            },
            {
                "key": "pendingHazardous",
                "label": "库存领用差异盘点核销清零",
                "blockingCount": int(pending_hazardous),
                "passed": pending_hazardous == 0,
            },
            {
                "key": "managedAssets",
                "label": "名下在用仪器与经费责任人移交",
                "blockingCount": int(managed_instruments + owned_funds),
                "passed": (managed_instruments + owned_funds) == 0,
            },
        ]
        can_offboard = all(it["passed"] for it in items)
        return {
            "groupId": group_id,
            "userId": member_user_id,
            "canOffboard": can_offboard,
            "unhandedProjects": int(active_projects),
            "pendingReimbursementsOrPurchases": int(pending_reimbs + pending_purchases),
            "activeInstrumentReservations": int(active_reservations),
            "unreconciledHazardousClaims": int(pending_hazardous),
            "managedInstruments": int(managed_instruments),
            "ownedFunds": int(owned_funds),
            "items": items,
        }

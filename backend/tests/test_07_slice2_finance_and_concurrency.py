from __future__ import annotations

import io
import zipfile
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal

from sqlalchemy import select

from app.core.database import get_session_factory
from app.core.exceptions import AppError
from app.models.finance import BudgetItem, BudgetLedger, PurchaseRequest, Reimbursement
from app.services.budget_service import BudgetService, compute_available, q2
from app.services.finance_service import FinanceService
from tests.conftest import install_active_license, login_as


def _make_sample_ofd(invoice_no: str, amount: str, issue_date: str, seller: str) -> bytes:
    buf = io.BytesIO()
    xml = (
        f"<Invoice>"
        f"<InvoiceNo>{invoice_no}</InvoiceNo>"
        f"<TaxInclusiveTotalAmount>{amount}</TaxInclusiveTotalAmount>"
        f"<IssueDate>{issue_date}</IssueDate>"
        f"<SellerName>{seller}</SellerName>"
        f"</Invoice>"
    )
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
        zf.writestr("Doc_0/Attachs/original_invoice.xml", xml.encode("utf-8"))
    return buf.getvalue()


def _setup_fund_and_budget(client, pi_headers, total: float = 10000.0, item_budget: float = 5000.0) -> tuple[int, int]:
    r_fund = client.post(
        "/api/v1/funds",
        json={
            "fundCode": "NSFC-2026-001",
            "name": "国家自然科学基金面上项目",
            "sourceType": "VERTICAL",
            "totalAmount": total,
        },
        headers=pi_headers,
    )
    assert r_fund.status_code == 200, r_fund.text
    fund_id = r_fund.json()["data"]["id"]

    r_bi = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund_id, "category": "材料费", "budgetAmount": item_budget},
        headers=pi_headers,
    )
    assert r_bi.status_code == 200, r_bi.text
    return fund_id, r_bi.json()["data"]["id"]


def test_slice2_e2e_ofd_reimbursement_anti_self_approval_and_shadow_export(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]
    pi_headers = {"Authorization": f"Bearer {pi_tok}", "X-Group-Id": str(g1)}
    stu_headers = {"Authorization": f"Bearer {stu_tok}", "X-Group-Id": str(g1)}

    fund_id, bi_id = _setup_fund_and_budget(client, pi_headers, total=10000.0, item_budget=5000.0)

    # Budget allocation cannot exceed fund total
    over_alloc = client.post(
        "/api/v1/budget-items",
        json={"fundId": fund_id, "category": "测试费", "budgetAmount": 6000.0},
        headers=pi_headers,
    )
    assert over_alloc.status_code == 400

    # 1. Student uploads OFD e-invoice to parse-voucher
    ofd_bytes = _make_sample_ofd("26110000000088880001", "1250.50", "2026-12-20", "国药集团化学试剂有限公司")
    r_parse = client.post(
        "/api/v1/reimbursements/parse-voucher",
        files={"file": ("invoice.ofd", ofd_bytes, "application/octet-stream")},
        headers=stu_headers,
    )
    assert r_parse.status_code == 200, r_parse.text
    parsed = r_parse.json()["data"]
    assert parsed["invoiceNo"] == "26110000000088880001"
    assert parsed["amount"] == 1250.50
    assert parsed["duplicateWarning"] is False

    # 2. Student submits reimbursement
    r_sub = client.post(
        "/api/v1/reimbursements",
        json={
            "budgetItemId": bi_id,
            "invoiceNo": parsed["invoiceNo"],
            "invoiceDate": parsed["date"],
            "sellerName": parsed["sellerName"],
            "sourceChannel": "EINVOICE",
            "amount": parsed["amount"],
        },
        headers=stu_headers,
    )
    assert r_sub.status_code == 200, r_sub.text
    reimb_id = r_sub.json()["data"]["id"]

    # Parsing same invoice again now flags duplicateWarning=True
    r_parse2 = client.post(
        "/api/v1/reimbursements/parse-voucher",
        files={"file": ("invoice.ofd", ofd_bytes, "application/octet-stream")},
        headers=stu_headers,
    )
    assert r_parse2.json()["data"]["duplicateWarning"] is True

    # 3. PI submits own reimbursement and attempts self-approval -> blocked (40301)
    r_pi_sub = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "26110000000088880002", "amount": 100.0},
        headers=pi_headers,
    )
    assert r_pi_sub.status_code == 200
    self_approve = client.post(
        f"/api/v1/reimbursements/{r_pi_sub.json()['data']['id']}/approve",
        headers=pi_headers,
    )
    assert self_approve.status_code == 403
    assert self_approve.json()["code"] == 40301

    # 4. PI approves student's reimbursement -> deducts used_amount & records CONSUME ledger
    r_app = client.post(f"/api/v1/reimbursements/{reimb_id}/approve", headers=pi_headers)
    assert r_app.status_code == 200, r_app.text
    assert r_app.json()["data"]["status"] == "APPROVED"

    budgets = client.get("/api/v1/budget-items", headers=pi_headers).json()["data"]
    assert budgets[0]["usedAmount"] == 1250.50
    assert budgets[0]["availableAmount"] == 3749.50

    ledger = client.get(f"/api/v1/budget-items/{bi_id}/ledger", headers=pi_headers).json()["data"]
    assert len(ledger) == 1
    assert ledger[0]["bizType"] == "CONSUME"
    assert ledger[0]["balanceAfter"] == 3749.50

    # 5. Mark paid by school + Shadow Ledger CSV export + School reconcile match
    r_paid = client.post(f"/api/v1/reimbursements/{reimb_id}/mark-paid", headers=pi_headers)
    assert r_paid.status_code == 200
    assert r_paid.json()["data"]["status"] == "PAID_BY_SCHOOL"

    r_csv = client.get("/api/v1/reimbursements/reconcile-export", headers=pi_headers)
    assert r_csv.status_code == 200
    assert "text/csv" in r_csv.headers["content-type"]
    csv_text = r_csv.content.decode("utf-8-sig")
    assert "26110000000088880001" in csv_text
    assert "1250.50" in csv_text

    r_match = client.post(
        "/api/v1/reimbursements/reconcile-match",
        json={
            "schoolRecords": [
                {"invoiceNo": "26110000000088880001", "amount": 1250.50, "date": "2026-12-21", "ref": "FIN-001"}
            ]
        },
        headers=pi_headers,
    )
    assert r_match.status_code == 200
    assert len(r_match.json()["data"]["matched"]) == 1


def test_slice2_purchase_freeze_release_and_no_double_release(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    stu_id = test_env["ids"]["member_alpha_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]
    pi_headers = {"Authorization": f"Bearer {pi_tok}", "X-Group-Id": str(g1)}
    stu_headers = {"Authorization": f"Bearer {stu_tok}", "X-Group-Id": str(g1)}

    _fund_id, bi_id = _setup_fund_and_budget(client, pi_headers, total=10000.0, item_budget=5000.0)

    # Create an approved purchase request and freeze 1000.00
    session_factory = get_session_factory()
    with session_factory() as db:
        pr = PurchaseRequest(
            group_id=g1,
            budget_item_id=bi_id,
            applicant_id=stu_id,
            purchase_type="REAGENT",
            estimated_amount=Decimal("1000.00"),
            status="APPROVED",
            freeze_released=0,
        )
        db.add(pr)
        db.commit()
        db.refresh(pr)
        pr_id = pr.id

    r_frz = client.post(
        f"/api/v1/budget-items/{bi_id}/freeze",
        json={"amount": 1000.0, "refType": "PURCHASE", "refId": pr_id},
        headers=pi_headers,
    )
    assert r_frz.status_code == 200
    assert r_frz.json()["data"]["frozenAmount"] == 1000.0

    # Also freeze a second unrelated purchase of 500.00 so frozen_amount=1500.00
    r_frz2 = client.post(
        f"/api/v1/budget-items/{bi_id}/freeze",
        json={"amount": 500.0, "refType": "PURCHASE", "refId": 999},
        headers=pi_headers,
    )
    assert r_frz2.status_code == 200
    assert r_frz2.json()["data"]["frozenAmount"] == 1500.0

    # First reimbursement linked to pr_id (actual 950.00) -> releases 1000.00 freeze + consumes 950.00
    r1 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pr_id, "invoiceNo": "INV-PR-001", "amount": 950.0},
        headers=stu_headers,
    )
    assert r1.status_code == 200
    app1 = client.post(f"/api/v1/reimbursements/{r1.json()['data']['id']}/approve", headers=pi_headers)
    assert app1.status_code == 200

    # Second reimbursement mistakenly linked to the SAME pr_id (50.00) -> must NOT double-release freeze!
    r2 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "purchaseId": pr_id, "invoiceNo": "INV-PR-002", "amount": 50.0},
        headers=stu_headers,
    )
    assert r2.status_code == 200
    app2 = client.post(f"/api/v1/reimbursements/{r2.json()['data']['id']}/approve", headers=pi_headers)
    assert app2.status_code == 200

    bi = client.get("/api/v1/budget-items", headers=pi_headers).json()["data"][0]
    assert bi["frozenAmount"] == 500.0  # Unrelated 500.00 freeze remained untouched!
    assert bi["usedAmount"] == 1000.0
    assert bi["availableAmount"] == 3500.0


def test_slice2_partial_and_full_reversal_protects_invoice_no_and_reject_frees_it(test_env):
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]

    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    stu_tok = login_as(client, "stu_alpha", "StuAlpha#2026!")["accessToken"]
    pi_headers = {"Authorization": f"Bearer {pi_tok}", "X-Group-Id": str(g1)}
    stu_headers = {"Authorization": f"Bearer {stu_tok}", "X-Group-Id": str(g1)}

    _fund_id, bi_id = _setup_fund_and_budget(client, pi_headers, total=10000.0, item_budget=5000.0)

    # Submit + approve 1000.00
    r_sub = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "INV-REV-1000", "amount": 1000.0},
        headers=stu_headers,
    )
    reimb_id = r_sub.json()["data"]["id"]
    assert client.post(f"/api/v1/reimbursements/{reimb_id}/approve", headers=pi_headers).status_code == 200

    # Partial reversal of 400.00 -> status stays APPROVED, invoice_no stays locked!
    r_part = client.post(
        f"/api/v1/reimbursements/{reimb_id}/reverse",
        json={"reverseAmount": 400.0, "reason": "财务核减 400 元"},
        headers=pi_headers,
    )
    assert r_part.status_code == 200, r_part.text
    assert r_part.json()["data"]["status"] == "APPROVED"
    assert r_part.json()["data"]["reversedAmount"] == 400.0
    assert r_part.json()["data"]["netAmount"] == 600.0

    # Attempt to reuse invoice_no after partial reversal -> MUST BE BLOCKED (40901)
    dup_after_partial = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "INV-REV-1000", "amount": 600.0},
        headers=stu_headers,
    )
    assert dup_after_partial.status_code == 409
    assert dup_after_partial.json()["code"] == 40901

    # Attempt to over-reverse 700.00 (> remaining 600.00) -> blocked (40001)
    over_rev = client.post(
        f"/api/v1/reimbursements/{reimb_id}/reverse",
        json={"reverseAmount": 700.0, "reason": "超额冲正测试"},
        headers=pi_headers,
    )
    assert over_rev.status_code == 400

    # Reverse remaining 600.00 -> status becomes REVERSED, used_amount back to 0.00, invoice_no freed!
    r_full = client.post(
        f"/api/v1/reimbursements/{reimb_id}/reverse",
        json={"reverseAmount": 600.0, "reason": "剩余全额退单"},
        headers=pi_headers,
    )
    assert r_full.status_code == 200
    assert r_full.json()["data"]["status"] == "REVERSED"
    assert r_full.json()["data"]["reversedAmount"] == 1000.0

    bi = client.get("/api/v1/budget-items", headers=pi_headers).json()["data"][0]
    assert bi["usedAmount"] == 0.0
    assert bi["availableAmount"] == 5000.0

    # Resubmitting same invoice_no after full reversal succeeds
    resub = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "INV-REV-1000", "amount": 800.0},
        headers=stu_headers,
    )
    assert resub.status_code == 200

    # Rejecting it also frees invoice_no for resubmission
    rej = client.post(
        f"/api/v1/reimbursements/{resub.json()['data']['id']}/reject",
        json={"reason": "凭证模糊"},
        headers=pi_headers,
    )
    assert rej.status_code == 200
    assert rej.json()["data"]["status"] == "REJECTED"

    resub2 = client.post(
        "/api/v1/reimbursements",
        json={"budgetItemId": bi_id, "invoiceNo": "INV-REV-1000", "amount": 800.0},
        headers=stu_headers,
    )
    assert resub2.status_code == 200


def test_concurrency_budget_optimistic_lock_never_overspends(test_env):
    """高危并发测试 #1：10 线程并发冻结 300 元（总额 1000 元），验证绝不超支、不死锁且流水严格一致。"""
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    pi_id = test_env["ids"]["pi_alpha_id"]
    pi_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    pi_headers = {"Authorization": f"Bearer {pi_tok}", "X-Group-Id": str(g1)}

    _fund_id, bi_id = _setup_fund_and_budget(client, pi_headers, total=1000.0, item_budget=1000.0)
    session_factory = get_session_factory()

    def _worker(idx: int) -> str:
        with session_factory() as db:
            try:
                BudgetService.freeze(
                    db=db,
                    group_id=g1,
                    budget_item_id=bi_id,
                    amount=Decimal("300.00"),
                    ref_type="PURCHASE",
                    ref_id=1000 + idx,
                    operator_id=pi_id,
                    remark=f"并发冻结 #{idx}",
                )
                db.commit()
                return "OK"
            except AppError as exc:
                db.rollback()
                return f"ERR:{exc.code}"

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(_worker, range(10)))

    success_count = results.count("OK")
    assert 1 <= success_count <= 3, f"Unexpected success count: {results}"
    assert all(r == "OK" or r in ("ERR:40902", "ERR:40901") for r in results), results

    with session_factory() as db:
        item = db.get(BudgetItem, bi_id)
        assert item is not None
        avail = compute_available(item)
        assert avail >= Decimal("0.00"), f"Budget overspent! available={avail}"
        assert q2(item.frozen_amount) == q2(Decimal("300.00") * success_count)

        ledgers = db.execute(
            select(BudgetLedger).where(BudgetLedger.budget_item_id == bi_id)
        ).scalars().all()
        assert len(ledgers) == success_count
        assert sum(q2(l.amount) for l in ledgers) == q2(item.frozen_amount)


def test_concurrency_duplicate_invoice_global_dedup(test_env):
    """高危并发测试 #2：8 线程跨课题组同时提交同一发票号，验证实例内仅允许 1 笔成功，其余友好返回 40901。"""
    install_active_license(test_env)
    client = test_env["client"]
    g1 = test_env["ids"]["g1_id"]
    g2 = test_env["ids"]["g2_id"]
    stu1_id = test_env["ids"]["member_alpha_id"]
    pi2_id = test_env["ids"]["pi_beta_id"]

    pi1_tok = login_as(client, "pi_alpha", "PiAlpha#2026!")["accessToken"]
    pi2_tok = login_as(client, "pi_beta", "PiBeta#2026!")["accessToken"]
    _, bi1_id = _setup_fund_and_budget(
        client, {"Authorization": f"Bearer {pi1_tok}", "X-Group-Id": str(g1)}, total=5000.0, item_budget=5000.0
    )
    _, bi2_id = _setup_fund_and_budget(
        client, {"Authorization": f"Bearer {pi2_tok}", "X-Group-Id": str(g2)}, total=5000.0, item_budget=5000.0
    )

    session_factory = get_session_factory()
    shared_invoice = "26119999888877776666"

    def _submit_worker(idx: int) -> str:
        use_g2 = idx % 2 == 1
        with session_factory() as db:
            try:
                FinanceService.submit_reimbursement(
                    db=db,
                    group_id=g2 if use_g2 else g1,
                    applicant_id=pi2_id if use_g2 else stu1_id,
                    budget_item_id=bi2_id if use_g2 else bi1_id,
                    invoice_no=shared_invoice,
                    amount=Decimal("200.00"),
                )
                return "OK"
            except AppError as exc:
                return f"ERR:{exc.code}"

    with ThreadPoolExecutor(max_workers=8) as pool:
        results = list(pool.map(_submit_worker, range(8)))

    assert results.count("OK") == 1, f"Expected exactly 1 success, got: {results}"
    assert results.count("ERR:40901") == 7, f"Expected 7 duplicate 40901 errors, got: {results}"

    with session_factory() as db:
        rows = db.execute(
            select(Reimbursement).where(Reimbursement.invoice_no == shared_invoice)
        ).scalars().all()
        assert len(rows) == 1

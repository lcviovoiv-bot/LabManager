from __future__ import annotations

import io
import zipfile

from app.utils.cas_validator import is_valid_cas
from app.utils.invoice_parser import parse_invoice_ofd_bytes
from app.utils.label_generator import render_batch_label_svg
from app.utils.reconcile_matcher import match_shadow_vs_school


def test_cas_validator_boundaries():
    assert is_valid_cas("7732-18-5") is True
    assert is_valid_cas("67-64-1") is True
    assert is_valid_cas("7732-18-6") is False


def test_ofd_invoice_parser():
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as zf:
        zf.writestr(
            "Doc_0/Attachs/original_invoice.xml",
            """<eInvoice>
                <InvoiceNo>24112000000012345678</InvoiceNo>
                <IssueDate>2026-05-12</IssueDate>
                <TaxInclusiveTotalAmount>1280.50</TaxInclusiveTotalAmount>
                <SellerName>上海麦克林生化科技有限公司</SellerName>
            </eInvoice>""",
        )
    res = parse_invoice_ofd_bytes(buf.getvalue())
    assert res["invoiceNo"] == "24112000000012345678"
    assert float(res["amount"]) == 1280.50


def test_batch_label_svg_generation():
    svg = render_batch_label_svg(
        batch_code="B202605-01",
        material_name="丙酮 (AR)",
        cas_no="67-64-1",
        expire_date="2027-05-01",
        location="A-02-03",
        hazard_level=2,
    )
    assert "<svg" in svg
    assert "B202605-01" in svg
    assert "管控试剂" in svg


def test_reconcile_matcher():
    shadow = [{"id": 1, "invoiceNo": "INV-001", "amount": 500.0, "date": "2026-05-01"}]
    school = [{"ref": "V-99", "invoiceNo": "INV-001", "amount": 500.0, "date": "2026-05-02"}]
    result = match_shadow_vs_school(shadow, school)
    assert len(result["matched"]) == 1

"""电子发票直读解析器（支持 PDF 与 OFD 直读，PaddleOCR 兜底，V2.0 第 9.1 节）."""

import io
import os
import re
import xml.etree.ElementTree as ET
import zipfile
from typing import Any, Dict, Optional

INVOICE_NO_PATTERNS = [
    re.compile(r"发票号码[：:\s]*([0-9]{8,20})"),
    re.compile(r"\b(\d{20})\b"),  # 数电票 20 位号码
]
AMOUNT_PATTERNS = [
    re.compile(r"（小写）[：:\s¥￥]*([0-9]+(?:\.[0-9]{1,2})?)"),
    re.compile(r"价税合计[^0-9¥￥]{0,12}[¥￥]?\s*([0-9]+(?:\.[0-9]{1,2})?)"),
]
DATE_PATTERN = re.compile(r"(\d{4})\s*年\s*(\d{1,2})\s*月\s*(\d{1,2})\s*日")
SELLER_PATTERN = re.compile(r"销\s*售\s*方[^名称]{0,10}名\s*称[：:\s]*([^\n\r]{2,64})")


def _first_match(patterns, text: str) -> Optional[str]:
    for pat in patterns:
        m = pat.search(text)
        if m:
            return m.group(1).strip()
    return None


def _extract_fields_from_text(text: str, channel: str = "EINVOICE") -> Dict[str, Any]:
    invoice_no = _first_match(INVOICE_NO_PATTERNS, text)
    amount_str = _first_match(AMOUNT_PATTERNS, text)
    date_match = DATE_PATTERN.search(text)
    seller_match = SELLER_PATTERN.search(text)

    invoice_date = None
    if date_match:
        y, mo, d = date_match.groups()
        invoice_date = f"{int(y):04d}-{int(mo):02d}-{int(d):02d}"

    return {
        "channel": channel,
        "invoiceNo": invoice_no,
        "amount": float(amount_str) if amount_str else None,
        "date": invoice_date,
        "sellerName": seller_match.group(1).strip() if seller_match else None,
        "confidence": 1.0 if (invoice_no and amount_str) else 0.7,
    }


def parse_invoice_pdf_bytes(data: bytes) -> Dict[str, Any]:
    """直读电子发票 PDF 文本并抽取关键字段。"""
    import pdfplumber

    full_text_parts = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            full_text_parts.append(page.extract_text() or "")
    return _extract_fields_from_text("\n".join(full_text_parts), channel="EINVOICE")


_MAX_OFD_XML_ENTRY_BYTES = 5 * 1024 * 1024
_MAX_OFD_XML_TOTAL_BYTES = 20 * 1024 * 1024


def parse_invoice_ofd_bytes(data: bytes) -> Dict[str, Any]:
    """直读国内数电票 OFD（ZIP + XML）文件并抽取核心发票字段，零额外依赖（含 ZIP 炸弹防线）。"""
    texts = []
    xml_fields: Dict[str, str] = {}
    total_read = 0

    with zipfile.ZipFile(io.BytesIO(data), "r") as zf:
        for info in zf.infolist():
            if not info.filename.lower().endswith(".xml"):
                continue
            if info.file_size > _MAX_OFD_XML_ENTRY_BYTES:
                raise ValueError("OFD 内部 XML 体积异常，已触发安全拦截")
            with zf.open(info, "r") as fp:
                raw_xml = fp.read(_MAX_OFD_XML_ENTRY_BYTES + 1)
            if len(raw_xml) > _MAX_OFD_XML_ENTRY_BYTES:
                raise ValueError("OFD 内部 XML 实际解压体积超限，已触发安全拦截")
            total_read += len(raw_xml)
            if total_read > _MAX_OFD_XML_TOTAL_BYTES:
                raise ValueError("OFD 解压总大小超过安全上限，已拒绝解析")
            upper_xml = raw_xml.upper()
            if b"<!DOCTYPE" in upper_xml or b"<!ENTITY" in upper_xml:
                raise ValueError("OFD XML 包含非法 DTD/ENTITY 声明，已触发 XXE 安全拦截")
            try:
                root = ET.fromstring(raw_xml)
            except ET.ParseError:
                continue
            for elem in root.iter():
                tag = elem.tag.split("}")[-1]
                val = (elem.text or "").strip()
                if not val:
                    continue
                texts.append(val)
                if tag in {"InvoiceNo", "TaxInclusiveTotalAmount", "IssueDate", "SellerName"}:
                    xml_fields[tag] = val

    if xml_fields.get("InvoiceNo") and xml_fields.get("TaxInclusiveTotalAmount"):
        return {
            "channel": "EINVOICE",
            "invoiceNo": xml_fields.get("InvoiceNo"),
            "amount": float(xml_fields["TaxInclusiveTotalAmount"]),
            "date": xml_fields.get("IssueDate"),
            "sellerName": xml_fields.get("SellerName"),
            "confidence": 1.0,
        }
    return _extract_fields_from_text("\n".join(texts), channel="EINVOICE")


def is_paddle_enabled() -> bool:
    return os.getenv("OCR_ENABLE_PADDLE", "false").lower() == "true"

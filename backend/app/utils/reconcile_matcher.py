"""T6.4 学校财务月度明细与课题组影子账自动对账匹配助手."""

from datetime import date
from typing import Any, Dict, List


def _parse_date(s: str) -> date:
    return date.fromisoformat(s[:10])


def match_shadow_vs_school(
    shadow_records: List[Dict[str, Any]],
    school_records: List[Dict[str, Any]],
    day_tolerance: int = 3,
) -> Dict[str, Any]:
    """
    将课题组影子账报销明细与学校财务月度明细自动匹配：
    1. 优先按发票号码（invoiceNo）精确匹配；
    2. 次选按金额相等且开票/入账日期差 <= day_tolerance 天模糊匹配；
    3. 输出 MATCHED / AMOUNT_MISMATCH（建议差额冲正）/ SHADOW_ONLY / SCHOOL_ONLY。
    """
    school_by_inv = {}
    used_school_idx = set()

    for idx, sr in enumerate(school_records):
        inv = (sr.get("invoiceNo") or "").strip()
        if inv:
            school_by_inv[inv] = idx

    matched = []
    amount_mismatch = []
    shadow_only = []

    for sh in shadow_records:
        inv = (sh.get("invoiceNo") or "").strip()
        sh_amt = round(float(sh.get("amount", 0)), 2)

        if inv and inv in school_by_inv and school_by_inv[inv] not in used_school_idx:
            s_idx = school_by_inv[inv]
            used_school_idx.add(s_idx)
            sc = school_records[s_idx]
            sc_amt = round(float(sc.get("amount", 0)), 2)
            diff = round(sh_amt - sc_amt, 2)
            if diff == 0:
                matched.append({"shadowId": sh.get("id"), "schoolRef": sc.get("ref"), "invoiceNo": inv, "amount": sh_amt})
            else:
                amount_mismatch.append({
                    "shadowId": sh.get("id"),
                    "schoolRef": sc.get("ref"),
                    "invoiceNo": inv,
                    "shadowAmount": sh_amt,
                    "schoolAmount": sc_amt,
                    "suggestedReversal": diff if diff > 0 else 0.0,
                })
            continue

        # 次选：金额一致 + 日期容差内匹配
        found_idx = None
        sh_date_str = sh.get("date")
        for idx, sc in enumerate(school_records):
            if idx in used_school_idx:
                continue
            sc_amt = round(float(sc.get("amount", 0)), 2)
            if sc_amt != sh_amt:
                continue
            if sh_date_str and sc.get("date"):
                if abs((_parse_date(sh_date_str) - _parse_date(sc["date"])).days) <= day_tolerance:
                    found_idx = idx
                    break

        if found_idx is not None:
            used_school_idx.add(found_idx)
            sc = school_records[found_idx]
            matched.append({"shadowId": sh.get("id"), "schoolRef": sc.get("ref"), "invoiceNo": inv, "amount": sh_amt})
        else:
            shadow_only.append(sh)

    school_only = [sc for idx, sc in enumerate(school_records) if idx not in used_school_idx]

    return {
        "summary": {
            "matchedCount": len(matched),
            "amountMismatchCount": len(amount_mismatch),
            "shadowOnlyCount": len(shadow_only),
            "schoolOnlyCount": len(school_only),
        },
        "matched": matched,
        "amountMismatch": amount_mismatch,
        "shadowOnly": shadow_only,
        "schoolOnly": school_only,
    }

"""CAS 号正则提取与末位校验和算法（V2.0 第 9.1 节）."""

import re
from typing import Optional

CAS_PATTERN = re.compile(r"\b(\d{2,7})-(\d{2})-(\d)\b")


def is_valid_cas(cas_no: str) -> bool:
    """校验 CAS 号是否满足末位校验和规则。"""
    match = CAS_PATTERN.fullmatch(cas_no.strip())
    if not match:
        return False
    digits = match.group(1) + match.group(2)
    check_digit = int(match.group(3))
    total = sum(int(ch) * (idx + 1) for idx, ch in enumerate(reversed(digits)))
    return (total % 10) == check_digit


def extract_first_valid_cas(text: str) -> Optional[str]:
    """从 OCR 文本中提取第一个通过校验和验证的 CAS 号。"""
    for match in CAS_PATTERN.finditer(text):
        candidate = match.group(0)
        if is_valid_cas(candidate):
            return candidate
    return None

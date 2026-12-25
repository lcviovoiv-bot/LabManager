from __future__ import annotations

from typing import Any, Iterable

_FORMULA_PREFIXES = ("=", "+", "-", "@", "\t", "\r")


def sanitize_csv_cell(value: Any) -> Any:
    """Prevent Excel/WPS CSV formula injection (DDE / CWE-1236), including leading-whitespace bypasses."""
    if isinstance(value, str) and value:
        stripped = value.lstrip(" \t\r\n")
        if value[0] in _FORMULA_PREFIXES or (stripped and stripped[0] in _FORMULA_PREFIXES):
            return "'" + value
    return value


def sanitize_csv_row(row: Iterable[Any]) -> list[Any]:
    return [sanitize_csv_cell(cell) for cell in row]

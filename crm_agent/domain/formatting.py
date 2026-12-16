"""Indian-style number/currency formatting helpers."""
from __future__ import annotations

import calendar
from datetime import date


def group_indian(n: int) -> str:
    """12345678 -> '1,23,45,678'."""
    s = str(abs(int(n)))
    if len(s) <= 3:
        out = s
    else:
        head, tail = s[:-3], s[-3:]
        parts = []
        while len(head) > 2:
            parts.insert(0, head[-2:])
            head = head[:-2]
        if head:
            parts.insert(0, head)
        out = ",".join(parts + [tail])
    return ("-" if n < 0 else "") + out


def inr(n: float) -> str:
    """Exact rupee amount: '₹1,25,000'."""
    return "₹" + group_indian(round(n))


def inr_compact(n: float, lang: str = "en") -> str:
    """Compact amount used in chat copy: '₹8.5 lakh' / '₹1.2 crore' / '₹75,000'."""
    n = float(n)
    if n >= 1e7:
        v, unit = n / 1e7, ("करोड़" if lang == "hi" else "crore")
    elif n >= 1e5:
        v, unit = n / 1e5, ("लाख" if lang == "hi" else "lakh")
    else:
        return inr(n)
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return f"₹{s} {unit}"


def pct(x: float, digits: int = 2) -> str:
    """11.490 -> '11.49%', 10.5 -> '10.5%', 12 -> '12%'."""
    s = f"{x:.{digits}f}".rstrip("0").rstrip(".")
    return f"{s}%"


def month_end(d: date) -> date:
    return date(d.year, d.month, calendar.monthrange(d.year, d.month)[1])

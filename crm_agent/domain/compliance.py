"""Compliance rules for outbound customer messaging.

Two independent layers:
  1. `check_contactability` - may we contact this person on this channel at all?
  2. `check_message`        - is this *specific draft* safe to hand to an RM?

Both are deterministic code, never an LLM judgement: the model proposes, rules decide.
The most important rule for generative copy is NUMERIC GROUNDING: every rupee amount,
percentage, or tenure written in a message must match a figure that came from the
offer/catalogue. That makes it impossible for a model to invent a rate or an amount
and have it reach a customer.
"""
from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any

from ..config import Policy


@dataclass(frozen=True)
class Violation:
    code: str
    severity: str        # "block" -> must be fixed; "warn" -> RM should look
    detail: str

    def to_dict(self) -> dict[str, str]:
        return asdict(self)


# ----------------------------------------------------------------------------- contactability
CONTACT_REASON_TEXT = {
    "KYC_PENDING": "KYC not verified",
    "DND": "On the do-not-disturb registry",
    "NO_WHATSAPP_CONSENT": "No WhatsApp opt-in on file",
    "RECENTLY_CONTACTED": "Contacted too recently",
}


def check_contactability(c: dict[str, Any], policy: Policy, channel: str = "whatsapp") -> list[str]:
    """`c` needs: kyc_ok, dnd, whatsapp_opt_in, days_since_contact. Returns reason codes."""
    out = []
    if not c["kyc_ok"]:
        out.append("KYC_PENDING")
    if c["dnd"]:
        out.append("DND")
    if channel == "whatsapp" and not c["whatsapp_opt_in"]:
        out.append("NO_WHATSAPP_CONSENT")
    gap = c.get("days_since_contact")
    if gap is not None and gap < policy.min_contact_gap_days:
        out.append("RECENTLY_CONTACTED")
    return out


# ----------------------------------------------------------------------------- numeric grounding
_NUM = r"\d[\d,]*(?:\.\d+)?"
_AMOUNT = re.compile(rf"(?:₹|Rs\.?\s?|INR\s?)\s?({_NUM})(?:\s?(lakhs?|lacs?|crores?|cr|लाख|करोड़|k)(?![A-Za-z]))?",
                     re.I)
_PCT = re.compile(rf"({_NUM})\s?%")
_MONTHS = re.compile(rf"({_NUM})\s?(?:months?|mths?|महीने|महीनों|माह)", re.I)
_YEARS = re.compile(rf"({_NUM})\s?(?:years?|yrs?|साल|वर्ष)", re.I)
_UNIT = {"lakh": 1e5, "lakhs": 1e5, "lac": 1e5, "lacs": 1e5, "लाख": 1e5,
         "crore": 1e7, "crores": 1e7, "cr": 1e7, "करोड़": 1e7, "k": 1e3}


def _f(s: str) -> float:
    return float(s.replace(",", "").rstrip("."))


def extract_numbers(text: str) -> dict[str, list[float]]:
    amounts = []
    for m in _AMOUNT.finditer(text):
        v = _f(m.group(1))
        unit = (m.group(2) or "").lower()
        amounts.append(v * _UNIT.get(unit, 1.0))
    return {
        "amounts": amounts,
        "percents": [_f(m) for m in _PCT.findall(text)],
        "months": [_f(m) for m in _MONTHS.findall(text)],
        "years": [_f(m) for m in _YEARS.findall(text)],
    }


def grounded_numbers(allowed_text: list[str], tenure_months: int = 0) -> dict[str, list[float]]:
    blob = " \n ".join(allowed_text)
    nums = extract_numbers(blob)
    if tenure_months:
        nums["months"].append(float(tenure_months))
        nums["years"].append(tenure_months / 12.0)
    return nums


def _close(x: float, pool: list[float], rel: float = 0.005, absol: float = 0.011) -> bool:
    return any(abs(x - y) <= max(absol, rel * abs(y)) for y in pool)


# ----------------------------------------------------------------------------- message rules
_BANNED = [
    (r"\bguarantee[ds]?\b", "guarantee language"), (r"\bassured\b", "'assured' claim"),
    (r"100\s?%", "'100%' claim"), (r"\brisk[- ]?free\b", "'risk-free' claim"),
    (r"\bno[- ]risk\b", "'no risk' claim"), (r"\bno questions asked\b", "'no questions asked'"),
    (r"\bfree money\b", "'free money'"), (r"\blowest (?:rate|interest)\b", "unsubstantiated superlative"),
    (r"\bapproval is (?:certain|sure)\b", "approval promise"), (r"गारंटी", "guarantee language"),
]
_URGENCY = [r"\bhurry\b", r"\blast chance\b", r"\bact now\b", r"\bdon'?t miss\b", r"\bonly today\b",
            r"\bexpires? (?:today|tonight)\b"]
_SENSITIVE = [
    (r"credit score|cibil|credit bureau|क्रेडिट स्कोर", "credit score / bureau data"),
    (r"\boverdue\b|\bdefault(?:ed|er)?\b|\bdebts?\b|\bbankrupt|कर्ज़ में", "debt / default language"),
    (r"medical|hospital|surgery|treatment|illness|अस्पताल|इलाज", "health-related reference"),
    (r"revolving|\bdues\b", "reference to card dues"),
    (r"\byour (?:salary|income|balance)\b", "reference to the customer's income/balance"),
    (r"\bdpd\b|\bfoir\b", "internal underwriting jargon"),
]
_PII = [
    (r"(?<!\d)(?:\+?91[- ]?)?[6-9]\d{9}(?!\d)", "phone number"),
    (r"\b[A-Z]{5}\d{4}[A-Z]\b", "PAN-like identifier"),
    (r"(?<!\d)\d{9,18}(?!\d)", "long digit string (account-number like)"),
    (r"[\w.+-]+@[\w-]+\.[\w.]+", "email address"),
]
SCRIPT_RANGES = {"hi": (0x0900, 0x097F), "mr": (0x0900, 0x097F), "bn": (0x0980, 0x09FF),
                 "gu": (0x0A80, 0x0AFF), "ta": (0x0B80, 0x0BFF), "te": (0x0C00, 0x0C7F),
                 "kn": (0x0C80, 0x0CFF)}


def _script_ratio(text: str, rng: tuple[int, int]) -> float:
    letters = [ch for ch in text if ch.isalpha()]
    if not letters:
        return 0.0
    return sum(rng[0] <= ord(ch) <= rng[1] for ch in letters) / len(letters)


def check_message(text: str, facts: dict[str, Any], policy: Policy) -> list[Violation]:
    """`facts` needs: first_name, bank_name, language, allowed_text (list[str]), tenure_months."""
    v: list[Violation] = []
    low = text.lower()

    if not text.strip():
        return [Violation("EMPTY", "block", "Message is empty")]
    if len(text) > policy.max_message_chars:
        v.append(Violation("TOO_LONG", "block", f"{len(text)} chars > limit {policy.max_message_chars}"))
    if not re.search(r"\bSTOP\b", text):
        v.append(Violation("NO_OPT_OUT", "block", "Missing opt-out instruction ('Reply STOP')"))
    if not re.search(r"T&C|terms|नियम|शर्त", text, re.I):
        v.append(Violation("NO_TNC", "block", "Missing 'T&C apply' disclosure"))
    if facts["bank_name"].lower() not in low:
        v.append(Violation("NO_SENDER", "block", "Message does not identify the bank"))
    if facts["first_name"].lower() not in low:
        v.append(Violation("NOT_PERSONALISED", "warn", "Customer's first name is not used"))

    for pat, label in _BANNED:
        if re.search(pat, text, re.I):
            v.append(Violation("BANNED_CLAIM", "block", f"Contains {label}"))
    for pat in _URGENCY:
        if re.search(pat, text, re.I):
            v.append(Violation("PRESSURE_TACTIC", "warn", "High-pressure urgency wording"))
            break
    for pat, label in _SENSITIVE:
        if re.search(pat, text, re.I):
            v.append(Violation("SENSITIVE_REFERENCE", "block", f"Mentions {label}"))
    for pat, label in _PII:
        if re.search(pat, text):
            v.append(Violation("PII_IN_MESSAGE", "block", f"Contains {label}"))

    # numeric grounding: every figure must trace back to the offer / catalogue
    got = extract_numbers(text)
    ok = grounded_numbers(facts["allowed_text"], facts.get("tenure_months", 0))
    for x in got["amounts"]:
        if not _close(x, ok["amounts"]):
            v.append(Violation("UNVERIFIED_NUMBER", "block", f"Amount {x:,.0f} is not in the approved offer"))
    for x in got["percents"]:
        if not _close(x, ok["percents"]):
            v.append(Violation("UNVERIFIED_NUMBER", "block", f"Percentage {x:g}% is not in the approved offer"))
    for x in got["months"]:
        if not _close(x, ok["months"], rel=0, absol=0.01):
            v.append(Violation("UNVERIFIED_NUMBER", "block", f"Tenure of {x:g} months is not in the approved offer"))
    for x in got["years"]:
        if not _close(x, ok["years"], rel=0, absol=0.01):
            v.append(Violation("UNVERIFIED_NUMBER", "block", f"Tenure of {x:g} years is not in the approved offer"))

    lang = facts.get("language", "en")
    if lang in SCRIPT_RANGES:
        if _script_ratio(text, SCRIPT_RANGES[lang]) < 0.30:
            v.append(Violation("LANGUAGE_MISMATCH", "block", f"Message is not written in '{lang}'"))
    elif lang == "en":
        if any(_script_ratio(text, r) > 0.2 for r in SCRIPT_RANGES.values()):
            v.append(Violation("LANGUAGE_MISMATCH", "block", "Message is not written in English"))
    return v

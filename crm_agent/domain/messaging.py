"""Message planning: *what* to say (facts + privacy-safe hooks) and an offline composer.

Design rule: personalisation uses **themes**, never raw data. A customer who spent
heavily on a hospital bill gets a generic "bigger expenses come easier with a plan"
hook, not a reference to their medical spend. Exact balances, spends and credit
scores never appear in copy (and the compliance gate enforces that).
"""
from __future__ import annotations

import random
import zlib
from dataclasses import asdict, dataclass, field
from typing import Any

from .formatting import inr, inr_compact, pct

OFFLINE_LANGS = ("en", "hi")
LANG_NAME = {"en": "English", "hi": "Hindi", "mr": "Marathi", "ta": "Tamil", "te": "Telugu",
             "kn": "Kannada", "bn": "Bengali", "gu": "Gujarati"}

# life-event category -> privacy-safe theme
EVENT_THEME = {"wedding": "celebration", "travel": "travel", "home_improvement": "home",
               "education": "education", "electronics": "big_purchase", "jewellery": "big_purchase",
               "medical": "big_expense"}


@dataclass
class MessageFacts:
    """Everything a writer (template or LLM) is allowed to use."""
    customer_id: str
    first_name: str
    language: str
    tone: str                      # friendly | formal | concise
    emoji: bool
    rm_name: str
    bank_name: str
    family: str
    variant: str
    product_name: str
    amount_display: str = ""
    rate_display: str = ""
    tenure_display: str = ""
    tenure_months: int = 0
    emi_display: str = ""
    benefits: list[str] = field(default_factory=list)
    campaign: str = ""
    hooks: list[str] = field(default_factory=list)
    max_chars: int = 700

    def allowed_text(self) -> list[str]:
        return [self.product_name, self.amount_display, self.rate_display, self.tenure_display,
                self.emi_display, self.campaign, *self.benefits]

    def compliance_facts(self) -> dict[str, Any]:
        return {"first_name": self.first_name, "bank_name": self.bank_name, "language": self.language,
                "allowed_text": self.allowed_text(), "tenure_months": self.tenure_months}

    def cache_key(self) -> str:
        d = asdict(self)
        return "|".join(f"{k}={d[k]}" for k in sorted(d))

    def llm_payload(self) -> dict[str, Any]:
        """The only customer data that ever leaves the process: no id, phone, balances, scores."""
        d = asdict(self)
        d.pop("customer_id")
        return d


def select_hooks(f: dict[str, Any], family: str) -> list[str]:
    """Ordered privacy-safe themes, strongest first."""
    hooks: list[str] = []
    if family == "personal_loan":
        if f["own_loan_closing_days"] is not None:
            hooks.append("loan_closing")
        if f["life_event_category"]:
            hooks.append(EVENT_THEME.get(f["life_event_category"], "big_expense"))
        if f["emi_calc_30d"] or f["loan_views_30d"]:
            hooks.append("exploring")
        if f["ext_loan_max_rate"] >= 13.0:
            hooks.append("consolidate")
    elif family == "credit_card":
        if f["travel_dining_share"] >= 0.2:
            hooks.append("travel_card")
        if f["cc_views_30d"]:
            hooks.append("exploring_card")
        hooks.append("everyday_spend")
    else:
        if f["liquidity_months"] >= 4:
            hooks.append("idle_cash")
        if f["invest_views_30d"]:
            hooks.append("exploring_invest")
    hooks.append("relationship")
    seen, out = set(), []
    for h in hooks:
        if h not in seen:
            seen.add(h)
            out.append(h)
    return out


def build_message_facts(f: dict[str, Any], rec: dict[str, Any], elig: dict[str, Any],
                        product: dict[str, Any], *, language: str, tone: str, emoji: bool,
                        rm_name: str, bank_name: str, max_chars: int) -> MessageFacts:
    lang = language
    hi = lang == "hi"
    benefits = product["benefits_hi"] if hi else product["benefits_en"]
    campaign = product["campaign_hi"] if hi else product["campaign_en"]
    fam = rec["family"]
    mf = MessageFacts(
        customer_id=f["customer_id"], first_name=f["first_name"], language=lang, tone=tone, emoji=emoji,
        rm_name=rm_name, bank_name=bank_name, family=fam, variant=rec["variant"],
        product_name=product["name"], benefits=list(benefits), campaign=campaign or "",
        hooks=select_hooks(f, fam), max_chars=max_chars,
    )
    if fam == "personal_loan":
        mf.amount_display = inr_compact(elig["offer_amount"], lang)
        mf.rate_display = pct(elig["rate"])
        mf.tenure_months = elig["tenure_months"]
        if elig["emi"]:
            mf.tenure_display = f"{elig['tenure_months']} {'महीने' if hi else 'months'}"
            mf.emi_display = inr(elig["emi"])
    elif fam == "fixed_deposit":
        mf.amount_display = inr(product["min_amount"])
        mf.rate_display = pct(product["rate_max"])
    return mf


# ----------------------------------------------------------------------------- offline composer
_EN = {
    "greet": {"friendly": ["Hi {name}{wave}, this is {rm} from {bank}.",
                           "Hello {name}{wave}, {rm} here from {bank}."],
              "formal": ["Dear {name}, this is {rm} from {bank}."],
              "concise": ["Hi {name}, {rm} from {bank} here."]},
    "hooks": {
        "loan_closing": ["Congratulations on nearly completing your loan with us!",
                         "You're close to completing your loan with us - well done!"],
        "celebration": ["Planning a big family occasion?", "Big family occasions deserve stress-free planning."],
        "travel": ["Got a getaway in mind?", "Planning your next trip?"],
        "home": ["Thinking of giving your home a fresh look?", "Planning a home makeover?"],
        "education": ["Planning for your family's education goals?"],
        "big_purchase": ["Planning a big purchase?", "Thinking of upgrading something at home?"],
        "big_expense": ["Bigger expenses come easier with the right plan."],
        "exploring": ["If you're exploring a personal loan, we have something made for you.",
                      "Looking at a personal loan? Here is an offer picked for you."],
        "consolidate": ["Want to make your loan repayments simpler?"],
        "relationship": ["As a valued customer, we have a special offer for you.",
                         "We've picked an offer for you as a valued customer."],
        "travel_card": ["Frequent traveller? Your card could reward you more."],
        "everyday_spend": ["Make everyday spends work harder for you."],
        "exploring_card": ["If you're exploring a new credit card, this one is picked for you."],
        "idle_cash": ["Your savings can work harder for you."],
        "exploring_invest": ["Looking at ways to grow your savings?"],
    },
    "offer": {
        "pl_instant": "You have a pre-approved *{product}* of up to {amount} at rates starting {rate} p.a. "
                      "EMI from about {emi}/month for {tenure}.",
        "pl_std": "You may be eligible for the *{product}*: up to {amount} at rates starting {rate} p.a., "
                  "with EMI from about {emi}/month for {tenure}.",
        "pl_topup": "You're eligible for the *{product}* on your existing loan with us: up to {amount} "
                    "at {rate} p.a., with EMI from about {emi}/month for {tenure}.",
        "pl_bt": "Move your higher-rate loan to us with the *{product}* and get a top-up of up to {amount}, "
                 "at rates starting {rate} p.a.",
        "laf": "Get funds of up to {amount} with the *{product}* at {rate} p.a., without breaking your FD.",
        "cc_travel": "You're eligible for the *{product}*.",
        "cc_cashback": "You're eligible for the *{product}*.",
        "fd_smart": "Earn up to {rate} p.a. with the *{product}*, starting from {amount}.",
    },
    "cta": {"friendly": ["Reply YES and I'll call you with a personalised quote.",
                         "Reply YES and I'll get in touch at a time that suits you."],
            "formal": ["Kindly reply YES and I will contact you to take this forward."],
            "concise": ["Reply YES and I'll call you."]},
    "footer": "T&C apply. Reply STOP to opt out.",
    "wave": " \U0001F44B",
}

_HI = {
    "greet": {"friendly": ["नमस्ते {name} जी{wave}, {bank} से {rm} की ओर से।"],
              "formal": ["आदरणीय {name} जी, {bank} से {rm} की ओर से नमस्कार।"],
              "concise": ["नमस्ते {name} जी, {bank} से {rm}।"]},
    "hooks": {
        "loan_closing": ["आपका लोन लगभग पूरा होने को है - बधाई!"],
        "celebration": ["परिवार में किसी बड़े आयोजन की तैयारी है?"],
        "travel": ["कहीं घूमने जाने की योजना है?"],
        "home": ["घर को नया रूप देने का सोच रहे हैं?"],
        "education": ["परिवार की पढ़ाई के लक्ष्यों की योजना बना रहे हैं?"],
        "big_purchase": ["कोई बड़ी खरीदारी की योजना है?"],
        "big_expense": ["सही योजना के साथ बड़े खर्च आसान हो जाते हैं।"],
        "exploring": ["अगर आप पर्सनल लोन देख रहे हैं, तो यह ऑफ़र आपके लिए है।"],
        "consolidate": ["क्या आप अपने लोन की किश्तें आसान बनाना चाहते हैं?"],
        "relationship": ["हमारे सम्मानित ग्राहक के रूप में आपके लिए एक ख़ास ऑफ़र है।"],
        "travel_card": ["अक्सर यात्रा करते हैं? आपका कार्ड और ज़्यादा रिवॉर्ड दे सकता है।"],
        "everyday_spend": ["रोज़ के खर्चों को और फ़ायदेमंद बनाएँ।"],
        "exploring_card": ["अगर आप नया क्रेडिट कार्ड देख रहे हैं, तो यह आपके लिए चुना गया है।"],
        "idle_cash": ["आपकी बचत और बेहतर कमाई कर सकती है।"],
        "exploring_invest": ["बचत बढ़ाने के तरीके देख रहे हैं?"],
    },
    "offer": {
        "pl_instant": "आपके लिए *{product}* प्री-अप्रूव्ड है - {amount} तक, ब्याज दर {rate} p.a. से शुरू। "
                      "{tenure} के लिए EMI लगभग {emi}/माह से।",
        "pl_std": "आप *{product}* के लिए पात्र हो सकते हैं - {amount} तक, ब्याज दर {rate} p.a. से शुरू। "
                  "{tenure} के लिए EMI लगभग {emi}/माह से।",
        "pl_topup": "हमारे साथ आपके मौजूदा लोन पर *{product}* - {amount} तक, {rate} p.a. की दर से। "
                    "{tenure} के लिए EMI लगभग {emi}/माह से।",
        "pl_bt": "अपना ऊँची दर वाला लोन *{product}* के साथ हमारे पास ट्रांसफर करें और {amount} तक का टॉप-अप पाएँ, "
                 "ब्याज दर {rate} p.a. से शुरू।",
        "laf": "FD तोड़े बिना *{product}* से {amount} तक की राशि पाएँ, {rate} p.a. की दर से।",
        "cc_travel": "आप *{product}* के लिए पात्र हैं।",
        "cc_cashback": "आप *{product}* के लिए पात्र हैं।",
        "fd_smart": "*{product}* के साथ {rate} p.a. तक कमाएँ, केवल {amount} से शुरू।",
    },
    "cta": {"friendly": ["जवाब में YES लिखें - हम आपको पर्सनलाइज़्ड कोट के साथ संपर्क करेंगे।"],
            "formal": ["कृपया YES लिखकर जवाब दें - हम आपसे संपर्क करेंगे।"],
            "concise": ["YES लिखकर जवाब दें - हम संपर्क करेंगे।"]},
    "footer": "नियम एवं शर्तें लागू। रोकने के लिए STOP लिखें।",
    "wave": " \U0001F44B",
}


def compose_offline(m: MessageFacts) -> str:
    """Deterministic template composer driven by the same facts an LLM would receive.

    Slot choices (hook, greeting, CTA wording) are seeded by customer+variant so two
    customers do not get identical text, yet a re-run reproduces the same message.
    """
    L = _HI if m.language == "hi" else _EN
    tone = m.tone if m.tone in ("friendly", "formal", "concise") else "friendly"
    rng = random.Random(zlib.crc32(f"{m.customer_id}:{m.variant}".encode()))
    wave = L["wave"] if (m.emoji and tone == "friendly") else ""

    greet = rng.choice(L["greet"][tone]).format(name=m.first_name, wave=wave, rm=m.rm_name, bank=m.bank_name)
    offer = L["offer"][m.variant].format(product=m.product_name, amount=m.amount_display, rate=m.rate_display,
                                         emi=m.emi_display, tenure=m.tenure_display)
    parts = [greet]
    if tone != "concise" and m.hooks:
        offer = rng.choice(L["hooks"][m.hooks[0]]) + " " + offer
    parts.append(offer)
    if tone != "concise" and m.benefits:
        parts.append("\n".join(f"• {b}" for b in m.benefits[:2]))
    if m.campaign:
        parts.append(m.campaign + ("।" if m.language == "hi" else "."))
    parts.append(rng.choice(L["cta"][tone]))
    parts.append(L["footer"])
    return "\n\n".join(parts)

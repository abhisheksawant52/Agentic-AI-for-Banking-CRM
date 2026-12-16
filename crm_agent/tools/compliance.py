from __future__ import annotations

from ..domain.compliance import CONTACT_REASON_TEXT, Violation, check_contactability, check_message
from .base import Tool, ToolContext, ToolResult


class ComplianceGate(Tool):
    name = "compliance_gate"
    description = ("Mandatory gate before anything reaches the RM as 'ready': re-verify consent/DND/KYC, then check every "
                   "draft for opt-out and T&C text, banned or sensitive wording, PII, language, length, and that every "
                   "rupee/percent/tenure figure traces back to the approved offer.")
    requires = ("message_drafts", "features")
    provides = ("messages",)
    params = ("channel",)

    def run(self, ctx: ToolContext) -> ToolResult:
        policy, channel = ctx.settings.policy, ctx.params["channel"]
        feats = ctx.artifact("features")
        out, blocked = {}, []
        for cid, d in ctx.artifact("message_drafts").items():
            f = feats[cid]
            vs = check_message(d["text"], d["facts"], policy)
            for code in check_contactability(
                    {"kyc_ok": f["kyc_ok"], "dnd": f["dnd"], "whatsapp_opt_in": f["whatsapp_opt_in"],
                     "days_since_contact": f["days_since_contact"]}, policy, channel):
                vs.append(Violation("NOT_CONTACTABLE", "block", CONTACT_REASON_TEXT[code]))
            blocking = [v.to_dict() for v in vs if v.severity == "block"]
            warns = [v.to_dict() for v in vs if v.severity == "warn"]
            status = "BLOCKED" if blocking else "OK"
            if blocking:
                blocked.append(cid)
            out[cid] = {"text": d["text"], "source": d["source"], "language": d["language"], "status": status,
                        "blocking": blocking, "warnings": warns, "attempt": d.get("attempt", 0)}
        ok = len(out) - len(blocked)
        return ToolResult({"messages": out},
                          f"{ok} of {len(out)} drafts passed compliance"
                          + (f"; {len(blocked)} blocked" if blocked else ""),
                          stats={"checked": len(out), "passed": ok, "blocked": len(blocked), "blocked_ids": blocked})

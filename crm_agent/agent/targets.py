"""Resolve "#2", "the first one", "top 3", "C10161", "Fatima" to customer ids.

Resolution is scoped to the RM's own roster (the repository enforces that), and names
that match more than one person are reported as ambiguous instead of guessed.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any


@dataclass
class Resolution:
    ids: list[str] = field(default_factory=list)
    ambiguous: dict[str, list[dict[str, Any]]] = field(default_factory=dict)   # mention -> candidates
    unresolved: list[str] = field(default_factory=list)

    def add(self, cid: str) -> None:
        if cid not in self.ids:
            self.ids.append(cid)


class TargetResolver:
    def __init__(self, roster: list[dict[str, Any]]):
        self.roster = roster
        self.by_id = {r["customer_id"]: r for r in roster}

    @staticmethod
    def _full(r: dict[str, Any]) -> str:
        return f"{r['first_name']} {r['last_name']}"

    def resolve(self, utterance: str, mentions: list[str], shortlist: list[dict[str, Any]]) -> Resolution:
        res = Resolution()
        in_list = {r["customer_id"] for r in shortlist}
        for m in mentions:
            m = m.strip()
            if m.startswith("top:"):
                for r in shortlist[: int(m[4:])]:
                    res.add(r["customer_id"])
            elif m.isdigit():
                i = int(m)
                if 1 <= i <= len(shortlist):
                    res.add(shortlist[i - 1]["customer_id"])
                else:
                    res.unresolved.append(f"#{i}")
            elif re.fullmatch(r"[Cc]\d{5}", m):
                (res.add(m.upper()) if m.upper() in self.by_id else res.unresolved.append(m.upper()))
            else:
                self._name(m, in_list, res)
        # names written in the sentence itself (the rule planner does not extract them)
        low = utterance.lower()
        for r in self.roster:
            if re.search(rf"\b{re.escape(self._full(r).lower())}\b", low):
                res.add(r["customer_id"])
        for first in sorted({r["first_name"] for r in self.roster}):
            if re.search(rf"\b{re.escape(first.lower())}\b", low):
                cands = [r for r in self.roster if r["first_name"] == first]
                if any(c["customer_id"] in res.ids for c in cands):
                    continue
                self._pick(first, cands, in_list, res)
        return res

    def _name(self, mention: str, in_list: set[str], res: Resolution) -> None:
        toks = mention.lower().split()
        cands = [r for r in self.roster if all(t in self._full(r).lower().split() for t in toks)]
        if not cands:
            res.unresolved.append(mention)
        else:
            self._pick(mention, cands, in_list, res)

    @staticmethod
    def _pick(mention: str, cands: list[dict[str, Any]], in_list: set[str], res: Resolution) -> None:
        if len(cands) == 1:
            res.add(cands[0]["customer_id"])
            return
        listed = [c for c in cands if c["customer_id"] in in_list]
        if len(listed) == 1:
            res.add(listed[0]["customer_id"])
        else:
            res.ambiguous[mention] = [{"customer_id": c["customer_id"], "name": f"{c['first_name']} {c['last_name']}"}
                                      for c in (listed or cands)[:6]]

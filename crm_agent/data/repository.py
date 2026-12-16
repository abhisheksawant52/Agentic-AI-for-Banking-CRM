"""Read-only, RM-scoped data access.

Every query is parameterised and restricted to one Relationship Manager's book;
this is the single choke point for data access control (an RM can never retrieve
another RM's customers, whatever the model or the user asks for).
"""
from __future__ import annotations

import json
import sqlite3
from collections.abc import Iterable
from datetime import date, timedelta
from pathlib import Path
from typing import Any

# filter name -> (column, operator, kind). A whitelist: column names and operators come from
# this table only, user-supplied values are always bound as parameters, never formatted into SQL.
_FILTERS = {
    "cities": ("city", "IN", "list"),
    "segments": ("segment", "IN", "list"),
    "employment_types": ("employment_type", "IN", "list"),
    "min_monthly_income": ("monthly_income", ">=", "scalar"),
    "min_credit_score": ("credit_score", ">=", "scalar"),
    "min_age": ("age", ">=", "scalar"),
    "max_age": ("age", "<=", "scalar"),
}


def _chunks(seq: list[str], n: int = 500) -> Iterable[list[str]]:
    for i in range(0, len(seq), n):
        yield seq[i:i + n]


class Repository:
    def __init__(self, db_path: str | Path, rm_id: str | None):
        path = Path(db_path).resolve()
        if not path.exists():
            raise FileNotFoundError(f"CRM database not found at {path}. Run `python -m crm_agent seed` first.")
        self.rm_id = rm_id                      # None = unscoped (offline evaluation only)
        self.conn = sqlite3.connect(f"{path.as_uri()}?mode=ro", uri=True, check_same_thread=False)
        self.conn.row_factory = sqlite3.Row

    # ------------------------------------------------------------------ helpers
    def _q(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        return [dict(r) for r in self.conn.execute(sql, tuple(params)).fetchall()]

    def _scope(self) -> tuple[str, list[Any]]:
        return ("rm_id = ?", [self.rm_id]) if self.rm_id else ("1=1", [])

    # --------------------------------------------------------------- reference
    @property
    def as_of(self) -> date:
        row = self.conn.execute("SELECT value FROM meta WHERE key='as_of'").fetchone()
        return date.fromisoformat(row[0])

    def meta(self, key: str, default: str = "") -> str:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row[0] if row else default

    def rm(self) -> dict[str, Any]:
        rows = self._q("SELECT * FROM relationship_managers WHERE rm_id=?", [self.rm_id])
        if not rows:
            raise LookupError(f"Unknown RM id {self.rm_id!r}")
        return rows[0]

    def catalog(self) -> list[dict[str, Any]]:
        out = []
        for r in self._q("SELECT * FROM products ORDER BY product_id"):
            r["benefits_en"] = json.loads(r["benefits_en"] or "[]")
            r["benefits_hi"] = json.loads(r["benefits_hi"] or "[]")
            out.append(r)
        return out

    def book_size(self) -> int:
        where, p = self._scope()
        return self.conn.execute(f"SELECT COUNT(*) FROM customers WHERE {where}", p).fetchone()[0]

    def cities(self) -> list[str]:
        where, p = self._scope()
        return [r["city"] for r in self._q(f"SELECT DISTINCT city FROM customers WHERE {where}", p)]

    def roster(self) -> list[dict[str, Any]]:
        """Light-weight (id, name) list used to resolve names mentioned in chat."""
        where, p = self._scope()
        return self._q(f"SELECT customer_id, first_name, last_name FROM customers WHERE {where}", p)

    # --------------------------------------------------------------- customers
    def list_customers(self, filters: dict[str, Any] | None = None) -> list[dict[str, Any]]:
        where, params = self._scope()
        clauses = [where]
        for key, val in (filters or {}).items():
            spec = _FILTERS.get(key)
            if spec is None or val in (None, [], ""):
                continue
            col, op, kind = spec
            if kind == "list":
                vals = [str(v).lower() for v in val]
                clauses.append(f"lower({col}) IN ({','.join('?' * len(vals))})")
                params += vals
            else:
                clauses.append(f"{col} {op} ?")
                params.append(val)
        return self._q("SELECT * FROM customers WHERE " + " AND ".join(clauses) + " ORDER BY customer_id", params)

    def customers_by_ids(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        out: dict[str, dict[str, Any]] = {}
        where, p0 = self._scope()
        for chunk in _chunks(ids):
            ph = ",".join("?" * len(chunk))
            for r in self._q(f"SELECT * FROM customers WHERE {where} AND customer_id IN ({ph})", p0 + chunk):
                out[r["customer_id"]] = r
        return out

    def bundles(self, ids: list[str]) -> dict[str, dict[str, Any]]:
        """Everything the feature engine needs, for the given customers (RM-scoped)."""
        custs = self.customers_by_ids(ids)
        ids = list(custs)
        as_of = self.as_of
        txn_since = (as_of - timedelta(days=181)).isoformat()
        evt_since = (as_of - timedelta(days=30)).isoformat()
        camp_since = (as_of - timedelta(days=365)).isoformat()
        by: dict[str, dict[str, Any]] = {
            cid: {"customer": custs[cid], "accounts": [], "loans": [], "card": None,
                  "txns": [], "events": [], "campaigns": []} for cid in ids}
        for chunk in _chunks(ids):
            ph = ",".join("?" * len(chunk))
            for r in self._q(f"SELECT * FROM accounts WHERE customer_id IN ({ph})", chunk):
                by[r["customer_id"]]["accounts"].append(r)
            for r in self._q(f"SELECT * FROM loans WHERE customer_id IN ({ph})", chunk):
                by[r["customer_id"]]["loans"].append(r)
            for r in self._q(f"SELECT * FROM credit_cards WHERE customer_id IN ({ph})", chunk):
                by[r["customer_id"]]["card"] = r
            for r in self._q(f"SELECT customer_id,txn_date,amount,direction,category,merchant FROM transactions "
                             f"WHERE customer_id IN ({ph}) AND txn_date >= ?", chunk + [txn_since]):
                by[r["customer_id"]]["txns"].append(r)
            for r in self._q(f"SELECT customer_id,event_date,event_type FROM digital_events "
                             f"WHERE customer_id IN ({ph}) AND event_date >= ?", chunk + [evt_since]):
                by[r["customer_id"]]["events"].append(r)
            for r in self._q(f"SELECT customer_id,campaign_date,product,channel,outcome FROM campaign_history "
                             f"WHERE customer_id IN ({ph}) AND campaign_date >= ?", chunk + [camp_since]):
                by[r["customer_id"]]["campaigns"].append(r)
        return by

    def close(self) -> None:
        self.conn.close()

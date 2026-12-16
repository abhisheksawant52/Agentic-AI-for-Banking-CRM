"""Deterministic synthetic bank generator.

Each customer gets hidden *latent needs* (e.g. "needs a personal loan soon"). Those
needs leak into observable behaviour (a big wedding spend, EMI-calculator visits, a
loan that is about to close ...) - but with noise, and with look-alike "false alarm"
customers who show the same signals without the need. The agent never sees the
latent flags; they are written to a separate CSV used only by the offline evaluation.
"""
from __future__ import annotations

import csv
import json
import math
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from ..config import BANK_NAME
from ..domain.catalog import PRODUCT_SEED
from ..domain.eligibility import emi_for
from ..domain.formatting import month_end

SCHEMA = Path(__file__).with_name("schema.sql")

RMS = [("RM001", "Neha Kapoor", "Mumbai - BKC", "Mumbai"),
       ("RM002", "Arvind Rao", "Bengaluru - Indiranagar", "Bengaluru"),
       ("RM003", "Sana Qureshi", "Delhi - Connaught Place", "Delhi"),
       ("RM004", "Vivek Nair", "Hyderabad - Banjara Hills", "Hyderabad"),
       ("RM005", "Pooja Deshmukh", "Pune - Koregaon Park", "Pune")]

FIRST_M = ["Rohan", "Arjun", "Vikram", "Amit", "Rahul", "Karan", "Sanjay", "Manish", "Nikhil", "Aditya",
           "Rajesh", "Suresh", "Anil", "Deepak", "Varun", "Siddharth", "Kunal", "Harsh", "Pranav", "Ishaan",
           "Mohit", "Gaurav", "Tarun", "Naveen", "Imran", "Faisal", "Gurpreet", "Jaspreet", "Ramesh", "Prakash"]
FIRST_F = ["Priya", "Anjali", "Neha", "Pooja", "Sneha", "Kavita", "Divya", "Meera", "Ananya", "Isha",
           "Shweta", "Ritu", "Nisha", "Swati", "Aarti", "Deepa", "Lakshmi", "Sunita", "Radhika", "Tanvi",
           "Aisha", "Fatima", "Simran", "Harpreet", "Jyoti", "Rekha", "Shalini", "Pallavi", "Komal", "Bhavna"]
LAST = ["Sharma", "Verma", "Gupta", "Mehta", "Patel", "Shah", "Iyer", "Nair", "Reddy", "Rao", "Singh", "Kapoor",
        "Malhotra", "Joshi", "Desai", "Kulkarni", "Bose", "Chatterjee", "Banerjee", "Das", "Khan", "Ansari",
        "Agarwal", "Jain", "Bhatia", "Chopra", "Menon", "Pillai", "Yadav", "Mishra", "Pandey", "Saxena",
        "Thakur", "Naidu", "Gill", "Sethi", "Bhat", "Hegde", "Kamath", "Trivedi"]

CITY_LANG = {
    "Mumbai": [("en", .60), ("hi", .35), ("mr", .05)], "Delhi": [("hi", .60), ("en", .40)],
    "Bengaluru": [("en", .85), ("kn", .15)], "Hyderabad": [("en", .70), ("te", .20), ("hi", .10)],
    "Pune": [("en", .60), ("mr", .20), ("hi", .20)], "Chennai": [("en", .70), ("ta", .30)],
    "Kolkata": [("en", .70), ("bn", .20), ("hi", .10)], "Ahmedabad": [("en", .50), ("gu", .20), ("hi", .30)],
    "Jaipur": [("hi", .70), ("en", .30)], "Lucknow": [("hi", .80), ("en", .20)],
}
CITY_W = {"Mumbai": 16, "Delhi": 14, "Bengaluru": 14, "Hyderabad": 10, "Pune": 9, "Chennai": 9,
          "Kolkata": 8, "Ahmedabad": 7, "Jaipur": 6, "Lucknow": 5}
EMPLOYERS = ["Infosys-like IT Services", "Orion Software", "Delta Pharma", "Metro Logistics", "Sunrise Retail",
             "Apex Consulting", "Civic Hospitals Group", "Horizon Telecom", "Bluechip Manufacturing", "State Utilities Board"]
OCCUPATIONS = {"salaried": ["Software Engineer", "Manager", "Analyst", "Teacher", "Accountant", "Sales Executive"],
               "self_employed": ["Shop Owner", "Contractor", "Trader", "Restaurant Owner", "Distributor"],
               "professional": ["Doctor", "Chartered Accountant", "Architect", "Lawyer", "Consultant"]}
OTHER_LENDERS = ["Zenith Finance", "Orbit Housing Finance", "Nimbus Bank", "Crest Capital"]

SPEND_W = {"groceries": .22, "dining": .12, "shopping": .14, "utilities": .10, "fuel": .08, "entertainment": .06,
           "travel": .05, "medical": .03, "education": .05, "electronics": .03, "cash_withdrawal": .06,
           "home_improvement": .02, "jewellery": .01}
MERCHANTS = {
    "groceries": ["FreshBasket", "DailyMart", "GreenGrocer"], "dining": ["Spice Route", "CafeNova", "Urban Tadka"],
    "shopping": ["TrendHub", "StyleStreet", "MegaMall"], "utilities": ["PowerGrid", "CityWater", "FiberNet"],
    "fuel": ["Petro1", "FuelPoint"], "entertainment": ["CineMax", "StreamNow"],
    "travel": ["SkyJet Airlines", "RailBook", "StayEasy Hotels"], "medical": ["CareClinic", "MediPlus Pharmacy"],
    "education": ["BrightMinds Academy", "LearnHub"], "electronics": ["GadgetWorld", "ElectroZone"],
    "cash_withdrawal": ["ATM"], "home_improvement": ["HomeNest", "BuildMart"], "jewellery": ["Gold Palace"],
    "wedding": ["Royal Banquets", "Shaadi Planners"], "rent": ["Landlord transfer"],
    "emi": ["EMI"], "cc_bill": ["Card payment"], "investment": ["SIP debit"],
    "salary": ["Salary credit"], "business_receipt": ["Customer receipts"],
}
EVENT_CATS = ["wedding", "medical", "education", "home_improvement", "travel", "electronics", "jewellery"]
EVENT_W = [.22, .14, .10, .20, .16, .12, .06]

CYCLES = 6


def _pick(rng: random.Random, pairs: list[tuple[Any, float]]) -> Any:
    return rng.choices([p[0] for p in pairs], [p[1] for p in pairs])[0]


def _outstanding(emi: float, rate: float, remaining: int) -> float:
    r = rate / 1200.0
    return emi * (1 - (1 + r) ** -remaining) / r if remaining > 0 else 0.0


def _segment(income: float, rng: random.Random) -> str:
    x = income * rng.uniform(0.9, 1.1)
    return "private" if x >= 350_000 else "priority" if x >= 150_000 else "affluent" if x >= 75_000 else "mass"


def _make_loan(rng: random.Random, income: float, score: int, kind: str, own: bool,
               remaining: int | None = None) -> dict[str, Any]:
    spec = {"home": ((30, 80), (8.3, 9.6), (180, 300)), "auto": ((5, 12), (8.8, 11.0), (48, 84)),
            "personal": ((3, 10), (11.0, 17.0), (24, 60)), "education": ((4, 9), (9.0, 11.5), (60, 120)),
            "gold": ((0.5, 2), (9.0, 12.0), (12, 18))}[kind]
    principal = round(income * rng.uniform(*spec[0]), -3)
    rate = round(rng.uniform(*spec[1]), 2)
    tenure = rng.randint(*spec[2])
    if remaining is None:
        remaining = tenure - rng.randint(1, max(2, tenure - 3))
    remaining = max(1, min(remaining, tenure - 1))
    emi = emi_for(principal, rate, tenure)
    p30 = 0.02 + max(0, 700 - score) / 900
    dpd = 0 if rng.random() > p30 else rng.choice([30, 30, 60, 90])
    return {"loan_type": kind, "lender": BANK_NAME if own else rng.choice(OTHER_LENDERS), "is_own_bank": int(own),
            "principal": principal, "outstanding": round(_outstanding(emi, rate, remaining), 0),
            "emi": round(emi, 0), "interest_rate": rate, "tenure_months": tenure,
            "remaining_months": remaining, "dpd_max_12m": dpd}


def generate(db_path: str | Path, n_customers: int = 1500, seed: int = 42,
             as_of: date | None = None) -> dict[str, Any]:
    rng = random.Random(seed)
    as_of = as_of or date.today()
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(db_path)
    conn.executescript(SCHEMA.read_text(encoding="utf-8"))

    iso = lambda days_ago: (as_of - timedelta(days=days_ago)).isoformat()   # noqa: E731

    conn.executemany("INSERT INTO relationship_managers VALUES (?,?,?)", [r[:3] for r in RMS])
    valid_till = month_end(as_of)
    for p in PRODUCT_SEED:
        conn.execute("INSERT INTO products VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            p["product_id"], p["family"], p["variant"], p["name"], p["min_amount"], p["max_amount"],
            p["rate_min"], p["rate_max"], p["tenure_min"], p["tenure_max"], p["fee_pct"],
            json.dumps(p["benefits_en"], ensure_ascii=False), json.dumps(p["benefits_hi"], ensure_ascii=False),
            p["campaign_en"], p["campaign_hi"]))

    cust_rows, acc_rows, card_rows, loan_rows = [], [], [], []
    txn_rows, evt_rows, camp_rows, label_rows = [], [], [], []
    used_names: set[tuple[str, str]] = set()

    for i in range(n_customers):
        cid = f"C{10001 + i}"
        rm_id, _, _, rm_city = RMS[i % len(RMS)]
        city = rm_city if rng.random() < 0.55 else _pick(rng, list(CITY_W.items()))
        gender = rng.choice(["M", "F"])
        while True:
            first = rng.choice(FIRST_M if gender == "M" else FIRST_F)
            last = rng.choice(LAST)
            if (first, last) not in used_names:
                used_names.add((first, last))
                break
        emp = _pick(rng, [("salaried", .62), ("self_employed", .25), ("professional", .13)])
        median = 65_000 if emp == "salaried" else 90_000
        income = rng.lognormvariate(math.log(median), 0.55 if emp == "salaried" else 0.70)
        income = float(round(min(max(income, 22_000), 650_000) / 500) * 500)
        age = int(rng.triangular(23, 62, 36))
        score = int(min(900, max(560, rng.gauss(735 + 12 * math.log10(income / 60_000) * 3, 62))))
        segment = _segment(income, rng)
        tenure_m = rng.randint(6, 180)

        # ------------------------------------------------ latent needs & triggers
        need_pl = rng.random() < 0.22
        need_cc = rng.random() < 0.12
        need_fd = rng.random() < 0.10
        trig = set(rng.sample(["life_event", "digital", "cash_stress", "closing", "income_up", "card_pressure"],
                              rng.choice([1, 2, 2, 3]))) if need_pl else set()
        noise_event = (not need_pl) and rng.random() < 0.07
        noise_browse = (not need_pl) and rng.random() < 0.06
        noise_card = (not need_pl) and rng.random() < 0.05
        if noise_card:
            trig.add("card_pressure")

        # ------------------------------------------------------------- loans
        loans: list[dict[str, Any]] = []
        for kind, p in (("home", .18 if income > 60_000 else .05), ("auto", .16), ("personal", .13),
                        ("education", .05), ("gold", .03)):
            if rng.random() < p:
                loans.append(_make_loan(rng, income, score, kind, rng.random() < .45))
        if need_pl and rng.random() < .25:
            ext = _make_loan(rng, income, score, "personal", False)
            ext["interest_rate"] = round(rng.uniform(13.5, 17.5), 2)
            ext["emi"] = round(emi_for(ext["principal"], ext["interest_rate"], ext["tenure_months"]), 0)
            ext["outstanding"] = round(_outstanding(ext["emi"], ext["interest_rate"], ext["remaining_months"]), 0)
            loans.append(ext)
        if "closing" in trig:
            kind = rng.choice(["auto", "personal"])
            loan = _make_loan(rng, income, score, kind, True, remaining=rng.randint(1, 2))
            loan["dpd_max_12m"] = 0
            loan["principal"] = round(income * rng.uniform(2, 4), -3)
            loan["emi"] = round(emi_for(loan["principal"], loan["interest_rate"], loan["tenure_months"]), 0)
            loan["outstanding"] = round(_outstanding(loan["emi"], loan["interest_rate"], loan["remaining_months"]), 0)
            loans.append(loan)
        while loans and sum(l["emi"] for l in loans) > 0.62 * income:
            loans.pop()
        has_home = any(l["loan_type"] == "home" for l in loans)

        # -------------------------------------------------------------- card
        has_card = rng.random() < (0.22 + (0.45 if income > 60_000 else 0.1))
        if need_cc and rng.random() < .85:
            has_card = False
        if "card_pressure" in trig:
            has_card = True
        card = None
        if has_card:
            limit = round(income * rng.uniform(1.5, 4.0), -4)
            pressured = "card_pressure" in trig
            util = rng.uniform(.65, .95) if pressured else max(0.02, rng.gauss(.25, .15))
            card = {"credit_limit": limit, "outstanding": round(limit * min(util, .98), 0),
                    "revolving": int(pressured or rng.random() < .10)}

        # ---------------------------------------------------------- accounts
        if "cash_stress" in trig:
            savings = income * rng.uniform(.05, .45)
        elif need_fd:
            savings = income * rng.uniform(8.5, 16)
        else:
            savings = income * min(14.0, max(.3, rng.lognormvariate(math.log(1.9), .7)))
        accs = [("savings", round(savings, 0), round(savings * rng.uniform(.8, 1.3), 0))]
        if emp != "salaried" and rng.random() < .5:
            cur = income * rng.uniform(.5, 2.5)
            accs.append(("current", round(cur, 0), round(cur * rng.uniform(.8, 1.2), 0)))
        p_fd = {"mass": .15, "affluent": .35, "priority": .55, "private": .70}[segment]
        if rng.random() < p_fd and not need_fd:
            fdv = income * rng.uniform(2, 12) * (2.5 if segment == "private" else 1)
            accs.append(("fd", round(fdv, -3), round(fdv, -3)))
        if rng.random() < {"mass": .05, "affluent": .22, "priority": .40, "private": .60}[segment]:
            mfv = income * rng.uniform(1, 8)
            accs.append(("mutual_fund", round(mfv, -3), round(mfv * rng.uniform(.9, 1.1), -3)))
        has_mf = any(a[0] == "mutual_fund" for a in accs)

        # ---------------------------------------------------- transactions
        def add(days_ago: int, amount: float, direction: str, category: str, merchant: str | None = None, _cid: str = cid):
            if days_ago < 0:
                return
            txn_rows.append((_cid, iso(days_ago), round(amount, 2), direction, category,
                             merchant or rng.choice(MERCHANTS.get(category, ["Misc"]))))

        sal_day = rng.randint(2, 26)
        stress_mult = 1.2 if "cash_stress" in trig else 1.0
        ratio = min(.75, max(.2, .8 - .14 * math.log(income / 25_000))) * rng.uniform(.85, 1.15) * stress_mult
        weights = dict(SPEND_W)
        if need_cc:
            weights["travel"] *= 4
            weights["dining"] *= 3
        cats = list(weights)
        rent = income * rng.uniform(.15, .28) if (not has_home and rng.random() < .35) else 0
        for k in range(CYCLES):
            base = 30 * k
            if emp == "salaried":
                if rng.random() > .02:
                    amt = income * rng.uniform(1.0, 1.02)
                    if "income_up" in trig and k <= 1:
                        amt *= rng.uniform(1.12, 1.25)
                    add(base + min(29, max(0, sal_day + rng.randint(-1, 1))), amt, "CR", "salary", "Employer payroll")
            else:
                n = rng.randint(3, 7)
                total = income * rng.uniform(1.3, 1.9) * rng.lognormvariate(0, .2)
                ws = [rng.expovariate(1) for _ in range(n)]
                for w in ws:
                    add(base + rng.randint(0, 29), total * w / sum(ws), "CR", "business_receipt")
            budget = income * ratio * rng.lognormvariate(0, .12)
            n = rng.randint(14, 30)
            ws = [rng.expovariate(1) for _ in range(n)]
            for w in ws:
                add(base + rng.randint(0, 29), budget * w / sum(ws), "DR", rng.choices(cats, [weights[c] for c in cats])[0])
            for ln in loans:
                add(base + min(29, max(0, 5 + rng.randint(-2, 2))), ln["emi"], "DR", "emi", ln["lender"] + " EMI")
            if card:
                due = card["outstanding"] * (rng.uniform(.04, .08) if card["revolving"] else rng.uniform(.4, 1.0))
                add(base + 18, due, "DR", "cc_bill")
            if has_mf:
                add(base + 8, income * rng.uniform(.04, .10), "DR", "investment")
            if rent:
                add(base + 3, rent, "DR", "rent")
        if "life_event" in trig or noise_event:
            cat = rng.choices(EVENT_CATS, EVENT_W)[0]
            mult = rng.uniform(.8, 2.5) if "life_event" in trig else rng.uniform(.45, 1.0)
            add(rng.randint(3, 40), income * mult, "DR", cat)

        # --------------------------------------------------- digital events
        n_login = int(min(30, max(0, rng.gauss(10 if age < 40 else 6, 4))))
        evts = [("login", rng.randint(0, 29)) for _ in range(n_login)]
        if "digital" in trig:
            evts += [("loan_page_view", rng.randint(0, 29)) for _ in range(rng.randint(2, 6))]
            if rng.random() < .75:
                evts += [("emi_calculator", rng.randint(0, 29)) for _ in range(rng.randint(1, 4))]
        elif noise_browse:
            evts += [("loan_page_view", rng.randint(0, 29)) for _ in range(rng.randint(1, 2))]
            if rng.random() < .3:
                evts.append(("emi_calculator", rng.randint(0, 29)))
        if need_cc and rng.random() < .7:
            evts += [("credit_card_page_view", rng.randint(0, 29)) for _ in range(rng.randint(1, 4))]
        if need_fd and rng.random() < .6:
            evts += [("invest_page_view", rng.randint(0, 29)) for _ in range(rng.randint(1, 3))]
        if rng.random() < .05:
            evts.append((rng.choice(["credit_card_page_view", "invest_page_view"]), rng.randint(0, 29)))
        for et, d in evts:
            evt_rows.append((cid, iso(d), et))

        # --------------------------------------------------------- campaigns
        contact_days = []
        if rng.random() < .40:
            for _ in range(rng.choice([1, 1, 2, 3])):
                d = rng.randint(5, 300)
                fam = _pick(rng, [("personal_loan", .5), ("credit_card", .3), ("fixed_deposit", .2)])
                out = _pick(rng, [("ignored", .68), ("responded", .14), ("declined", .10), ("converted", .08)])
                camp_rows.append((cid, iso(d), fam, rng.choice(["whatsapp", "sms", "call"]), out))
                contact_days.append(d)
        r = rng.random()
        if r < .12:
            contact_days.append(rng.randint(3, 12))          # touched very recently
        elif r < .60:
            contact_days.append(rng.randint(13, 120))
        last_contacted = iso(min(contact_days)) if contact_days else None

        cust_rows.append((
            cid, rm_id, first, last, gender, age, city, rng.choice(OCCUPATIONS[emp]),
            emp, rng.choice(EMPLOYERS) if emp == "salaried" else None, segment,
            "verified" if rng.random() < .96 else "pending", tenure_m,
            _pick(rng, CITY_LANG[city]), int(rng.random() < .78), int(rng.random() < .06),
            f"+91 9{rng.randint(1, 9)}XXXXX{rng.randint(100, 999)}", income, score, last_contacted))
        for t, b, a in accs:
            acc_rows.append((cid, t, b, a))
        if card:
            card_rows.append((cid, card["credit_limit"], card["outstanding"], card["revolving"]))
        for ln in loans:
            loan_rows.append((cid, ln["loan_type"], ln["lender"], ln["is_own_bank"], ln["principal"], ln["outstanding"],
                              ln["emi"], ln["interest_rate"], ln["tenure_months"], ln["remaining_months"],
                              ln["dpd_max_12m"]))
        conv = lambda need: int((need and rng.random() < .70) or rng.random() < .02)   # noqa: E731
        label_rows.append((cid, int(need_pl), int(need_cc), int(need_fd), conv(need_pl), conv(need_cc), conv(need_fd)))

    conn.executemany("INSERT INTO customers VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", cust_rows)
    conn.executemany("INSERT INTO accounts(customer_id,account_type,balance,avg_balance_3m) VALUES (?,?,?,?)", acc_rows)
    conn.executemany("INSERT INTO credit_cards VALUES (?,?,?,?)", card_rows)
    conn.executemany("INSERT INTO loans(customer_id,loan_type,lender,is_own_bank,principal,outstanding,emi,"
                     "interest_rate,tenure_months,remaining_months,dpd_max_12m) VALUES (?,?,?,?,?,?,?,?,?,?,?)", loan_rows)
    conn.executemany("INSERT INTO transactions(customer_id,txn_date,amount,direction,category,merchant) "
                     "VALUES (?,?,?,?,?,?)", txn_rows)
    conn.executemany("INSERT INTO digital_events(customer_id,event_date,event_type) VALUES (?,?,?)", evt_rows)
    conn.executemany("INSERT INTO campaign_history(customer_id,campaign_date,product,channel,outcome) "
                     "VALUES (?,?,?,?,?)", camp_rows)
    meta = {"as_of": as_of.isoformat(), "seed": str(seed), "bank_name": BANK_NAME,
            "n_customers": str(n_customers), "campaign_valid_till": valid_till.isoformat()}
    conn.executemany("INSERT INTO meta VALUES (?,?)", meta.items())
    conn.commit()
    conn.close()

    labels = db_path.with_suffix(".labels.csv")
    with labels.open("w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["customer_id", "need_pl", "need_cc", "need_fd", "converts_pl_30d", "converts_cc_30d", "converts_fd_30d"])
        w.writerows(label_rows)
    return {"db": str(db_path), "labels": str(labels), "customers": n_customers, "transactions": len(txn_rows),
            "events": len(evt_rows), "loans": len(loan_rows), "as_of": as_of.isoformat(), "seed": seed}

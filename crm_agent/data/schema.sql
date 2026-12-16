-- Synthetic core-banking / CRM schema for "Aurora Bank" (fictional).
-- The agent opens this database READ-ONLY; every query is also scoped to one RM.

CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT);

CREATE TABLE relationship_managers (
    rm_id  TEXT PRIMARY KEY,
    name   TEXT NOT NULL,
    branch TEXT NOT NULL
);

CREATE TABLE customers (
    customer_id        TEXT PRIMARY KEY,
    rm_id              TEXT NOT NULL REFERENCES relationship_managers(rm_id),
    first_name         TEXT NOT NULL,
    last_name          TEXT NOT NULL,
    gender             TEXT NOT NULL,
    age                INTEGER NOT NULL,
    city               TEXT NOT NULL,
    occupation         TEXT NOT NULL,
    employment_type    TEXT NOT NULL,            -- salaried | self_employed | professional
    employer           TEXT,
    segment            TEXT NOT NULL,            -- mass | affluent | priority | private
    kyc_status         TEXT NOT NULL,            -- verified | pending
    tenure_months      INTEGER NOT NULL,
    preferred_language TEXT NOT NULL,
    whatsapp_opt_in    INTEGER NOT NULL,
    dnd                INTEGER NOT NULL,
    phone_masked       TEXT NOT NULL,
    monthly_income     REAL NOT NULL,            -- declared
    credit_score       INTEGER NOT NULL,
    last_contacted     TEXT                      -- ISO date, NULL if never
);

CREATE TABLE accounts (
    account_id     INTEGER PRIMARY KEY,
    customer_id    TEXT NOT NULL REFERENCES customers(customer_id),
    account_type   TEXT NOT NULL,                -- savings | current | fd | rd | mutual_fund
    balance        REAL NOT NULL,
    avg_balance_3m REAL NOT NULL
);

CREATE TABLE credit_cards (
    customer_id  TEXT PRIMARY KEY REFERENCES customers(customer_id),
    credit_limit REAL NOT NULL,
    outstanding  REAL NOT NULL,
    revolving    INTEGER NOT NULL
);

CREATE TABLE loans (
    loan_id          INTEGER PRIMARY KEY,
    customer_id      TEXT NOT NULL REFERENCES customers(customer_id),
    loan_type        TEXT NOT NULL,              -- home | auto | personal | education | gold
    lender           TEXT NOT NULL,
    is_own_bank      INTEGER NOT NULL,           -- 0 = seen via bureau / bank statements
    principal        REAL NOT NULL,
    outstanding      REAL NOT NULL,
    emi              REAL NOT NULL,
    interest_rate    REAL NOT NULL,
    tenure_months    INTEGER NOT NULL,
    remaining_months INTEGER NOT NULL,
    dpd_max_12m      INTEGER NOT NULL
);

CREATE TABLE transactions (
    txn_id      INTEGER PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    txn_date    TEXT NOT NULL,
    amount      REAL NOT NULL,
    direction   TEXT NOT NULL,                   -- CR | DR
    category    TEXT NOT NULL,
    merchant    TEXT NOT NULL
);

CREATE TABLE digital_events (
    event_id    INTEGER PRIMARY KEY,
    customer_id TEXT NOT NULL REFERENCES customers(customer_id),
    event_date  TEXT NOT NULL,
    event_type  TEXT NOT NULL                    -- login | loan_page_view | emi_calculator | credit_card_page_view | invest_page_view
);

CREATE TABLE campaign_history (
    campaign_id   INTEGER PRIMARY KEY,
    customer_id   TEXT NOT NULL REFERENCES customers(customer_id),
    campaign_date TEXT NOT NULL,
    product       TEXT NOT NULL,                 -- product family
    channel       TEXT NOT NULL,
    outcome       TEXT NOT NULL                  -- converted | responded | ignored | declined
);

CREATE TABLE products (
    product_id   TEXT PRIMARY KEY,
    family       TEXT NOT NULL,
    variant      TEXT NOT NULL,
    name         TEXT NOT NULL,
    min_amount   REAL, max_amount REAL,
    rate_min     REAL, rate_max   REAL,
    tenure_min   INTEGER, tenure_max INTEGER,
    fee_pct      REAL,
    benefits_en  TEXT, benefits_hi TEXT,         -- JSON arrays
    campaign_en  TEXT, campaign_hi TEXT
);

CREATE INDEX idx_cust_rm       ON customers(rm_id);
CREATE INDEX idx_acc_cust      ON accounts(customer_id);
CREATE INDEX idx_loan_cust     ON loans(customer_id);
CREATE INDEX idx_txn_cust_date ON transactions(customer_id, txn_date);
CREATE INDEX idx_evt_cust_date ON digital_events(customer_id, event_date);
CREATE INDEX idx_camp_cust     ON campaign_history(customer_id, campaign_date);

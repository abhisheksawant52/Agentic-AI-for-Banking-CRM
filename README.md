# Banking CRM Agent

**A conversational, agentic assistant for a bank Relationship Manager (RM).** It answers requests like

> *"Find high-value customers likely to convert for a personal loan this month and generate personalized WhatsApp messages."*

by decomposing them into tool calls over a (synthetic) bank database, scoring customers for **value**, **eligibility** and
**likelihood to convert**, recommending the right product variant, and drafting **compliant, personalised WhatsApp copy** —
then explaining every decision and never sending anything without a human.

![Architecture - exported from draw.io, arrows animate](docs/architecture.drawio.svg)

<sub>Created in draw.io: [`docs/architecture.drawio`](docs/architecture.drawio) (source) · [`docs/architecture.drawio.svg`](docs/architecture.drawio.svg) (the export shown above: animated arrows, and it opens in draw.io as an editable diagram) · static fallback [`docs/img/architecture.png`](docs/img/architecture.png)</sub>

| Assignment deliverable | Where |
|---|---|
| Architecture diagram (draw.io, animated arrows) | [`docs/architecture.drawio`](docs/architecture.drawio) · GitHub-ready export [`docs/architecture.drawio.svg`](docs/architecture.drawio.svg) · live/real-time view: [`docs/architecture_live.html`](docs/architecture_live.html) |
| Execution flow, tool design, decisions, trade-offs | this README · deeper ADRs in [`docs/DECISIONS.md`](docs/DECISIONS.md) |
| Demo video script (≥ 3 use cases + trade-offs) | [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) · real transcripts in [`docs/sample_runs/`](docs/sample_runs) |
| Code: logic / tools / orchestration separated | [`crm_agent/domain`](crm_agent/domain) · [`crm_agent/tools`](crm_agent/tools) · [`crm_agent/agent`](crm_agent/agent) |
| Configuration file (LLM connection, policy, paths) | [`crm_agent.example.toml`](crm_agent.example.toml) · how it works: [§1.5](#15-configuration-config-file-environment-flags--and-connecting-an-llm) |
| Deploy on AWS (EC2 + ECS, Bedrock) | [`docs/DEPLOY_AWS.md`](docs/DEPLOY_AWS.md) · [`deploy/aws/`](deploy/aws) · summary in [§11](#11-deploy-on-aws) |
| Tests, CI, container | 140 tests · [`.github/workflows/ci.yml`](.github/workflows/ci.yml) · [`Dockerfile`](Dockerfile) · [`docker-compose.yml`](docker-compose.yml) |

---

## 1. How to run

### 1.1 Prerequisites

* **Python 3.10 or newer** — check with `python --version` (Windows: `py -3 --version`).
* Nothing else for the default mode: the core is standard-library only (Python 3.10 additionally uses the tiny `tomli` package, and only when you use a config file).
* Optional: an LLM (§1.5), Docker (§1.7), an AWS account (§11).

### 1.2 Install and run locally

You need Python 3.10 or newer and Git. No API key or database setup is required: the app creates sample customer data on the first run.

**Windows (PowerShell)**

```powershell
git clone https://github.com/abhisheksawant52/Agentic-AI-for-Banking-CRM.git
cd Agentic-AI-for-Banking-CRM
py -3 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -e .
python -m crm_agent
```

If PowerShell blocks virtual environment activation, run this once in the same window, then activate again:

```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

**macOS or Linux**

```bash
git clone https://github.com/abhisheksawant52/Agentic-AI-for-Banking-CRM.git
cd Agentic-AI-for-Banking-CRM
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python -m crm_agent
```

When the chat opens, paste this example request:

```
Find high-value customers likely to convert for a personal loan this month and generate personalized WhatsApp messages.
```

The first run creates a local synthetic database under `var/`. The app then shows a ranked customer list, reasons for the rankings, and WhatsApp message drafts. Type `/quit` to exit. To start it again later, open a terminal in the project folder, activate the virtual environment (`.venv\\Scripts\\Activate.ps1` on Windows or `source .venv/bin/activate` on macOS/Linux), and run `python -m crm_agent`.

### 1.3 Recommended — virtual environment, tests, `crm-agent` command

```bash
# macOS / Linux
python3 -m venv .venv && source .venv/bin/activate
# Windows PowerShell   (if activation is blocked:  Set-ExecutionPolicy -Scope Process Bypass)
python -m venv .venv; .\.venv\Scripts\Activate.ps1
# Windows cmd
python -m venv .venv && .venv\Scripts\activate.bat

pip install -e ".[dev]"          # pytest, ruff, cfn-lint.  Add ,llm for the direct API or ,aws for Amazon Bedrock:  ".[dev,aws]"
python -m pytest                 # 140 tests, ~15 s, no network, no credentials
crm-agent                        # same as `python -m crm_agent`
```

### 1.4 What to type, and every command

| In the chat, type… | What happens |
|---|---|
| the headline request (above) | 9 tools run: retrieve → features → value → eligibility → propensity → shortlist → recommend → write → compliance |
| `Why is #1 ranked on top?` | 1 tool; explains from stored scores, no recomputation |
| `Why isn't <a customer's name> on the list?` | tells you which stage dropped them and why |
| `Regenerate the messages in Hindi for the top 3, more formal, no emojis.` | 2 tools, only those 3 drafts change |
| `Now only salaried customers in Mumbai, top 5` / `Make it top 5` / `Rank them by expected revenue` | re-plans only what the change invalidates |
| `Which salaried customers should I pitch a credit card this week? Top 5, with WhatsApp messages.` | another product, filters, horizon |
| `Tell me about <name>` | 360° snapshot |
| `Export the drafts` | `var/outbox/outreach_<RM>_<timestamp>.csv` and `.json`, status `PENDING_RM_APPROVAL` |

Chat commands: `/trace` (show plan + trace each turn) · `/state` · `/tools` · `/reset` · `/help` · `/quit`.

| Command | Purpose |
|---|---|
| `python -m crm_agent` · `chat [--resume <session-id>]` | interactive chat; sessions are saved, so you can resume |
| `ask "request 1" "request 2"` | run one or more requests as a single conversation, print, exit |
| `demo [--scenario headline\|conversation\|cross_product\|safety\|all] [--save DIR]` | the scripted demo scenarios |
| `seed [--customers N] [--seed S] [--as-of YYYY-MM-DD]` | regenerate the synthetic bank |
| `config [--test-llm]` | show the effective configuration and where each value came from; optionally verify the LLM connection |
| `eval` · `tools` | scorecard sanity check · print tool contracts |
| `live [--port 8765]` · `diagram [--export-svg]` | real-time architecture view · regenerate the draw.io files |

Global flags go **before** the subcommand: `--config FILE` · `--llm auto|anthropic|bedrock|offline` · `--rm RM001…RM005` (act as another RM; each has their own 300-customer book) · `--db PATH` · `--trace`.
Example: `python -m crm_agent --trace --rm RM002 ask "Find the top 3 customers for a fixed deposit"`.

### 1.5 Configuration: config file, environment, flags — and connecting an LLM

Settings are layered; **highest priority first: command-line flag → environment variable → config file → built-in default**.

```bash
cp crm_agent.example.toml crm_agent.toml     # auto-detected in the current directory (git-ignored); every option is documented inside
python -m crm_agent config                   # effective settings + the source of each value (secrets are never printed)
python -m crm_agent config --test-llm        # one tiny billed request: verifies credentials, region and model id
```
Other ways to point at a file: `--config FILE`, `CRM_CONFIG=/path/file.toml`, or `CRM_CONFIG_TOML='<toml text>'` (inline; handy for ECS/Kubernetes secret stores). Relative paths inside the file resolve against the file's directory.

| Provider (`llm.provider`, `CRM_LLM`, `--llm`) | Behaviour |
|---|---|
| `offline` | no LLM: rule-based planner + template writer (English, Hindi). Deterministic. Always works. |
| `auto` *(default)* | direct API **only if** a key and a model id are both found, otherwise offline. Never picks Bedrock implicitly. |
| `anthropic` | direct Messages API; fails loudly if misconfigured |
| `bedrock` | Amazon Bedrock with the AWS credential chain (instance/task role, SSO, profile); no API key stored anywhere |

**Direct API** — `pip install -e ".[llm]"`, then either environment variables…

```bash
export ANTHROPIC_API_KEY=...             # PowerShell: $env:ANTHROPIC_API_KEY="..."
export CRM_LLM_MODEL=<your model id>     # no default in the code on purpose: it is deployment configuration
python -m crm_agent --llm anthropic
```
…or the config file (the file names where the secret lives; it can never contain one):

```toml
[llm]
provider = "anthropic"
model = "<your model id>"
timeout_s = 60
max_retries = 2

[llm.anthropic]
api_key_env = "ANTHROPIC_API_KEY"        # NAME of the variable holding the key
# api_key_file = "/run/secrets/llm_key"  # or a secret file (Docker/Kubernetes/ECS mounts); wins over the variable
```

**Amazon Bedrock** — `pip install -e ".[aws]"`, enable the model in the Bedrock console, make sure your AWS credentials work (`aws configure`, SSO, or a role), then:

```toml
[llm]
provider = "bedrock"
model = "anthropic.<your model id>"

[llm.bedrock]
region = "us-east-1"
# profile = "my-sso-profile"             # local use only; leave unset on EC2/ECS
```
```bash
python -m crm_agent config --test-llm    # prints "LLM test OK" or the exact failure
```

The file can also hold business policy overrides (`[policy]`: value threshold, likelihood floor, contact-gap days, underwriting limits, message length …), the default RM and top-N, and the data directory.
It is **validated strictly**: unknown settings, wrong types, out-of-range values and any literal secret are rejected with a precise message, so a typo can't silently change behaviour.
Any LLM failure at run time (bad credentials, throttling, refusal, bad JSON) degrades that one step to offline behaviour and says so in the answer's *Notes*.

### 1.6 Real-time architecture view

```bash
python -m crm_agent live            # terminal A  ->  http://127.0.0.1:8765   (tails var/trace.jsonl)
python -m crm_agent                 # terminal B  ->  chat; watch terminal A's diagram light up
```
No server? Open `docs/architecture_live.html` for a sample flow, or load a recorded `trace.jsonl`.

### 1.7 Docker

```bash
docker compose build
docker compose up -d live                       # live view on http://localhost:8765
docker compose run --rm agent                   # interactive chat (shares the trace volume with `live`)
docker compose run --rm agent demo              # scripted scenarios
docker compose run --rm -e CRM_LLM=offline agent ask "Find the top 3 customers for a credit card this week"
docker compose down -v                          # also deletes the data volume (fresh synthetic bank next time)
```
LLM settings pass through from your shell (`CRM_LLM`, `CRM_LLM_MODEL`, `ANTHROPIC_API_KEY`, `CRM_AWS_REGION`, …); to use a config file mount it and set `CRM_CONFIG`.
The image includes the Bedrock extra; build a smaller direct-API-only image with `--build-arg LLM_PKG="anthropic>=1.0"`. (The image build is not exercised in my build environment — see §8.)

### 1.8 Troubleshooting

| Symptom | Fix |
|---|---|
| `python: command not found` | use `python3` (macOS/Linux) or `py -3` (Windows) |
| `error: The 'anthropic' package is not installed` | `pip install -e ".[llm]"` (or `".[aws]"` for Bedrock), or run with `--llm offline` |
| `error: Unknown RM id` | valid ids in the sample data are `RM001` … `RM005` |
| `error: <file>: unknown setting 'llm.xyz'` | typo in the config file; `python -m crm_agent config` shows what was loaded |
| Notes say `LLM planner unavailable (…)` | the LLM call failed and the agent fell back to offline mode — run `config --test-llm` for the exact reason |
| `₹` or Hindi shows as `?` on Windows | use Windows Terminal (or a font with those glyphs); the app already emits UTF-8 |
| You want fresh data | `python -m crm_agent seed` (or delete `var/`) |
| Live view stays empty | start the agent *after* `live`, and make sure both use the same `CRM_VAR_DIR`/config; use `--port` if 8765 is taken |

---

## 2. What it does — one request, end to end

```
RM> Find high-value customers likely to convert for a personal loan this month and generate personalized WhatsApp messages.

Personal Loan | next 30 days | Whatsapp | high-value only
Funnel: 300 in your book -> 183 contactable -> 69 high-value -> 58 eligible -> 19 above 8% likelihood -> top 10

 #  Customer          Tier      P(conv)  Offer                                        Product
 1  Harpreet Pillai   Platinum     45%   up to ₹25 lakh @ 10.74%, EMI ₹64,299 x 48m   Aurora Instant Personal Loan
 2  Swati Gill        Gold         45%   up to ₹4.3 lakh @ 9.5%                       Aurora Loan Against FD
 ...
#1 Harpreet Pillai (C10511) | Platinum | P(convert) 45% | expected annual value ₹45,020
   Why now: Large electronics spend (~2.1x monthly income) 15 days ago; Existing loan with us closes
            in ~30 days (proven repayer, EMI headroom frees up); Salary credited with us in 6 of 6 months
   WhatsApp draft [template, en, compliance OK]
   | Hi Harpreet 👋, this is Neha Kapoor from Aurora Bank.
   |
   | Congratulations on nearly completing your loan with us! You have a pre-approved *Aurora Instant
   | Personal Loan* of up to ₹25 lakh at rates starting 10.74% p.a. EMI from about ₹64,299/month for 48 months.
   | • Instant digital disbursal  • Minimal paperwork for existing customers
   | Processing fee 50% off till month-end.
   | Reply YES and I'll call you with a personalised quote.
   | T&C apply. Reply STOP to opt out.
```

Notice what is *not* in the message: the electronics purchase, balances, credit score. Personalisation uses privacy-safe **themes**
("loan nearly completed"), never raw data. Each customer also gets a *why now*, *watch-outs*, an attach-on (credit protection) and a
cross-sell ("Credit Card 38%"). Follow-ups keep working on the same state:

```
RM> Why is #1 ranked on top?                                 -> 1 tool:  explain_customer          (no recomputation)
RM> Why isn't Faisal Trivedi on the list?                    -> "fails eligibility policy: credit score below 700"
RM> Regenerate the messages in Hindi for the top 3, more formal, no emojis.
                                                             -> 2 tools: generate_messages > compliance_gate
RM> Now only salaried customers in Mumbai, top 5             -> re-plans from search_customers down
RM> Export the drafts                                        -> CSV + JSON, status PENDING_RM_APPROVAL
```

Full, unedited transcripts of four scenarios are in [`docs/sample_runs/`](docs/sample_runs).

---

## 3. Architecture

![Architecture while running](docs/img/architecture_running.png)
*Same diagram mid-run (`architecture_live.html?autoplay=1`): amber = running, green = done. The arrows are animated.*

```mermaid
flowchart LR
  RM([Relationship Manager]) --> CLI["CLI / chat"]
  CLI --> P["1 Intent Planner<br/>LLM structured JSON or rules"]
  P --> R["2 Reconcile<br/>patch params, invalidate stale artifacts"]
  R --> PB["3 Plan Builder<br/>backward chaining over tool contracts"]
  PB --> EX["4 Executor"]
  EX <--> CR["5 Critic<br/>relax, repair, halt"]
  EX --> T[["Tool layer: 12 tools<br/>requires / provides / params"]]
  T --> DB[("CRM DB<br/>read-only, RM-scoped")]
  T -.-> LLM["LLM provider (optional)"]
  T --> DOM["Domain logic<br/>pure functions"]
  T --> OB["Outbox<br/>pending RM approval"]
  R <--> S[("Session state<br/>params, artifacts, memo")]
  T <--> S
  S --> RESP["6 Responder"] --> RM
  EX --> TR["Trace JSONL"] --> LIVE["Live view"]
```

**Three layers with hard boundaries** (enforced by imports and tests):

| Layer | Package | Rule |
|---|---|---|
| **Domain logic** | `crm_agent/domain` | Pure functions: features, value score, eligibility, scorecards, recommender, compliance rules, message composer. No I/O, no LLM, no DB. |
| **Tools** | `crm_agent/tools` | Thin adapters with a *declared contract*. They fetch data, call domain functions, write artifacts. |
| **Orchestration** | `crm_agent/agent` | Planner → reconcile → plan builder → executor ⇄ critic → responder. Knows nothing about loans or WhatsApp. |

Support: `data/` (generator + read-only RM-scoped repository), `llm/` (provider-neutral interface + adapter), `viz/` (diagram), `cli.py`.

### Animated, real-time diagram

* **`docs/architecture.drawio`** — the draw.io source. All 19 edges carry `flowAnimation=1`, so the arrows move when you open it in draw.io desktop or <https://app.diagrams.net>.
  Required flows are long dashes; the optional LLM path is pink dots.
* **`docs/architecture.drawio.svg`** — the same diagram **exported by draw.io** (light theme, opaque background, ~100 KB, no scripts), which is what the README embeds.
  GitHub does not render `.drawio` files, but it does render SVG, and browsers play the CSS animation inside SVG images, so the arrows should flow in the README too
  (static viewers show the still diagram). The file embeds a copy of the diagram, so **opening it in draw.io gives you the editable original**.
  To open the source straight from GitHub: `https://app.diagrams.net/?url=<raw URL of docs/architecture.drawio>`.
* **Real time** — `python -m crm_agent live` serves the same diagram and **tails `var/trace.jsonl` over Server-Sent Events**; every plan,
  tool step, critic decision and re-plan lights up the matching node and arrows as it really happens (with a paced queue so a 200 ms run is still watchable).
  *Replay last turn* and *Load trace…* let you re-play recordings; `docs/architecture_live.html` is the standalone, no-server version.
* All three are generated from one definition ([`viz/layout.py`](crm_agent/viz/layout.py)); tests assert the diagram's tools equal the registry's tools,
  every edge is anchored on its boxes, the committed `.drawio` is current, and the committed `.drawio.svg` embeds the same diagram, so the picture cannot drift from the code.

```bash
python -m crm_agent diagram                  # rewrite docs/architecture.drawio + architecture_live.html from layout.py
python -m crm_agent diagram --export-svg     # also re-export docs/architecture.drawio.svg with draw.io desktop (DRAWIO_BIN to point at it)
```
Prefer drawing by hand? Edit `docs/architecture.drawio.svg` in draw.io and *File → Save* (it stays an SVG with the diagram embedded).

---

## 4. Execution flow

```mermaid
sequenceDiagram
  actor RM
  participant O as Orchestrator
  participant P as Planner (LLM or rules)
  participant S as Session state
  participant B as Plan builder
  participant E as Executor
  participant T as Tools
  participant C as Critic
  RM->>O: utterance
  O->>P: parse(utterance, session)
  P-->>O: Intent (goals, param patch, customer references)
  O->>S: apply patch, invalidate artifacts made stale
  O->>B: build(goals, cached artifacts)
  B-->>O: minimal ordered steps
  loop each step
    O->>E: run(step)
    E->>T: tool.run(ctx), inputs checked against the contract
    T-->>S: artifacts
    E->>C: review(result)
    C-->>E: extra steps / notes / halt
  end
  O-->>RM: answer + drafts (never auto-sent)
```

1. **Understand.** The planner turns text into an `Intent`: *goals* (`shortlist`, `messages`, `explanation`, `export`, `profile` …), a *parameter patch*
   (only what the RM said or changed), and *customer references* ("#2", "top 3", a name). Both planners emit the same object and pass one `sanitize()` boundary.
2. **Reconcile.** The patch is applied to session params. Each tool declares which params it is sensitive to, so the registry computes which cached artifacts became stale (transitively).
3. **Decompose.** The plan builder chains **backwards from the goal over `requires`/`provides`**, stopping at anything already cached → the *minimal* plan.
4. **Act.** The executor runs steps, enforces the contract, times and traces each one, isolates failures. After every step the **critic** may add steps, add notes or halt.
5. **Respond.** The responder renders artifacts (never recomputes). State and trace are persisted.

### Task decomposition = backward chaining over tool contracts

| The RM says | Plan that actually runs |
|---|---|
| the headline request | `search_customers > build_features > score_value > check_eligibility > score_propensity > select_shortlist > recommend_products > generate_messages > compliance_gate` (9) |
| "Why is #1 ranked on top?" | `explain_customer` (1) |
| "Regenerate in Hindi for the top 3, more formal" | `generate_messages > compliance_gate` (2, scoped to 3 customers) |
| "Make it top 5" | `select_shortlist > recommend_products > generate_messages > compliance_gate` (4: features and scores are reused) |
| "Rank them by expected revenue" | `select_shortlist` (1) |
| "Only Mumbai" | all 9 (a filter change invalidates everything from `candidates` down) |
| "Export the drafts" (before any messages exist) | `recommend_products > generate_messages > compliance_gate > export_drafts` |

### State and context handling

| State | Holds | Why separate |
|---|---|---|
| `params` + `explicit` | what the RM is asking for; *which parameters the RM actually said* | the critic may relax only defaults, never explicit constraints |
| `artifacts` | tool outputs (candidates, features, scores, shortlist, drafts …) | working memory: follow-ups reuse it; invalidated by param sensitivity |
| `customer_prefs` | "Hindi for Priya only" | per-customer overrides must not leak into global params |
| `memo` | generated message text keyed by its full inputs | unchanged drafts are not rewritten (consistency, and LLM cost) |

Plain JSON → `chat --resume <id>` restores a session with its shortlist and drafts.

---

## 5. Tool design

Every tool declares `requires` (artifacts it reads), `provides` (what it writes) and `params` (conversation parameters it depends on).
`python -m crm_agent tools` prints them.

| Tool | requires → provides | Does |
|---|---|---|
| `search_customers` | – → `candidates` | RM-scoped SQL filter, then **contactability policy**: channel consent, DND, KYC, contact-frequency cap. Records *why* each excluded customer was excluded. |
| `build_features` | candidates → `features` | 6 months of transactions, balances, loans, card, digital events, campaign history → 66 behavioural features (salary regularity/growth, life-event spend, EMI burden/FOIR, utilisation, intent signals, fatigue). |
| `score_value` | features → `value_scores` | 0–100 from balances (35%), income (30%), product depth (15%), tenure (10%), primary-bank behaviour (10%); tier + high-value flag. |
| `check_eligibility` | features → `eligibility` | Underwriting policy (KYC, age at maturity, score ≥ 700, delinquency, income, **FOIR ≤ 50% after the new EMI**), sizes amount/rate/tenure/EMI; falls back to a *secured* offer (loan against FD). |
| `score_propensity` | features → `propensity` | Explainable scorecard: P(convert in 30 days), rescaled to the horizon; reason codes for and against. |
| `select_shortlist` | candidates, features, value, eligibility, propensity → `shortlist` | Applies the bars, ranks, keeps top N, **records why everyone else was dropped**, reports shortfall diagnostics to the critic. |
| `recommend_products` | shortlist, features, eligibility → `recommendations` | Variant by ordered rules (instant pre-approved / top-up / loan transfer + top-up / loan against FD), attach-ons, cross-sell. |
| `generate_messages` | shortlist, recommendations, features → `message_drafts` | LLM writer (grounded facts only) or deterministic composer; per-customer language/tone; memoised; accepts repair feedback. |
| `compliance_gate` | message_drafts, features → `messages` | **Mandatory.** See §6. |
| `explain_customer` | shortlist → `explanation` | Reads stored artifacts: value components, every fired rule with weight, eligibility, exclusion reason. |
| `export_drafts` | messages, … → `export` | CSV + JSON audit file, `PENDING_RM_APPROVAL`. |
| `customer_profile` | – → `profile` | 360° snapshot; eligibility/propensity for all products. |

**Adding a capability** is a registration, not a rewrite:

```python
class ScoreChurnRisk(Tool):
    name = "score_churn_risk"
    requires = ("features",)
    provides = ("churn_risk",)
    params = ("horizon",)
    def run(self, ctx):
        ...                                   # read ctx.artifact("features"), return ToolResult({"churn_risk": ...}, "summary")
registry.register(ScoreChurnRisk())           # planning, invalidation and tracing work immediately
```
A new **product** is a `Scorecard` (rules + weights) + a catalogue row + a message-template entry; nothing else changes.

### LLM usage (and where it is deliberately *not* used)

| Used for | Not used for |
|---|---|
| Intent parsing: free text → schema-constrained JSON (`output_config.format`) | Choosing tools/ordering (deterministic, auditable, testable) |
| Writing message copy from *facts* in any language | Scores, eligibility, offer sizing, compliance verdicts |

Outputs are validated (`sanitize()`), failures fall back (planner → rules, writer → templates), and refusals/truncation/invalid JSON are handled.

---

## 6. Domain logic & guardrails

**Likelihood — explainable scorecards.** `log-odds = intercept + Σ weights of fired rules`, `P = sigmoid(·)`, e.g. personal loan:

| Signal | Weight | | Headwind | Weight |
|---|---|---|---|---|
| EMI-calculator use ≥ 2× in 30d | +1.5 | | EMIs ≥ 50% of income | −1.3 |
| Large one-off spend (≥ 1× income) in 45d | +1.2 | | Declined a loan offer in 90d | −1.0 |
| Own loan closing within 60 days | +1.0 | | ≥ 6 months of income idle in savings | −0.9 |
| Loan pages viewed ≥ 3× | +1.0 | | Ignored ≥ 2 offers / contacted in 30d | −0.7 / −0.5 |
| High card utilisation / pays > 13% elsewhere | +0.7 / +0.5 | | … | |

Every fired rule is shown to the RM in plain language. Horizon scaling: `p_h = 1 − (1 − p30)^(h/30)`.

**Compliance is code, not a prompt.** The writer is treated as untrusted; `compliance_gate` blocks a draft unless it has the opt-out and T&C lines, names the bank,
is in the requested language, is ≤ 700 chars, has no guarantee/pressure language, no credit-score/debt/health/balance references, no PII patterns, and —
the key one — **every rupee amount, percentage and tenure in the text matches a figure from the approved offer or catalogue** (`₹8.5 lakh` ≡ `₹8,50,000`; an invented `6.99%` is blocked).
Blocked drafts go back to the writer with the violations (max 2 repairs) and then to the template composer. Consent, DND, KYC and contact-frequency are checked at search time **and again** at the gate.

**Privacy and control by construction**

* The database is opened `mode=ro`; every query is parameterised and **scoped to the RM** inside the repository (tested: another RM's customers cannot be fetched by id).
* The LLM receives only first name, language, tone and the sized offer (no id, phone, balances, scores), plus the RM's own text for planning.
* There is **no send tool**. Output is a draft with status `PENDING_RM_APPROVAL`; the RM reviews and sends.

---

## 7. Key design decisions

Full ADRs with alternatives: [`docs/DECISIONS.md`](docs/DECISIONS.md).

| # | Decision | Why (alternative rejected) |
|---|---|---|
| 1 | **Plan-and-execute with a deterministic planner**; LLM only for NLU and copy | Reproducible, auditable, cheap, testable. A free-running tool-calling loop is more flexible but non-deterministic and harder to certify in a regulated workflow. |
| 2 | **Backward chaining over `requires/provides`** | Minimal plans, free caching, new tools plug in without touching the orchestrator. Hand-written per-intent plans don't scale. |
| 3 | **Params vs artifacts, invalidation by declared sensitivity** | Correct incremental recomputation without a dependency-tracking framework. |
| 4 | **Explainable scorecards**, not a black-box model | RMs need reasons; no real labels exist here; a `PropensityModel` seam allows a trained model later. |
| 5 | **Compliance gate + numeric grounding** | Prompts can't guarantee behaviour; code can. |
| 6 | **Offline-first, provider-neutral LLM interface; strict, layered config file** | Runs anywhere, reviewer needs no key, outages degrade instead of failing. Direct API and Amazon Bedrock are two adapters behind one method; secrets are referenced, never stored in the file. |
| 7 | **Critic separated from executor** | Adaptive behaviour (relax defaults, repair drafts, halt early) is visible and testable in one place. |
| 8 | **Single diagram definition → draw.io + live view** | Docs that cannot drift (tests enforce it). |
| 9 | **Standard-library core** | Tiny supply-chain and image surface. |

---

## 8. Trade-offs and limitations (read these)

* **The propensity weights are expert priors**, not fitted. The `eval` command reports AUC ≈ 0.79–0.83 and a 3.5–6.6× top-decile lift, but against **labels from the same simulator that generated the data**: it validates the plumbing and gives CI a regression number, it is *not* evidence of real-world accuracy.
* **Data is synthetic** (1,500 customers, ~235k transactions, seed 42). Transactions are not ledger-consistent with balances. Revenue-per-product constants used for expected value are illustrative.
* **The LLM paths (direct API and Amazon Bedrock) were verified against a scripted stand-in model, stubbed SDK clients and the installed SDK's real signatures/exceptions — not against a live API.** I had no API or AWS credentials in the build environment. The request shape, provider construction from config, credential/region/package failures, refusal/truncation/JSON/connection/status-error handling and all fallbacks are unit-tested; a first live run (`config --test-llm`) should be treated as an integration test.
* **The rule-based planner is regex NLU** — good for the supported phrasings, conservative otherwise (it asks/shows help rather than guess). The LLM planner covers free-form language.
* **Offline writer: English and Hindi only.** Other languages need the LLM writer; offline mode says so and uses English.
* **A fixed tool catalogue** can't answer exploratory analytics ("why did conversions drop?"). The right extension is an analysis tool/sub-agent exposed *as one more tool*.
* **WhatsApp Business rules**: proactive messages must use pre-approved templates; these drafts are template *candidates* for the RM. No BSP integration is built.
* **Single process, SQLite, in-memory sessions.** Features for an RM's book (~300 customers) take ≈ 0.2 s; a bank-wide run needs a feature store (see §9). Session JSON contains customer features — encrypt and TTL it in production.
* **Not executed in my environment:** the Docker image build (daemon not running; compose file validated with `docker compose config` only), the GitHub Actions workflow, and any **AWS deployment** (the CloudFormation template passes `cfn-lint`, its user data is syntax-checked and its generated config is loaded by the real loader, the ECS task definition is checked against the AWS CLI's skeleton — but nothing was deployed). Local checks: 140 tests + `ruff` on Python 3.12; CI covers 3.10/3.11.

---

## 9. Production path (what I would change, in order)

1. **API + identity** — wrap `CRMAgent.handle` in a stateless service; derive `rm_id` from SSO claims; sessions in Redis/Postgres (encrypted, TTL).
2. **Data** — repository over a warehouse/read-replica; precomputed features in a feature store with point-in-time correctness; same `Repository` interface.
3. **Model** — train on real campaign outcomes (uplift/propensity), keep the scorecard as challenger and as the explanation layer; register models; shadow → A/B with a **holdout** to measure incremental conversion, not just response.
4. **Observability** — `trace.jsonl` events map 1:1 to OpenTelemetry spans (one per step; attributes `tool`, `ms`, artifacts); dashboards on turn latency, LLM tokens/cost (`llm.usage` is already counted), fallback rate, compliance-block rate, relaxation rate.
5. **Evaluation** — golden set of RM requests for intent accuracy, writer red-team set for the gate, human sampling of drafts, drift monitors on feature/score distributions.
6. **Delivery** — approvals workflow into the CRM and a WhatsApp BSP with registered templates; secrets in a manager; image scanning and SBOM in CI.

---

## 10. Tests, quality gates, repository map

```
crm_agent/
  domain/    features · value · eligibility · scorecards · recommend · compliance · messaging · catalog · formatting
  tools/     base (contract + registry) · customers · scoring · recommend · messaging · compliance · outputs
  agent/     intent · planner (LLM + rules) · targets · plan_builder · executor · critic · responder · state · trace · orchestrator
  data/      schema.sql · generator (seeded simulator) · repository (read-only, RM-scoped)
  llm/       base (provider-neutral interface) · anthropic_client (direct API + Amazon Bedrock adapters) · make_llm (config-driven)
  viz/       layout (single source) · drawio · live (SSE server) · live.html
  config.py (layered, validated settings + policy) · cli.py · demo.py · evaluation.py
deploy/aws/  ec2.yaml (CloudFormation) · ecs-task-definition.json · IAM policies · crm_agent.aws.toml
tests/       140 tests: domain rules, RM scoping & SQL safety, tool contracts, plan building, parsers,
             end-to-end conversations, critic loops, LLM paths with a scripted model, config precedence/validation/secrets, Bedrock provider wiring,
             deploy-artifact validity, diagram integrity, SSE streaming
docs/        architecture.drawio · architecture.drawio.svg · architecture_live.html · DECISIONS.md · DEMO_SCRIPT.md · DEPLOY_AWS.md · sample_runs/ · img/
```

Highlights of what the tests pin down: plan minimality per request type, "regenerate for top 3" changes exactly those 3 drafts and no global params,
the critic relaxes only defaulted thresholds, a hallucinating writer is blocked → repaired → replaced by the template, another RM's customers are unreachable,
a failing tool is contained, sessions round-trip through JSON, the diagram matches the code, SSE delivers appended trace lines.

`make test | lint | demo | live | diagram | docker-build` (see [`Makefile`](Makefile)).

**Demo video:** follow [`docs/DEMO_SCRIPT.md`](docs/DEMO_SCRIPT.md) (≈ 9 minutes: 4 use cases + architecture trade-offs).

---

## 11. Deploy on AWS

Full guide with every command, IAM policies, security checklist, observability and troubleshooting: **[`docs/DEPLOY_AWS.md`](docs/DEPLOY_AWS.md)**. Summary:

| | **A. EC2 via CloudFormation** | **B. ECS Fargate** |
|---|---|---|
| Artifacts | [`deploy/aws/ec2.yaml`](deploy/aws/ec2.yaml) | [`Dockerfile`](Dockerfile) + [`ecs-task-definition.json`](deploy/aws/ecs-task-definition.json) + IAM JSONs |
| Access | SSM Session Manager (no inbound ports, no SSH keys) | ECS Exec (no inbound ports) |
| LLM | instance role → Amazon Bedrock | task role → Amazon Bedrock |

```bash
# A. one command; the stack reports success only after the install finished (cfn-signal)
aws cloudformation deploy --region us-east-1 --stack-name crm-agent \
  --template-file deploy/aws/ec2.yaml --capabilities CAPABILITY_IAM \
  --parameter-overrides VpcId=vpc-... SubnetId=subnet-... RepoUrl=https://github.com/<OWNER>/<REPO>.git \
                        LlmProvider=bedrock ModelId=anthropic.<model-id>
aws ssm start-session --target <instance-id>        # then:  crm-agent    and    crm-agent config --test-llm
```
Connecting the LLM on AWS = `llm.provider = "bedrock"` + a region + a model id; **no key is stored anywhere** — boto3 uses the instance/task role, which needs one IAM action
(`bedrock-mantle:CreateInference`) and the model enabled in the Bedrock console. The same settings work from the config file, from environment variables, or inline (`CRM_CONFIG_TOML`, e.g. from an SSM parameter).

What is **not** claimed: nothing here was deployed to an AWS account from the build environment (see §8 and the verification note at the top of the AWS guide), and the app has no login of its own, so keep it private.

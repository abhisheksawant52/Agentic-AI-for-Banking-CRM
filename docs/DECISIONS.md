# Architecture decision records

Each record: context → decision → alternatives considered → consequences. Status of all: **accepted**.

---

## ADR-1 — Plan-and-execute with a deterministic planner; the LLM understands and writes, it does not orchestrate

**Context.** The brief rewards "agentic thinking": task breakdown, reasoning flow, tool use. The domain is regulated (credit offers,
customer contact), so runs must be explainable and reproducible, and the system must work without model access.

**Decision.** The LLM is used for two bounded jobs: parsing an utterance into a typed `Intent`, and writing copy from supplied facts.
*Which* tools run and in *what order* is derived by code from tool contracts (ADR-2). A critic supervises execution (ADR-6).

**Alternatives.** (a) A ReAct/tool-calling loop where the model picks every call — maximal flexibility, but plans differ run to run, cost and latency
are unbounded, and "why did it call X?" has no auditable answer. (b) Fixed pipelines per intent — deterministic but brittle for follow-ups.

**Consequences.** + Same input → same plan; plans are unit-testable; works offline; cheap. − The system cannot improvise a new analysis;
that requires a new tool (an exploratory sub-agent can be added *as one more tool* without changing the core).

---

## ADR-2 — Decompose goals by backward chaining over declared tool contracts

**Decision.** Each tool declares `requires`, `provides`, `params`. The plan builder starts from the requested artifact and recurses through
`requires`, skipping anything cached in session state. The registry derives staleness from `params` and `requires`.

**Alternatives.** Hard-coded plans per intent; a generic workflow engine / DAG library; LLM-generated plans.

**Consequences.** + Minimal plans fall out for free ("Why #1?" = 1 step, "regenerate in Hindi" = 2 steps). + Extensibility: register a tool and
planning, invalidation, tracing and the diagram test pick it up. + The contract is checked at run time (a step cannot start with missing inputs).
− Each artifact has exactly one producer (enforced); alternative producers of the same artifact would need a selection policy.

---

## ADR-3 — Separate *parameters* from *artifacts*; remember what the RM said explicitly

**Context.** Follow-ups ("only Mumbai", "make it top 5", "Hindi for the top 3") must change a few inputs and recompute only what depends on them.
The critic must be allowed to loosen *defaults* but never the RM's own constraints.

**Decision.** `params` (what is being asked, plus an `explicit` set), `artifacts` (derived data), `customer_prefs` (per-customer overrides), `memo` (memoised writer output). A param change invalidates artifacts through declared sensitivity.

**Consequences.** + No cache-invalidation bugs from hand-written rules (tested). + Message-style changes aimed at specific customers never leak into global params.
− Sensitivity must be declared accurately by each tool author; the staleness tests guard the existing ones.

---

## ADR-4 — Explainable scorecards for propensity, behind a `PropensityModel` seam

**Context.** No real conversion labels exist; RMs need reasons, not scores; model risk teams prefer inspectable logic.

**Decision.** Additive log-odds scorecards with a reason string per rule; 30-day probability rescaled to the horizon with a constant-hazard assumption.
Ranking default is likelihood within the high-value set (the request is "high-value customers *likely to convert*"); expected value is available on request.

**Alternatives.** Gradient-boosted model on synthetic labels (circular — it would just relearn the generator); LLM-judged propensity (unreproducible).

**Consequences.** + Every number is explainable and testable. − Weights are priors; accuracy claims are limited to the simulator (stated in the README). The `PropensityModel` protocol is where a trained model plugs in.

---

## ADR-5 — Compliance as deterministic code with numeric grounding; the writer is untrusted

**Context.** Generative copy can invent a rate, promise approval or leak data. These are the failures that matter in banking.

**Decision.** A mandatory `compliance_gate` after every writer. Rules cover disclosures, banned/sensitive wording, PII patterns, language, length and — most importantly —
**numeric grounding**: all ₹/%/tenure figures must equal values from the approved offer/catalogue (value-equal, so `₹8.5 lakh` = `₹8,50,000`).
Failures return to the writer with the violation list (max 2), then fall back to the template composer. The gate is not optional in the plan: it is a required producer of `messages`.

**Consequences.** + A hallucinated figure cannot reach an RM (demonstrated by the `safety` scenario and tests). + The pipeline never stalls on a bad model.
− Regex rules are an approximation of policy; real deployments add the bank's legal phrase lists and an approvals workflow.

---

## ADR-6 — A separate critic for adaptive behaviour

**Decision.** `Critic.review(step, result, session) -> Review(extra_steps, notes, halt)`. Policies: halt early when nobody is contactable;
relax the *default* likelihood floor (max twice) when the shortlist is short; route blocked drafts back for repair.

**Alternatives.** Logic inside tools (hidden, untraceable); a global retry decorator (can't express "relax a threshold").

**Consequences.** + Reflection is one inspectable component; every adaptation shows up in the trace and the RM's notes ("relaxing 8% → 5.6%").
+ Explicit RM constraints are provably never relaxed (tested). − Policies are hand-written; richer reflection (e.g. LLM critique) would be additive.

---

## ADR-7 — Offline-first, provider-neutral LLM interface

**Decision.** The system depends on one method: `complete_json(system, user, schema, effort, max_tokens) -> dict`. `NullLLM` is the offline implementation;
the SDK adapter is optional. `auto` mode enables the LLM only when credentials **and** a model id are configured; `anthropic` mode fails loudly if misconfigured.
The model id has no default in the code (deployment configuration).

**Consequences.** + Reviewers and CI run everything without secrets; outages degrade per call (planner → rules, writer → templates). + Swapping provider touches one file.
− Two code paths (LLM/offline) to keep behaviourally aligned — the same compliance gate and the same `Intent` boundary make that tractable.

---

## ADR-8 — Privacy and access control are structural, not procedural

**Decision.** Read-only DB handle; all SQL parameterised with a whitelist of filter columns; RM scoping inside the repository (the only data access path);
LLM payloads limited to first name/language/tone/offer; copy uses privacy-safe *themes* (a medical purchase becomes "bigger expenses come easier with a plan", never a mention);
no send capability exists, only `PENDING_RM_APPROVAL` exports.

**Consequences.** + A prompt-injection or tool bug cannot widen access or send a message. − Personalisation is intentionally coarser than the data allows.

---

## ADR-9 — One layout definition drives the draw.io file and the live view, with tests

**Context.** The deliverable asks for an architecture diagram with moving arrows, in real time. Hand-drawn diagrams drift.

**Decision.** `viz/layout.py` defines nodes, groups, edges and anchors once. `viz/drawio.py` emits draw.io XML with `flowAnimation=1` on every edge;
`viz/live.html` renders the same layout and animates nodes/edges from trace events delivered by a stdlib SSE server tailing `var/trace.jsonl` (agent and viewer are separate processes sharing only the log).
Tests assert: diagram tools == registry tools, all edges are anchored and axis-aligned, nodes don't overlap, the committed `.drawio` is current, SSE delivers appended events.

**Consequences.** + The picture cannot silently diverge from the code; the same log format can feed OpenTelemetry or a log shipper. − A hand-tuned layout must be updated when nodes are added (CI fails until `python -m crm_agent diagram` is re-run).

---

## ADR-10 — Layered, strictly validated configuration; secrets by reference; Bedrock as a second provider behind the same interface

**Context.** The LLM connection was environment-variables-only. Operators need a reviewable file, per-environment overrides, a way to run on AWS without any API key,
and risk/compliance need to own business thresholds without editing code.

**Decision.** One TOML file (`crm_agent.toml`, `--config`, `$CRM_CONFIG`, or inline `$CRM_CONFIG_TOML`) with sections `llm`, `agent`, `data`, `policy`.
Precedence is flag > environment > file > default, and every effective value carries its source (`python -m crm_agent config`).
Validation is strict: unknown keys, wrong types, out-of-range policy values and any literal secret are rejected with a precise message; the file may only name an env var (`api_key_env`)
or a secret file (`api_key_file`). Providers are `offline | auto | anthropic | bedrock`; Bedrock uses the AWS credential chain, so on EC2/ECS the instance or task role is the credential and no key exists.
`auto` never selects Bedrock implicitly (cloud identity is too ambiguous to guess). All provider failures, including non-SDK ones such as missing boto3 or credentials, surface as one `LLMError` so planner and writer fall back per call.

**Alternatives.** Environment variables only (no review trail, awkward for many settings); YAML/JSON (needs a dependency, or has no comments); allowing `api_key` in the file (convenient, and exactly how keys leak into git).

**Consequences.** + The same artifact configures a laptop, the EC2 stack and the ECS task. + Policy changes are a reviewed config diff. + `config --test-llm` gives a one-command connectivity check.
− A TOML reader is needed (stdlib `tomllib` on 3.11+, `tomli` on 3.10). − Resource-level IAM scoping for Bedrock is left to the operator because the provider docs give no ARN pattern for the Messages-API endpoint.

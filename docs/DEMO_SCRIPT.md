# Demo video script (target 9 minutes)

Four use cases plus the architecture trade-offs. Every command below was run against the committed code; real transcripts are in
[`sample_runs/`](sample_runs) so you can check your screen against them. Customer names depend only on the seed (42), so they will match.

## Setup (before recording)

```bash
pip install -e ".[dev,llm]"
python -m crm_agent seed          # fresh synthetic bank, deterministic
python -m crm_agent live          # terminal A -> open http://127.0.0.1:8765 in a browser window next to the terminal
```
Terminal B (large font) is where you type. Optional: set `ANTHROPIC_API_KEY` + `CRM_LLM_MODEL` to show LLM mode; the script works identically offline
(the banner says which mode you are in — say so out loud).
Have `docs/architecture.drawio` open in draw.io (arrows animate) for the intro.

| Time | Segment | Show | Say |
|---|---|---|---|
| 0:00 | **Intro** | draw.io diagram, arrows moving | "An agent that helps a Relationship Manager find customers likely to take a product and draft compliant WhatsApp outreach. Three layers: pure domain logic, tools with declared contracts, and an orchestrator that plans, executes, reflects and responds." |
| 0:45 | **Structure** | `tree crm_agent` / editor; `python -m crm_agent tools` | "Each tool declares what it requires, provides, and which conversation parameters it depends on. That contract is the whole planning mechanism — I'll show why that matters." |
| 1:30 | **Use case 1 — the headline request** | `python -m crm_agent --trace` then paste the request. Keep the live view visible. | See below. |
| 4:00 | **Use case 2 — stateful conversation** | same session | See below. |
| 5:45 | **Use case 3 — other products, filters, adaptive sizing** | same or new session | See below. |
| 7:00 | **Use case 4 — safety net** | `python -m crm_agent --trace demo --scenario safety` | See below. |
| 8:00 | **Architecture trade-offs** | README §7–§9 | See below. |
| 9:00 | **Close** | `python -m pytest`, CI file, Dockerfile | "140 tests, no network, no secrets; lint-clean; containerised; CI on 3 Python versions." |

## Use case 1 (1:30–4:00): the headline request, with reasoning you can see

```
Find high-value customers likely to convert for a personal loan this month and generate personalized WhatsApp messages.
```
1. **While it runs** the live view lights the chain: planner → reconcile → plan builder → executor → each tool → responder. "Nine steps, in dependency order — chosen by backward chaining from 'messages', not hard-coded."
2. **Read the funnel**: *300 in book → 183 contactable → 69 high-value → 58 eligible → 19 above 8% → top 10.* "Consent, DND, KYC and a 14-day contact cap are enforced before scoring; ineligible customers never get an offer."
3. **Point at three customers**: a *Platinum instant pre-approved* one, a *Loan Against FD* one (not eligible for unsecured but holds an FD), a *loan transfer + top-up* one. "Product recommendation is variant-level, by ordered rules."
4. **Read one message** (English) and one Hindi message. "Personalised from themes, not data: no spend, balance or score appears. Every number is from the sized offer, and the compliance gate verifies that."
5. `Why is #1 ranked on top?` → "One step, `explain_customer`: it reads stored artifacts — value components, every scorecard rule with its weight, eligibility, FOIR before and after."
6. `Why isn't Faisal Trivedi on the list?` → "credit score below 700". Then a customer excluded for consent. "The system records *why* each person was dropped at each stage."

## Use case 2 (4:00–5:45): state — follow-ups reuse work instead of redoing it

```
Regenerate the messages in Hindi for the top 3, more formal, no emojis.
```
"Two steps: `generate_messages`, `compliance_gate`. The other seven drafts are untouched and the global language did not change — style for specific customers is stored per customer."
```
Now only salaried customers in Mumbai, top 5
```
"A filter changed, so everything from `search_customers` down is stale and re-planned; a *style* change would only touch messages. The registry derives that from declared parameter sensitivity."
```
Make it top 5            # contrast: 4 steps, features/scores reused
Export the drafts
```
Open `var/outbox/*.csv`: "Status `PENDING_RM_APPROVAL`. There is no send tool in the system — by design."
Optional: quit, run `python -m crm_agent chat --resume <id>`, ask `Why is #2 ranked there?` — "Session state is plain JSON and survives restarts."

## Use case 3 (5:45–7:00): other products, filters, adaptive behaviour

```
Which salaried customers should I pitch a credit card this week? Top 5, with WhatsApp messages.
Find the top 8 customers for a fixed deposit this quarter, priority and private segments
Find the top 15 high-value salaried customers in Mumbai likely to convert for a personal loan this month
```
"Same tools, different scorecards, eligibility rules and message templates — a new product is data plus a scorecard."
On the third: read the **Notes** — *"Only 9 of the requested 15 cleared the 8% floor — relaxing it to 5.6%."* "The critic loosened a *system default* and said so. It would never loosen 'Mumbai' or 'salaried' — those are the RM's explicit constraints."
Optionally `Find customers with credit score above 899 for a personal loan` → "halts after one step with a precise reason instead of running six pointless tools."

## Use case 4 (7:00–8:00): safety — a misbehaving writer is caught

`python -m crm_agent --trace demo --scenario safety`. "This scenario swaps in a simulated writer that invents a 6.99% rate, promises approval and adds pressure. Watch the trace:
`compliance_gate: 0 of 3 passed` → critic → `replan` → repair attempt → blocked again → final attempt uses the deterministic composer → `3 of 3 passed`.
The RM sees the compliant drafts and a note explaining what happened. A hallucinated figure cannot reach a customer."

## Architecture trade-offs (8:00–9:00) — say these five

1. **Deterministic planner, LLM at the edges.** Reproducible, auditable, works offline; cost: no free-form improvisation (extend with an analysis tool).
2. **Explainable scorecards.** RMs see reasons; but the weights are priors and the AUC (~0.8) is against simulator labels — honest about that.
3. **Compliance as code with numeric grounding.** Stronger than prompting; regexes approximate policy.
4. **Offline-first, provider-neutral.** No keys needed to evaluate; two code paths to keep aligned.
5. **Single process / SQLite / in-memory sessions** is right for a take-home; the production path (API + identity, feature store, model registry, OpenTelemetry from the trace, holdout A/B for uplift) is in README §9.

## Recording tips
* Run `python -m crm_agent --trace` once before recording so the first-run data generation isn't on camera.
* Windows terminals: use Windows Terminal with a font that has ₹ and Devanagari (e.g. *Segoe UI Symbol* / *Nirmala UI* fallback).
* The live view paces events so a 200 ms run is visible; raise the speed slider if the video drags.

"""Command line entry point:  python -m crm_agent [chat|ask|seed|demo|eval|tools|config|live|diagram]"""
from __future__ import annotations

import argparse
import contextlib
import sys
from datetime import date
from pathlib import Path

from .config import PROJECT_ROOT, ConfigError, Settings


def _utf8() -> None:
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(AttributeError, ValueError):
            stream.reconfigure(encoding="utf-8", errors="replace")


def ensure_db(settings: Settings, force: bool = False, customers: int = 1500, seed: int = 42,
              as_of: date | None = None) -> None:
    from .data import generate
    if force or not settings.db_path.exists():
        print(f"Generating synthetic bank data at {settings.db_path} ...", file=sys.stderr)
        info = generate(settings.db_path, n_customers=customers, seed=seed, as_of=as_of)
        print(f"  {info['customers']} customers, {info['transactions']:,} transactions, "
              f"data as of {info['as_of']} (seed {info['seed']})", file=sys.stderr)


def make_agent(settings: Settings, trace_file: bool = True):
    from .agent import CRMAgent
    from .agent.trace import Tracer
    tracer = Tracer(settings.trace_path) if trace_file else Tracer()
    return CRMAgent(settings, tracer=tracer)


def _show_config(settings: Settings, test_llm: bool) -> int:
    import os
    print(f"Effective configuration  (config file: {settings.config_origin or 'none found'})\n")
    width = max(len(n) for n, _, _ in settings.describe())
    for name, value, src in settings.describe():
        print(f"  {name:<{width}}  {value:<40} [{src}]")
    mode = settings.llm_mode
    print("\nLLM readiness")
    if mode == "offline":
        print("  offline: no LLM is used (rule-based planner + template writer).")
    elif mode == "bedrock":
        print(f"  bedrock: region {settings.llm.aws_region or 'NOT SET'}, model {settings.model or 'NOT SET'}; credentials come from the "
              "AWS default chain (instance/task role, profile, SSO, env) and are only verified on the first request.")
    else:
        found = ("file " + settings.llm.api_key_file) if settings.llm.api_key_file else (
            f"env {settings.llm.api_key_env}" if os.environ.get(settings.llm.api_key_env) else None)
        print(f"  {mode}: API key {'found in ' + found + ' (value not shown)' if found else 'NOT found'}; "
              f"model {settings.model or 'NOT SET'}.")
    if not test_llm:
        print("\n(run with --test-llm to make one tiny request and verify the connection)")
        return 0
    import time

    from .llm import make_llm
    llm = make_llm(settings)
    if not llm.available:
        print(f"\nLLM test skipped: {llm.reason}")
        return 1
    from .llm.base import LLMError
    t0 = time.perf_counter()
    try:
        out = llm.complete_json(system="You are a connectivity check. Reply with JSON only.", user='{"ping": true}',
                                schema={"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                                        "additionalProperties": False}, effort="low", max_tokens=1000)
    except LLMError as e:
        print(f"\nLLM test FAILED via {llm.name}: {e}")
        return 1
    print(f"\nLLM test OK via {llm.name}: reply {out} in {time.perf_counter() - t0:.1f}s, tokens {llm.usage}")
    return 0


def _repl(settings: Settings, show_trace: bool, resume: str | None = None) -> None:
    from .agent.responder import format_plan, format_trace
    agent = make_agent(settings)
    if resume:
        from .agent import SessionState
        try:
            sess = SessionState.load(settings.session_dir, resume)
        except FileNotFoundError:
            print(f"No saved session '{resume}' in {settings.session_dir}", file=sys.stderr)
            return
    else:
        sess = agent.new_session()
    print(agent.banner())
    print(f"session {sess.session_id}" + (f" (resumed at turn {sess.turn}, {len(sess.artifacts)} artifacts restored)" if resume else
                                          f" - resume later with: python -m crm_agent chat --resume {sess.session_id}"))
    print("Type a request, or /help. (/trace toggles the reasoning trace, /state shows session state, /quit exits)\n")
    while True:
        try:
            q = input("RM> ").strip()
        except (EOFError, KeyboardInterrupt):
            print()
            break
        if not q:
            continue
        if q in ("/quit", "/exit", "quit", "exit"):
            break
        if q == "/trace":
            show_trace = not show_trace
            print(f"trace {'on' if show_trace else 'off'}")
            continue
        if q == "/help":
            from .agent.responder import HELP
            print(HELP)
            continue
        if q == "/tools":
            for t in agent.registry.describe():
                print(f"  {t['name']:<20} requires {t['requires']} -> provides {t['provides']}")
            continue
        if q == "/state":
            print("params:", sess.params)
            print("explicit:", sorted(sess.explicit))
            print("artifacts:", sorted(sess.artifacts))
            print("per-customer overrides:", sess.customer_prefs or "none")
            continue
        if q == "/reset":
            sess = agent.new_session()
            print("new session")
            continue
        r = agent.handle(q, sess)
        print("\n" + r.text + "\n")
        if show_trace:
            print("--- plan ---\n" + format_plan(r.plan) + "\n--- trace ---\n" + format_trace(r.events) + "\n")
    agent.close()


def _main(argv: list[str] | None = None) -> int:
    _utf8()
    ap = argparse.ArgumentParser(prog="crm_agent", description="Agentic assistant for a banking Relationship Manager")
    ap.add_argument("--rm", help="RM id to act as (default RM001)")
    ap.add_argument("--db", help="path to the SQLite database (default var/crm.db)")
    ap.add_argument("--config", metavar="FILE", help="TOML config file (default: $CRM_CONFIG, then ./crm_agent.toml if present)")
    ap.add_argument("--llm", choices=["auto", "anthropic", "bedrock", "offline"],
                    help="LLM provider (overrides env CRM_LLM and the config file; default auto)")
    ap.add_argument("--trace", action="store_true", help="print plan and execution trace for every turn")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("seed", help="(re)generate the synthetic bank database")
    p.add_argument("--customers", type=int, default=1500)
    p.add_argument("--seed", type=int, default=42)
    p.add_argument("--as-of", help="data snapshot date, YYYY-MM-DD (default: today)")
    p = sub.add_parser("ask", help="run one or more requests as a single conversation, then exit")
    p.add_argument("query", nargs="+")
    p = sub.add_parser("demo", help="run the scripted demo scenarios")
    p.add_argument("--scenario", choices=["headline", "conversation", "cross_product", "safety", "all"], default="all")
    p.add_argument("--save", help="directory to also write the transcripts to")
    sub.add_parser("eval", help="sanity-check the scorecards against the simulator's hidden labels")
    sub.add_parser("tools", help="print the tool contracts (requires / provides / params)")
    p = sub.add_parser("config", help="show the effective configuration and where each value came from (no secrets)")
    p.add_argument("--test-llm", action="store_true",
                   help="make ONE tiny billed request to verify credentials, region and model id")
    p = sub.add_parser("live", help="serve the live architecture view (animated by real execution events)")
    p.add_argument("--port", type=int, default=8765)
    p.add_argument("--host", default="127.0.0.1")
    p = sub.add_parser("diagram", help="regenerate docs/architecture.drawio (+ live html) from the single layout definition")
    p.add_argument("--export-svg", action="store_true",
                   help="also export docs/architecture.drawio.svg with draw.io desktop (animated, editable, GitHub-ready)")
    p = sub.add_parser("chat", help="interactive chat (default)")
    p.add_argument("--resume", metavar="SESSION_ID", help="continue a saved session (state, shortlist and drafts restored)")

    args = ap.parse_args(argv)
    settings = Settings.load(args.config, rm_id=args.rm, db_path=args.db, llm_mode=args.llm)
    cmd = args.cmd or "chat"

    if cmd == "seed":
        as_of = date.fromisoformat(args.as_of) if args.as_of else None
        ensure_db(settings, force=True, customers=args.customers, seed=args.seed, as_of=as_of)
        return 0
    if cmd == "diagram":
        from .viz.drawio import write_drawio
        from .viz.live import write_standalone
        docs = PROJECT_ROOT / "docs"
        print(f"wrote {write_drawio(docs / 'architecture.drawio')}  (open in draw.io; arrows animate)")
        print(f"wrote {write_standalone(docs / 'architecture_live.html')}  (open in a browser; sample flow or load a trace)")
        if args.export_svg:
            from .viz.drawio import export_svg
            out = export_svg(docs / "architecture.drawio", docs / "architecture.drawio.svg")
            print(f"wrote {out}  ({out.stat().st_size // 1024} KB; draw.io export, animated + editable)")
        return 0
    if cmd == "live":
        from .viz.live import serve
        serve(args.host, args.port, settings.trace_path)
        return 0
    if cmd == "config":
        return _show_config(settings, args.test_llm)
    if cmd == "tools":
        from .tools import build_registry
        for t in build_registry().describe():
            print(f"{t['name']:<20} requires={t['requires']} provides={t['provides']} params={t['params']}\n"
                  f"    {t['description']}")
        return 0

    ensure_db(settings)
    if cmd == "eval":
        from .evaluation import evaluate
        res = evaluate(settings.db_path)
        print(f"Scorecard sanity check on {res.pop('customers')} customers (synthetic ground truth - see docstring):")
        for fam, m in res.items():
            print(f"  {fam:<14} AUC {m['auc']:.3f} | base rate {m['base_rate']:.1%} | top-decile rate "
                  f"{m['top_decile_rate']:.1%} (lift {m['top_decile_lift']}x)")
        return 0
    if cmd == "demo":
        from .demo import SCENARIOS, build_agent_for, run_scenario
        keys = list(SCENARIOS) if args.scenario == "all" else [args.scenario]
        out_dir = Path(args.save) if args.save else None
        if out_dir:
            out_dir.mkdir(parents=True, exist_ok=True)
        for k in keys:
            agent = build_agent_for(k, settings, make_agent)
            text = run_scenario(agent, k, trace=args.trace)
            if out_dir:
                (out_dir / f"{k}.txt").write_text(text + "\n", encoding="utf-8")
            agent.close()
            print()
        return 0
    if cmd == "ask":
        from .agent.responder import format_plan, format_trace
        agent = make_agent(settings)
        sess = agent.new_session()
        print(agent.banner() + "\n")
        for q in args.query:
            print(f"RM> {q}\n")
            r = agent.handle(q, sess)
            print(r.text + "\n")
            if args.trace:
                print("--- plan ---\n" + format_plan(r.plan) + "\n--- trace ---\n" + format_trace(r.events) + "\n")
        agent.close()
        return 0
    _repl(settings, args.trace, getattr(args, "resume", None))
    return 0


def main(argv: list[str] | None = None) -> int:
    """Entry point: turns configuration mistakes into one clear line instead of a traceback."""
    from .llm.base import LLMError
    try:
        return _main(argv)
    except LLMError as e:
        print(f"error: {e}\nhint: run offline with `--llm offline`; for the direct API install `pip install anthropic` and set "
              "ANTHROPIC_API_KEY + CRM_LLM_MODEL; for AWS use `--llm bedrock` with `pip install \"anthropic[bedrock]\"`, a region "
              "and a model id. `python -m crm_agent config` shows what was picked up.", file=sys.stderr)
        return 2
    except ConfigError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2
    except LookupError as e:                                  # e.g. unknown RM id
        print(f"error: {e}\nhint: valid RM ids in the sample data are RM001 to RM005.", file=sys.stderr)
        return 2
    except FileNotFoundError as e:
        print(f"error: {e}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())

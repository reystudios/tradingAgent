#!/usr/bin/env python3
"""
Polymarket Macro Edge Agent — CLI.

    python cli.py start                 # launch all 4 sub-agents + master (dry-run)
    python cli.py start --live          # ...with live trading (requires DRY_RUN off)
    python cli.py start --only quant    # run ONE daemon standalone (debug)
    python cli.py --only sentiment      # shorthand for `start --only sentiment`
    python cli.py watch                 # foreground master loop, prints fusion decisions
    python cli.py ui                    # local web dashboard (http://127.0.0.1:8787)
    python cli.py probe                 # print one reading from each agent (Phase-1)
    python cli.py backtest              # replay resolved markets, per combination
    python cli.py calibrate             # per-combination accuracy report
    python cli.py verify                # check keys, deps, connectivity

Command structure/verify flow ported from polymarket-pipeline/cli.py (argparse + rich).
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()
AGENTS = ("quant", "sentiment", "buzz", "calendar")


def _watchlist(args):
    import config
    keys = args.items.split(",") if getattr(args, "items", None) else None
    return config.get_watchlist(keys)


def _enable_live_if_requested(args):
    import config
    if getattr(args, "live", False):
        config.DRY_RUN = False
        console.print("[red bold]LIVE TRADING ENABLED — real orders will be placed.[/red bold]\n")
    else:
        console.print("[yellow]Dry-run mode (default). Use --live to trade for real.[/yellow]\n")


# ------------------------------------------------------------------ start / --only
def cmd_start(args):
    import config
    from agents import quant_agent, sentiment_agent, buzz_agent, calendar_agent
    import master_agent

    _enable_live_if_requested(args)
    items = _watchlist(args)
    registry = {"quant": quant_agent, "sentiment": sentiment_agent,
                "buzz": buzz_agent, "calendar": calendar_agent, "master": master_agent}

    async def _run():
        tasks = []
        if args.only:
            mod = registry[args.only]
            console.print(f"[bright_green]Running only: {args.only}[/bright_green]")
            tasks.append(mod.run(items))
        else:
            console.print(f"[bright_green]Starting 4 sub-agents + master for "
                          f"{len(items)} items: {[t.key for t in items]}[/bright_green]")
            for a in AGENTS:
                tasks.append(registry[a].run(items))
            tasks.append(master_agent.run(items))
        await asyncio.gather(*tasks)

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        console.print("\n[bright_green]Stopped.[/bright_green]")


def cmd_watch(args):
    """Foreground master loop that prints every fusion decision (sub-agents assumed
    running separately). Handy to watch the combination logic live."""
    import time
    import master_agent
    _enable_live_if_requested(args)
    items = _watchlist(args)
    console.print("[bold]Watching master fusion (Ctrl+C to stop)...[/bold]\n")
    try:
        while True:
            trades = master_agent.run_cycle(items)
            for t in trades:
                console.print(f"  [bright_green]{t['status']}[/bright_green] "
                              f"{t['side']} ${t['amount']:.2f} [{t['combination']}] "
                              f"on \"{t['market'][:50]}\"")
            if not trades:
                console.print("  [dim]no trades this cycle[/dim]")
            time.sleep(args.interval)
    except KeyboardInterrupt:
        console.print("\n[bright_green]Stopped.[/bright_green]")


def cmd_ui(args):
    from ui.server import run_server
    console.print(f"[bright_green]UI at http://{args.host}:{args.port}  (Ctrl+C to stop)[/bright_green]")
    run_server(host=args.host, port=args.port)


def cmd_probe(args):
    """Phase-1: print one live reading from each sub-agent for the test watchlist."""
    from agents.quant_agent import read_quant
    from agents.sentiment_agent import read_sentiment
    from agents.buzz_agent import read_buzz
    from agents.calendar_agent import read_calendar
    items = _watchlist(args)
    for name, fn in [("QUANT", read_quant), ("SENTIMENT", read_sentiment),
                     ("BUZZ", read_buzz), ("CALENDAR", read_calendar)]:
        table = Table(title=name, header_style="bold cyan")
        table.add_column("Item"); table.add_column("Dir"); table.add_column("Conf", justify="right")
        table.add_column("Detail", max_width=70)
        for item in items:
            sig = fn(item)
            if sig is None:
                table.add_row(item.key, "[dim]—[/dim]", "[dim]—[/dim]", "[dim]unavailable (no data/key)[/dim]")
            else:
                table.add_row(item.key, sig.direction, f"{sig.confidence:.2f}", sig.detail[:70])
        console.print(table)


def cmd_backtest(args):
    from backtest import run_backtest
    run_backtest(limit=args.limit)


def cmd_calibrate(args):
    from calibrator import check_resolutions, get_report
    console.print("[bold]Checking for resolved markets...[/bold]")
    console.print(f"  updated {check_resolutions()} resolutions")
    r = get_report()
    console.print(Panel("[bold]PER-COMBINATION CALIBRATION[/bold]", style="bright_cyan"))
    console.print(f"  total resolved: {r.total}\n")
    console.print(f"  {r.recommendation}")


def cmd_verify(args):
    import os
    import config
    console.print(Panel("[bold]MACRO EDGE AGENT — VERIFICATION[/bold]", style="bright_green"))
    ok = True

    v = sys.version_info
    console.print(f"  {'[bright_green]PASS[/bright_green]' if v >= (3,9) else '[red]FAIL[/red]'}  "
                  f"Python {v.major}.{v.minor}.{v.micro}")

    deps = ["httpx", "dotenv", "feedparser", "rich", "yfinance", "fastapi", "uvicorn"]
    missing = []
    for m in deps:
        try:
            __import__(m)
        except ImportError:
            missing.append(m)
    if missing:
        console.print(f"  [red]FAIL[/red]  missing deps: {', '.join(missing)}"); ok = False
    else:
        console.print("  [bright_green]PASS[/bright_green]  core dependencies installed")

    env_exists = os.path.exists(os.path.join(os.path.dirname(__file__), ".env"))
    console.print(f"  {'[bright_green]PASS[/bright_green]' if env_exists else '[yellow]WARN[/yellow] (cp .env.example .env)'}  .env file")

    # Keys (all optional for dry-run; noted so it's clear what's degraded)
    console.print(f"  {'[bright_green]PASS[/bright_green]' if config.ANTHROPIC_API_KEY else '[yellow]SKIP[/yellow]'}  "
                  f"ANTHROPIC_API_KEY {'set' if config.ANTHROPIC_API_KEY else '(sentiment stays neutral without it)'}")
    console.print(f"  {'[bright_green]PASS[/bright_green]' if config.FMP_API_KEY else '[yellow]SKIP[/yellow]'}  "
                  f"FMP_API_KEY {'set' if config.FMP_API_KEY else '(calendar agent unavailable without it)'}")
    console.print(f"  {'[bright_green]PASS[/bright_green]' if config.POLYMARKET_API_KEY else '[dim]SKIP[/dim]'}  "
                  f"Polymarket CLOB creds {'set' if config.POLYMARKET_API_KEY else '(needed only for --live)'}")

    # Connectivity
    try:
        from shared import http
        r = http.get("https://api.exchange.coinbase.com/products/BTC-USD/candles",
                     params={"granularity": 3600})
        console.print(f"  {'[bright_green]PASS[/bright_green]' if r.status_code==200 else '[yellow]WARN[/yellow]'}  Coinbase price feed")
    except Exception as e:  # noqa: BLE001
        console.print(f"  [yellow]WARN[/yellow]  Coinbase — {e}")

    try:
        from shared.markets import fetch_active_markets
        mk = fetch_active_markets(limit=5)
        console.print(f"  [bright_green]PASS[/bright_green]  Polymarket Gamma API ({len(mk)} markets)")
    except Exception as e:  # noqa: BLE001
        console.print(f"  [yellow]WARN[/yellow]  Gamma API — {e}")

    try:
        import logger  # noqa: F401
        console.print("  [bright_green]PASS[/bright_green]  SQLite schema")
    except Exception as e:  # noqa: BLE001
        console.print(f"  [red]FAIL[/red]  SQLite — {e}"); ok = False

    console.print()
    console.print(Panel("[bright_green bold]READY[/bright_green bold]" if ok
                        else "[yellow bold]SOME CHECKS FAILED[/yellow bold]",
                        style="bright_green" if ok else "yellow"))


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="Polymarket Macro Edge Agent")
    sub = p.add_subparsers(dest="command")

    ps = sub.add_parser("start", help="launch all sub-agents + master")
    ps.add_argument("--only", choices=(*AGENTS, "master"), default=None)
    ps.add_argument("--live", action="store_true")
    ps.add_argument("--items", default=None, help="comma-separated watchlist keys")
    ps.set_defaults(func=cmd_start)

    pw = sub.add_parser("watch", help="foreground master fusion loop")
    pw.add_argument("--interval", type=int, default=120)
    pw.add_argument("--live", action="store_true")
    pw.add_argument("--items", default=None)
    pw.set_defaults(func=cmd_watch)

    pu = sub.add_parser("ui", help="local web dashboard")
    pu.add_argument("--host", default="127.0.0.1")
    pu.add_argument("--port", type=int, default=8787)
    pu.set_defaults(func=cmd_ui)

    pp = sub.add_parser("probe", help="print one reading from each agent")
    pp.add_argument("--items", default="btc,gold,chipotle,starbucks")
    pp.set_defaults(func=cmd_probe)

    pb = sub.add_parser("backtest", help="replay resolved markets per combination")
    pb.add_argument("--limit", type=int, default=40)
    pb.set_defaults(func=cmd_backtest)

    pc = sub.add_parser("calibrate", help="per-combination accuracy report")
    pc.set_defaults(func=cmd_calibrate)

    pv = sub.add_parser("verify", help="check keys, deps, connectivity")
    pv.set_defaults(func=cmd_verify)
    return p


def main():
    # Shorthand: `cli.py --only quant` == `cli.py start --only quant`
    argv = sys.argv[1:]
    if argv and argv[0].startswith("--only"):
        argv = ["start", *argv]

    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "command", None):
        parser.print_help()
        sys.exit(1)
    args.func(args)


if __name__ == "__main__":
    main()

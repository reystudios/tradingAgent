#!/usr/bin/env python3
"""
Kalshi Macro Edge Agent — CLI.

    python cli.py start                 # launch all 4 sub-agents + master (dry-run)
    python cli.py start --live          # ...with live trading (requires DRY_RUN off)
    python cli.py start --only quant    # run ONE daemon standalone (debug)
    python cli.py --only sentiment      # shorthand for `start --only sentiment`
    python cli.py watch                 # foreground master loop, prints fusion decisions
    python cli.py ui                    # local web dashboard (http://127.0.0.1:8787)
    python cli.py probe                 # print one reading from each agent (Phase-1)
    python cli.py backtest              # replay resolved markets, per combination
    python cli.py calibrate             # per-combination accuracy report
    python cli.py data export|import    # move learning data between machines (portable file)
    python cli.py verify                # check keys, deps, connectivity

Command structure/verify flow ported from the reference pipeline's cli.py (argparse + rich).
"""
from __future__ import annotations

import argparse
import asyncio
import sys

from rich.console import Console
from rich.panel import Panel
from rich.table import Table

console = Console()
AGENTS = ("quant", "sentiment", "buzz", "calendar", "history")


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


async def _stop_watcher():
    """Resolve once a stop has been requested (via `cli.py stop`)."""
    from shared import lifecycle
    while not lifecycle.stop_requested():
        await asyncio.sleep(1)


# ------------------------------------------------------------------ start / --only
def cmd_start(args):
    import config  # noqa: F401  (loads .env / truststore before agents fetch)
    import logger
    from shared import lifecycle
    from agents import (quant_agent, sentiment_agent, buzz_agent, calendar_agent,
                        history_agent, resolver_agent)
    import master_agent

    # One daemon set at a time (a stale pidfile from a crash is auto-cleaned by running_roles).
    already = [r for r in lifecycle.running_roles() if r["role"] == "start"]
    if already and not args.force:
        console.print(f"[yellow]Agents already running (pid {already[0]['pid']}). "
                      f"Run 'python cli.py stop' first, or pass --force.[/yellow]")
        return

    _enable_live_if_requested(args)
    items = _watchlist(args)
    registry = {"quant": quant_agent, "sentiment": sentiment_agent,
                "buzz": buzz_agent, "calendar": calendar_agent,
                "history": history_agent,
                "resolver": resolver_agent, "master": master_agent}

    if args.only:
        specs = [(args.only, registry[args.only])]
        console.print(f"[bright_green]Running only: {args.only}[/bright_green]  "
                      "[dim](Ctrl+C or 'python cli.py stop' to end)[/dim]")
    else:
        specs = ([(a, registry[a]) for a in AGENTS]
                 + [("resolver", resolver_agent), ("master", master_agent)])
        console.print(f"[bright_green]Starting {len(AGENTS)} sub-agents + resolver + master for "
                      f"{len(items)} items: {[t.key for t in items]}[/bright_green]  "
                      "[dim](Ctrl+C or 'python cli.py stop' to end)[/dim]")
    names = [n for n, _ in specs]

    async def _supervise():
        tasks = [asyncio.create_task(mod.run(items), name=n) for n, mod in specs]
        stopw = asyncio.create_task(_stop_watcher(), name="_stopwatch")
        try:
            # Returns when a stop is requested, or if any agent unexpectedly exits.
            await asyncio.wait([*tasks, stopw], return_when=asyncio.FIRST_COMPLETED)
        finally:
            for t in (*tasks, stopw):
                t.cancel()
            await asyncio.gather(*tasks, stopw, return_exceptions=True)

    lifecycle.clear_stop()            # ignore any stale stop signal from a previous run
    logger.set_setting("run_state", "running")   # fresh run isn't inheriting a paused/stopped flag
    lifecycle.write_pidfile("start")
    reason = "Ctrl+C"
    try:
        asyncio.run(_supervise())
        reason = "stop requested" if lifecycle.stop_requested() else "an agent exited"
    except KeyboardInterrupt:
        reason = "Ctrl+C"
    finally:
        for n in names:                # so the UI's health strip shows them as stopped
            try:
                logger.heartbeat(n, "stopped", "clean shutdown")
            except Exception:  # noqa: BLE001
                pass
        lifecycle.remove_pidfile("start")
        console.print(f"\n[bright_green]All agents stopped cleanly ({reason}).[/bright_green]")


def cmd_stop(args):
    """Signal a running `start` (and the UI) to shut down gracefully, and wait for it."""
    import time
    from shared import lifecycle
    running = lifecycle.running_roles()
    if not running:
        console.print("[yellow]Nothing running.[/yellow]")
        lifecycle.clear_stop()
        return
    console.print("[bold]Stopping:[/bold] "
                  + ", ".join(f"{r['role']} (pid {r['pid']})" for r in running))
    lifecycle.request_stop()
    deadline = time.time() + args.timeout
    while time.time() < deadline:
        if not lifecycle.running_roles():
            lifecycle.clear_stop()
            console.print("[bright_green]All processes stopped cleanly.[/bright_green]")
            return
        time.sleep(0.5)
    console.print("[yellow]Timed out; processes are still shutting down. "
                  "The stop signal remains set so they exit on their own.[/yellow]")


def cmd_status(args):
    """Show which processes are running plus each agent's last heartbeat."""
    import logger
    from shared import lifecycle
    running = lifecycle.running_roles()
    if running:
        for r in running:
            console.print(f"[bright_green]RUNNING[/bright_green]  {r['role']} (pid {r['pid']})")
    else:
        console.print("[dim]not running - no macro-agent processes[/dim]")
    try:
        rows = logger.get_health()
    except Exception:  # noqa: BLE001
        rows = []
    if rows:
        table = Table(title="last heartbeats", header_style="bold cyan")
        table.add_column("agent"); table.add_column("status"); table.add_column("last beat")
        for r in rows:
            color = {"alive": "bright_green", "stopped": "dim", "erroring": "red"}.get(r.get("status"), "white")
            table.add_row(r.get("agent", "?"), f"[{color}]{r.get('status','?')}[/{color}]",
                          str(r.get("last_beat", "—")))
        console.print(table)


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
    from agents.history_agent import read_history
    items = _watchlist(args)
    for name, fn in [("QUANT", read_quant), ("SENTIMENT", read_sentiment),
                     ("BUZZ", read_buzz), ("CALENDAR", read_calendar),
                     ("HISTORY", read_history)]:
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


def cmd_seed(args):
    """Seed per-combination calibration priors from RESOLVED Kalshi markets, so edge
    evaluation starts favoring historically-proven combinations instead of a blank slate."""
    from seeder import run_seed
    console.print("[bold]Seeding calibration from resolved Kalshi markets "
                  "(quant + history combos are reconstructable)...[/bold]")
    res = run_seed(limit_per_series=args.limit)
    console.print(f"  seeded [bright_green]{res['seeded']}[/bright_green] historical outcomes")
    for combo, s in sorted(res["by_combo"].items()):
        acc = round(s["wins"] / s["total"] * 100, 1) if s["total"] else 0.0
        color = "bright_green" if acc >= 60 else "yellow" if acc >= 50 else "red"
        console.print(f"  {combo}: [{color}]{acc}%[/{color}] ({s['wins']}/{s['total']})")
    console.print("[dim]These are priors from historical resolution; live resolved trades keep "
                  "refining them. Only quant+history is historically reconstructable.[/dim]")


def cmd_calibrate(args):
    from calibrator import check_resolutions, get_report
    console.print("[bold]Checking for resolved markets...[/bold]")
    console.print(f"  updated {check_resolutions()} resolutions")
    r = get_report()
    console.print(Panel("[bold]PER-COMBINATION CALIBRATION[/bold]", style="bright_cyan"))
    console.print(f"  total resolved: {r.total}\n")
    console.print(f"  {r.recommendation}")


def cmd_data(args):
    """Export/import the portable learning snapshot (trades, outcomes, calibration, cached
    market interpretations) so the agent's track record moves between machines via git."""
    import data_sync
    if args.action == "export":
        res = data_sync.export_data(args.file)
        console.print(f"[bright_green]Exported[/bright_green] -> {res['path']}")
        for t, n in res["counts"].items():
            console.print(f"  {t}: {n} rows")
        console.print("[dim]This file is gitignored (personal data — never pushed). Copy it "
                      "to the other machine's data/ folder (e.g. portable drive), then run: "
                      "python cli.py data import[/dim]")
    else:
        import sqlite3
        try:
            res = data_sync.import_data(args.file)
        except FileNotFoundError as e:
            console.print(f"[red]{e}[/red]")
            return
        except sqlite3.Error as e:
            console.print(f"[red]Import failed ({e}) — the snapshot may be from a newer "
                          "schema (git pull first) or corrupted. Nothing was committed.[/red]")
            return
        console.print(f"[bright_green]Imported[/bright_green] <- {res['path']}")
        for t, n in res["counts"].items():
            console.print(f"  {t}: {n} rows now in local DB")


def cmd_verify(args):
    import os
    import config
    console.print(Panel("[bold]MACRO EDGE AGENT — VERIFICATION[/bold]", style="bright_green"))
    ok = True

    v = sys.version_info
    console.print(f"  {'[bright_green]PASS[/bright_green]' if v >= (3,9) else '[red]FAIL[/red]'}  "
                  f"Python {v.major}.{v.minor}.{v.micro}")

    deps = ["httpx", "dotenv", "feedparser", "rich", "yfinance", "fastapi", "uvicorn", "cryptography"]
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
    console.print(f"  {'[bright_green]PASS[/bright_green]' if config.KALSHI_KEY_ID else '[dim]SKIP[/dim]'}  "
                  f"Kalshi API Key ID {'set' if config.KALSHI_KEY_ID else '(needed only for --live)'}")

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
        console.print(f"  [bright_green]PASS[/bright_green]  Kalshi API ({len(mk)} markets)")
    except Exception as e:  # noqa: BLE001
        console.print(f"  [yellow]WARN[/yellow]  Kalshi API — {e}")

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
    p = argparse.ArgumentParser(description="Kalshi Macro Edge Agent")
    sub = p.add_subparsers(dest="command")

    ps = sub.add_parser("start", help="launch all sub-agents + master")
    ps.add_argument("--only", choices=(*AGENTS, "resolver", "master"), default=None)
    ps.add_argument("--live", action="store_true")
    ps.add_argument("--items", default=None, help="comma-separated watchlist keys")
    ps.add_argument("--force", action="store_true", help="start even if a pidfile exists")
    ps.set_defaults(func=cmd_start)

    pstop = sub.add_parser("stop", help="gracefully stop running agents + UI")
    pstop.add_argument("--timeout", type=int, default=30, help="seconds to wait for clean exit")
    pstop.set_defaults(func=cmd_stop)

    pstat = sub.add_parser("status", help="show running processes + last heartbeats")
    pstat.set_defaults(func=cmd_status)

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

    psd = sub.add_parser("seed", help="seed calibration priors from resolved Kalshi markets")
    psd.add_argument("--limit", type=int, default=80, help="settled markets per series")
    psd.set_defaults(func=cmd_seed)

    pc = sub.add_parser("calibrate", help="per-combination accuracy report")
    pc.set_defaults(func=cmd_calibrate)

    pdt = sub.add_parser("data", help="export/import portable learning data (sync machines by file copy)")
    pdt.add_argument("action", choices=("export", "import"))
    pdt.add_argument("--file", default=None, help="snapshot path (default data/agent_data.sql)")
    pdt.set_defaults(func=cmd_data)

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

"""`dashboard` and `forensics label` verbs. Neither signs, sends or writes the ledger."""

from __future__ import annotations

import argparse
import asyncio
import os
import sys
from pathlib import Path
from typing import Any

import httpx

from pumpgrok.cli.codes import EXIT_CONFIG, EXIT_OK
from pumpgrok.cli.errors import _say
from pumpgrok.config.settings import Settings
from pumpgrok.ledger.paths import PAPER_LEDGER_PATH
from pumpgrok.replay.clock import WallClock
from pumpgrok.replay.rng import make_rng
from pumpgrok.reporting.dashboard import build_dashboard_model, render_dashboard
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.analytics import OutcomeLog, SnapshotLog, label_pending
from pumpgrok.tools.safety.forensics.helius import build_source, helius_rpc_endpoint

DEFAULT_DASHBOARD = Path("var") / "dashboard.html"


def dashboard_verb(args: argparse.Namespace, settings: Settings) -> int:
    """Write the offline desk dashboard from the read-only ledger and forensics logs."""
    f = settings.forensics
    clock = WallClock()
    model = build_dashboard_model(
        Path.cwd() / PAPER_LEDGER_PATH,
        snapshots=SnapshotLog(Path(f.snapshot_path)),
        outcomes=OutcomeLog(Path(f.outcome_path)),
        generated_at=clock.utc_iso(),
        pass_score=f.pass_score,
    )
    target = Path(str(args.out)) if args.out else DEFAULT_DASHBOARD
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(render_dashboard(model), encoding="utf-8")
    os.replace(tmp, target)
    _say(sys.stdout, f"dashboard written: {target}")
    return EXIT_OK


async def _label(settings: Settings) -> int:
    f = settings.forensics
    clock = WallClock()
    async with httpx.AsyncClient() as client:
        helius = helius_rpc_endpoint(f)
        endpoints = [helius] if helius else list(settings.rpc.endpoints)
        key = None if helius else settings.rpc.api_key
        rpc = RpcClient(endpoints, client, clock, make_rng(settings.replay.seed), api_key=key)
        return await label_pending(
            SnapshotLog(Path(f.snapshot_path)),
            OutcomeLog(Path(f.outcome_path)),
            build_source(f, rpc, client),
            now=int(clock.now()),
            horizon_s=f.outcome_horizon_s,
        )


def forensics_verb(args: argparse.Namespace, settings: Settings) -> int:
    """Label matured decision snapshots with their outcome (read-only chain reads)."""
    if args.cmd != "label":
        return EXIT_CONFIG
    if not settings.forensics.enabled:
        _say(sys.stderr, "forensics is off; set PUMPGROK_FORENSICS__ENABLED=true first")
        return EXIT_CONFIG
    wrote = asyncio.run(_label(settings))
    _say(sys.stdout, f"labelled {wrote} decision(s)")
    return EXIT_OK


def add_parsers(
    verbs: argparse._SubParsersAction[Any], mode_option: argparse.ArgumentParser
) -> None:
    dash = verbs.add_parser(
        "dashboard", parents=[mode_option], help="write the offline desk dashboard"
    )
    dash.add_argument("--out", default=None, help=f"HTML path (default {DEFAULT_DASHBOARD})")
    fx = verbs.add_parser("forensics", parents=[mode_option], help="dev-wallet forensics analytics")
    fx_cmd = fx.add_subparsers(dest="cmd", required=True)
    fx_cmd.add_parser("label", help="label decision snapshots older than the outcome horizon")

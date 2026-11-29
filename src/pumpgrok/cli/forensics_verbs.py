"""`dashboard` and `forensics label` verbs. Neither signs, sends or writes the ledger."""

from __future__ import annotations

import argparse
import asyncio
import sys
from pathlib import Path
from typing import Any

from pumpgrok.cli.codes import EXIT_CONFIG, EXIT_OK
from pumpgrok.cli.errors import _say
from pumpgrok.config.sections.core import _is_public_key_text
from pumpgrok.config.settings import Settings
from pumpgrok.replay.clock import WallClock
from pumpgrok.reporting.forensics_ops import (
    DEFAULT_DASHBOARD,
    flag_address,
    forensics_status,
    label_outcomes,
    write_dashboard,
)


def dashboard_verb(args: argparse.Namespace, settings: Settings) -> int:
    """Write the offline desk dashboard from the read-only ledger and forensics logs."""
    out = Path(str(args.out)) if args.out else None
    target = write_dashboard(settings.forensics, out, root=Path.cwd())
    _say(sys.stdout, f"dashboard written: {target}")
    return EXIT_OK


def _flag(args: argparse.Namespace, settings: Settings) -> int:
    address = str(args.address)
    if not _is_public_key_text(address):
        _say(sys.stderr, "not a Solana public key (base58, 32 bytes, on curve); nothing flagged")
        return EXIT_CONFIG
    added = flag_address(settings.forensics, address, at=int(WallClock().now()))
    _say(sys.stdout, f"flagged {address}" if added else f"already flagged: {address}")
    return EXIT_OK


def _status(settings: Settings) -> int:
    for line in forensics_status(settings.forensics):
        _say(sys.stdout, line)
    return EXIT_OK


def forensics_verb(args: argparse.Namespace, settings: Settings) -> int:
    """`label` matured snapshots, `flag` a known bad address, or print `status`."""
    if args.cmd == "flag":
        return _flag(args, settings)
    if args.cmd == "status":
        return _status(settings)
    if args.cmd != "label":
        return EXIT_CONFIG
    if not settings.forensics.enabled:
        _say(sys.stderr, "forensics is off; set PUMPGROK_FORENSICS__ENABLED=true first")
        return EXIT_CONFIG
    wrote = asyncio.run(
        label_outcomes(
            settings.forensics,
            rpc_endpoints=settings.rpc.endpoints,
            rpc_api_key=settings.rpc.api_key,
            seed=settings.replay.seed,
        )
    )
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
    flag = fx_cmd.add_parser("flag", help="add a known rugger or funder wallet to the flagged book")
    flag.add_argument("address", help="Solana public key (base58)")
    fx_cmd.add_parser("status", help="show forensics settings and log counts (never the key)")

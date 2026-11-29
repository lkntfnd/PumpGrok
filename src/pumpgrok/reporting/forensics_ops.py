"""Operator jobs behind `pumpgrok dashboard` and `pumpgrok forensics label`.

Takes the structural ForensicsOptions plus plain RPC values, so the journal seat never
imports config; the CLI (bot-02-risk) maps settings onto these arguments.
"""

from __future__ import annotations

import os
from collections.abc import Sequence
from pathlib import Path

import httpx
from pydantic import SecretStr

from pumpgrok.ledger.paths import PAPER_LEDGER_PATH
from pumpgrok.replay.clock import WallClock
from pumpgrok.replay.rng import make_rng
from pumpgrok.reporting.dashboard import build_dashboard_model, render_dashboard
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.analytics import OutcomeLog, SnapshotLog, label_pending
from pumpgrok.tools.safety.forensics.book import FlaggedBook
from pumpgrok.tools.safety.forensics.helius import build_source, helius_rpc_endpoint
from pumpgrok.tools.safety.forensics.options import ForensicsOptions

DEFAULT_DASHBOARD = Path("var") / "dashboard.html"


def write_dashboard(options: ForensicsOptions, out: Path | None, *, root: Path) -> Path:
    """Render the offline dashboard atomically; returns the written path."""
    model = build_dashboard_model(
        root / PAPER_LEDGER_PATH,
        snapshots=SnapshotLog(Path(options.snapshot_path)),
        outcomes=OutcomeLog(Path(options.outcome_path)),
        generated_at=WallClock().utc_iso(),
        pass_score=options.pass_score,
    )
    target = out or DEFAULT_DASHBOARD
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(render_dashboard(model), encoding="utf-8")
    os.replace(tmp, target)
    return target


async def label_outcomes(
    options: ForensicsOptions,
    *,
    rpc_endpoints: Sequence[str],
    rpc_api_key: SecretStr | None,
    seed: int,
) -> int:
    """Label matured snapshots over Helius when keyed, else the desk RPC list."""
    clock = WallClock()
    async with httpx.AsyncClient() as client:
        helius = helius_rpc_endpoint(options)
        endpoints = [helius] if helius else list(rpc_endpoints)
        key = None if helius else rpc_api_key
        rpc = RpcClient(endpoints, client, clock, make_rng(seed), api_key=key)
        return await label_pending(
            SnapshotLog(Path(options.snapshot_path)),
            OutcomeLog(Path(options.outcome_path)),
            build_source(options, rpc, client),
            now=int(clock.now()),
            horizon_s=options.outcome_horizon_s,
        )


def flag_address(options: ForensicsOptions, address: str, *, at: int) -> bool:
    """Add an operator-supplied address to the flagged book; False when already there.

    The caller validates ``address`` as a public key; entries carry code MANUAL.
    """
    book = FlaggedBook(Path(options.flagged_path))
    if address in book.addresses():
        return False
    book.flag(address, code="MANUAL", mint=None, at=at)
    return True


def forensics_status(options: ForensicsOptions) -> list[str]:
    """Plain status lines; reports whether a key is set, never the key."""
    keyed = bool(options.helius_api_key.get_secret_value())
    snaps = SnapshotLog(Path(options.snapshot_path)).read()
    outs = OutcomeLog(Path(options.outcome_path)).read()
    return [
        f"enabled: {'yes' if options.enabled else 'no'}",
        f"plan: {options.helius_plan}",
        f"helius key: {'set' if keyed else 'not set'}",
        f"reads via: {'Helius' if keyed else 'desk RPC list'}",
        f"pass score: {options.pass_score}",
        f"flagged addresses: {len(FlaggedBook(Path(options.flagged_path)).addresses())}",
        f"snapshots: {len(snaps)}",
        f"labelled: {len(outs)}",
    ]

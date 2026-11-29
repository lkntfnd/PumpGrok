"""Operator jobs behind `pumpgrok dashboard` and `pumpgrok forensics label`.

The CLI imports only this module, never ``pumpgrok.tools`` directly.
"""

from __future__ import annotations

import os
from pathlib import Path

import httpx

from pumpgrok.config.settings import Settings
from pumpgrok.ledger.paths import PAPER_LEDGER_PATH
from pumpgrok.replay.clock import WallClock
from pumpgrok.replay.rng import make_rng
from pumpgrok.reporting.dashboard import build_dashboard_model, render_dashboard
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.analytics import OutcomeLog, SnapshotLog, label_pending
from pumpgrok.tools.safety.forensics.helius import build_source, helius_rpc_endpoint

DEFAULT_DASHBOARD = Path("var") / "dashboard.html"


def write_dashboard(settings: Settings, out: Path | None, *, root: Path) -> Path:
    """Render the offline dashboard atomically; returns the written path."""
    f = settings.forensics
    model = build_dashboard_model(
        root / PAPER_LEDGER_PATH,
        snapshots=SnapshotLog(Path(f.snapshot_path)),
        outcomes=OutcomeLog(Path(f.outcome_path)),
        generated_at=WallClock().utc_iso(),
        pass_score=f.pass_score,
    )
    target = out or DEFAULT_DASHBOARD
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_suffix(target.suffix + ".tmp")
    tmp.write_text(render_dashboard(model), encoding="utf-8")
    os.replace(tmp, target)
    return target


async def label_outcomes(settings: Settings) -> int:
    """Label matured snapshots over Helius when keyed, else the desk RPC list."""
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

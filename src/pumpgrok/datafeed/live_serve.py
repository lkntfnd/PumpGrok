"""Production entry for the live-data paper desk: compose, serve until a stop signal, shut down.

The desk reads the canonical paper ledger, so ``pumpgrok state``, ``doctor`` and
``dashboard`` see its trades. Seat tools resolve through the operator grants; a missing
grant, forensics left off, or live mode refuses the start before any socket opens.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Mapping
from pathlib import Path

from pumpgrok.config.settings import Settings
from pumpgrok.datafeed.launches import Stage
from pumpgrok.datafeed.live_desk import FORENSICS_OFF, DeskConfig, LiveDesk, LiveDeskError
from pumpgrok.datafeed.logs import PUMP_PROGRAM_ID
from pumpgrok.datafeed.price import LivePriceSource
from pumpgrok.datafeed.transport import open_rpc_subscription
from pumpgrok.events.sources import SourceSupervisor
from pumpgrok.ledger.paths import PAPER_LEDGER_PATH
from pumpgrok.replay.clock import WallClock
from pumpgrok.replay.rng import make_rng
from pumpgrok.supervisor.health import HealthServer
from pumpgrok.supervisor.lifecycle import install_signal_handlers, shutdown
from pumpgrok.tools import build_live_operator_root

__all__ = ["PRICE_MAX_AGE_S", "run_live_desk", "serve_live_desk"]

log = logging.getLogger("pumpgrok.datafeed.live_serve")

#: A bonding curve moves only on trades, so a quiet curve keeps its price. Socket drops
#: still fence old prices through the source supervisor's connection generation.
PRICE_MAX_AGE_S = 300.0
LOGS_FILTER: list[object] = [{"mentions": [PUMP_PROGRAM_ID]}, {"commitment": "confirmed"}]


def logs_socket(ws_url: str) -> AsyncIterator[Mapping[str, object]]:
    """The pump program's logs subscription on ``ws_url`` (keyless wss URL)."""
    return open_rpc_subscription(ws_url, "logsSubscribe", LOGS_FILTER)


async def serve_live_desk(
    settings: Settings,
    *,
    ws_url: str,
    repo_root: Path,
    data_dir: Path = Path("var"),
    health_host: str = "127.0.0.1",
    health_port: int = 0,
) -> int:
    """Run the desk until SIGINT or SIGTERM. Returns the shutdown exit code."""
    if settings.effective_mode != "paper":
        raise LiveDeskError("the live-data desk runs in paper mode only")
    if not settings.forensics.enabled:
        raise LiveDeskError(FORENSICS_OFF)
    clock = WallClock()
    config = DeskConfig(
        buy_lamports=settings.limits.min_trade_lamports,
        slippage_bps=settings.limits.max_slippage_bps,
    )
    health = SourceSupervisor(
        clock, make_rng(settings.replay.seed), path=data_dir / "live-desk-cursor.sqlite"
    )
    prices = LivePriceSource(
        clock=clock,
        health=health,
        max_age_s=PRICE_MAX_AGE_S,
        max_observations=config.book_capacity * 2,
    )
    root = build_live_operator_root(
        data_dir=data_dir / "desk",
        repo_root=repo_root,
        settings=settings,
        clock=clock,
        ledger_path=PAPER_LEDGER_PATH,
        live_source=prices,
        seed=settings.replay.seed,
    )
    health_path = str(data_dir / "health.json")
    try:
        desk = LiveDesk(
            root=root,
            prices=prices,
            health=health,
            clock=clock,
            config=config,
            filter_cfg=settings.filter,
            exits=settings.exits,
            seed=settings.replay.seed,
            health_path=health_path,
        )
    except BaseException:
        await root.client.aclose()
        health.close()
        root.store.close()
        raise
    server = HealthServer(clock, desk.supervisor.health_status, desk.supervisor.ready)
    feed = asyncio.ensure_future(desk.feed(lambda: logs_socket(ws_url)))
    try:
        if health_port > 0:
            bound = await server.start(health_host, health_port)
            log.info("live desk health on %s:%d", health_host, bound)
        install_signal_handlers(desk.supervisor.request_stop)
        log.info("live desk serving, autonomy=%s", desk.supervisor.autonomy_level)
        await desk.supervisor.serve_forever()
    finally:
        feed.cancel()
        with contextlib.suppress(asyncio.CancelledError):
            await feed
        await desk.close()
        code = await shutdown(
            desk.supervisor,
            store=root.store,
            health_path=health_path,
            journal_dir=str(data_dir / "journal"),
            trades_path=str(data_dir / "trades.jsonl"),
        )
        with contextlib.suppress(Exception):
            await server.stop()
        root.store.close()
        log.info("live desk stopped (%d held)", len(desk.book.at(Stage.BOUGHT)))
    return code


def run_live_desk(
    settings: Settings,
    *,
    ws_url: str,
    repo_root: Path,
    data_dir: Path = Path("var"),
    health_host: str = "127.0.0.1",
    health_port: int = 0,
) -> int:
    """Blocking entry: create the data directory, then serve the desk until stopped."""
    data_dir.mkdir(parents=True, exist_ok=True)
    return asyncio.run(
        serve_live_desk(
            settings,
            ws_url=ws_url,
            repo_root=repo_root,
            data_dir=data_dir,
            health_host=health_host,
            health_port=health_port,
        )
    )

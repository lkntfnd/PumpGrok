"""Production entry for the live-data paper desk: compose, serve until a stop signal, shut down.

The desk reads the canonical paper ledger, so ``pumpgrok state``, ``doctor`` and
``dashboard`` see its trades. Seat tools resolve through the operator grants; a missing
grant, forensics left off, or live mode refuses the start before any socket opens.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from collections.abc import AsyncIterator, Callable, Mapping
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

from pumpgrok.config.settings import Settings
from pumpgrok.datafeed.curve_account import CurveAccountReader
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
from pumpgrok.tools.onchain.rpc import RpcClient

__all__ = ["PRICE_MAX_AGE_S", "http_url", "run_live_desk", "serve_live_desk"]

log = logging.getLogger("pumpgrok.datafeed.live_serve")

#: A bonding curve moves only on trades, so a quiet curve keeps its price. Socket drops
#: still fence old prices through the source supervisor's connection generation.
PRICE_MAX_AGE_S = 300.0
LOGS_FILTER: list[object] = [{"mentions": [PUMP_PROGRAM_ID]}, {"commitment": "confirmed"}]


def logs_socket(ws_url: str) -> AsyncIterator[Mapping[str, object]]:
    """The pump program's logs subscription on ``ws_url`` (keyless wss URL)."""
    return open_rpc_subscription(ws_url, "logsSubscribe", LOGS_FILTER)


def http_url(ws_url: str) -> str:
    """The HTTP RPC URL of a websocket RPC URL: ``wss`` becomes ``https``, ``ws`` ``http``."""
    parts = urlsplit(ws_url)
    scheme = {"wss": "https", "ws": "http"}.get(parts.scheme)
    if scheme is None:
        raise ValueError("the logs endpoint must be a ws or wss URL")
    return urlunsplit((scheme, parts.netloc, parts.path, parts.query, ""))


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
    health_path = str(data_dir / "health.json")
    try:
        root = build_live_operator_root(
            data_dir=data_dir / "desk",
            repo_root=repo_root,
            settings=settings,
            clock=clock,
            ledger_path=PAPER_LEDGER_PATH,
            live_source=prices,
            seed=settings.replay.seed,
        )
    except BaseException:
        health.close()
        raise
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
            curve_reader=CurveAccountReader(
                RpcClient([http_url(ws_url)], root.client, clock, make_rng(settings.replay.seed))
            ),
        )
        held = await desk.reseed_held()
    except BaseException:
        await root.client.aclose()
        health.close()
        root.store.close()
        raise
    log.info("live desk resumed %d open position(s)", held)
    return await _serve(
        desk,
        ws_url=ws_url,
        data_dir=data_dir,
        health_path=health_path,
        health_host=health_host,
        health_port=health_port,
    )


def _stop_on_feed_death(desk: LiveDesk) -> Callable[[asyncio.Task[None]], None]:
    """A feed that ends on its own leaves the desk blind: stop the supervisor instead."""

    def done(task: asyncio.Task[None]) -> None:
        if task.cancelled():
            return
        log.error("logs feed ended unexpectedly: %r", task.exception())
        desk.supervisor.request_stop("feed_ended")

    return done


async def _serve(
    desk: LiveDesk,
    *,
    ws_url: str,
    data_dir: Path,
    health_path: str,
    health_host: str,
    health_port: int,
) -> int:
    server = HealthServer(desk.clock, desk.supervisor.health_status, desk.supervisor.ready)
    feed = asyncio.ensure_future(desk.feed(lambda: logs_socket(ws_url)))
    feed.add_done_callback(_stop_on_feed_death(desk))
    code = 1
    try:
        if health_port > 0:
            bound = await server.start(health_host, health_port)
            log.info("live desk health on %s:%d", health_host, bound)
        install_signal_handlers(desk.supervisor.request_stop)
        log.info("live desk serving, autonomy=%s", desk.supervisor.autonomy_level())
        await desk.supervisor.serve_forever()
    finally:
        # No new entries while seats drain: a BUY placed now would have no feed behind it
        desk.halt_entries()
        feed.cancel()
        with contextlib.suppress(Exception, asyncio.CancelledError):
            await feed
        try:
            code = await shutdown(
                desk.supervisor,
                store=desk.root.store,
                health_path=health_path,
                journal_dir=str(data_dir / "journal"),
                trades_path=str(data_dir / "trades.jsonl"),
            )
        finally:
            await desk.close()
            with contextlib.suppress(Exception):
                await server.stop()
            desk.root.store.close()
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

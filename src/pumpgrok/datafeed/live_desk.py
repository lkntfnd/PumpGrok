"""Live-data paper desk: pump.fun launches from program logs, screened, paper-traded.

One process. A logs websocket feeds the launch book and the live price source; the
ten-seat supervisor ticks on the injected clock. The rug seat screens every launch the
candidate filter admits (``safety.score_report``, which runs dev-wallet forensics), the
sniper buys a launch that passed through its granted ``exec.place``, and the exit seat
sells on the exit rules. Every order still goes through the risk engine, which refuses a
BUY without a fresh forensics PASS. Paper only: the desk refuses to build in live mode or
with forensics off, so no BUY can skip the dev-wallet check.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import math
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final, Protocol, cast

from pumpgrok.config.settings import ExitsSettings, FilterSettings
from pumpgrok.core.ids import Clock, CorrelationId, IdFactory, bind_correlation
from pumpgrok.core.side_effect import SideEffect
from pumpgrok.core.tool import Tool
from pumpgrok.datafeed.curve_account import CurveAccountReader, bonding_curve_address
from pumpgrok.datafeed.events import CurveObservation
from pumpgrok.datafeed.launches import Launch, LaunchBook, Stage
from pumpgrok.datafeed.logs import _TRUNCATED, _notification_value, _pump_payloads
from pumpgrok.datafeed.price import LIVE_SOURCE, LivePriceSource
from pumpgrok.engine.pipeline import BUY, decide_token, tick_to_candidate
from pumpgrok.events.sources import SourceSupervisor
from pumpgrok.execution.paper_adapter import CurveSnapshot, PaperAdapter
from pumpgrok.logging.json import bind_seat
from pumpgrok.replay.rng import make_rng
from pumpgrok.supervisor.exit_rules import ExitRules
from pumpgrok.supervisor.scheduler.replay_runtime import _await_order
from pumpgrok.supervisor.scheduler.supervisor import Supervisor
from pumpgrok.supervisor.seat_task import SeatContext
from pumpgrok.tools import OperatorRoot
from pumpgrok.tools.onchain.pump_events import (
    CompleteEvent,
    CreateEvent,
    EventDecodeError,
    TradeEvent,
    decode_program_data,
)

__all__ = [
    "DESK_SEAT_CADENCES",
    "FORENSICS_OFF",
    "DeskConfig",
    "LiveDesk",
    "LiveDeskError",
    "ScoreReportScreener",
    "Screener",
]

log = logging.getLogger("pumpgrok.datafeed.live_desk")

SNIPER, EXIT, RUG = "bot-04-sniper", "bot-06-exit", "bot-05-rug"
#: Seats that act on the feed run every tick; the rest keep the supervisor defaults.
DESK_SEAT_CADENCES: dict[str, float] = {SNIPER: 1.0, RUG: 2.0, EXIT: 2.0}
#: Equity checks need a mark younger than ``mtm_interval_s`` (60 s); mark at half of it.
MARK_EVERY_S = 30.0
FILLED = frozenset({"filled", "partial"})
#: Ticket ids are ``SOL-YYYYMMDD-NNN``; rows that carry one seed the day's next number.
MAX_TICKETS_PER_DAY = 999
TICKET_ROWS = ("ApprovalRecorded", "OrderPlaced", "OrderRejected", "PositionOpened")

Cycle = Callable[[SeatContext], Awaitable[Mapping[str, Any] | None]]
SocketOpener = Callable[[], AsyncIterator[Mapping[str, object]]]


FORENSICS_OFF = (
    "dev-wallet forensics is off; set PUMPGROK_FORENSICS__ENABLED=true and "
    "PUMPGROK_FORENSICS__HELIUS_API_KEY so every BUY is screened"
)


class LiveDeskError(ValueError):
    """The live-data paper desk refused to build."""


class Screener(Protocol):
    async def __call__(self, launch: Launch) -> str | None:
        """Why ``launch`` must not be bought, or None when the safety screen cleared it."""


@dataclass(frozen=True)
class DeskConfig:
    buy_lamports: int
    slippage_bps: int
    book_capacity: int = 512
    idle_ttl_s: float = 600.0
    screen_concurrency: int = 4


#: Sniper outcome for a ready launch with no fresh price yet; it stays ready.
WAITING_FOR_PRICE: Final[str] = "waiting:no_fresh_price"
#: Sniper outcome for an expired verdict while every screening slot is busy.
WAITING_FOR_SCREEN: Final[str] = "waiting:screen_slot"
#: Screens per launch, the first included; each costs a forensics pass on Helius.
MAX_SCREENS: Final[int] = 3


#: A held mint's curve account is read at most this often while its price is fenced.
ACCOUNT_READ_EVERY_S: Final[float] = 2.0


def _curve_address_or_empty(mint: str) -> str:
    try:
        return bonding_curve_address(mint)
    except ValueError:
        return ""


class ScoreReportScreener:
    """Production screen: the rug seat's granted ``safety.score_report`` with the creator.

    With forensics enabled the report runs the dev-wallet pass, which records its verdict
    in the risk engine's creator screen. A KILL recommendation refuses the launch here.
    """

    def __init__(self, tool: Tool, ids: IdFactory, buy_lamports: int) -> None:
        self._tool = tool
        self._ids = ids
        self._buy_lamports = buy_lamports

    async def __call__(self, launch: Launch) -> str | None:
        payload = self._tool.spec.input_model.model_validate(
            {
                "mint": launch.mint,
                "curve_account": launch.curve_account,
                "creator": launch.creator,
                "intended_size_lamports": self._buy_lamports,
            }
        )
        with bind_seat(RUG), bind_correlation(CorrelationId.new(self._ids)):
            out = await self._tool(payload)
        report = out.model_dump(mode="json")
        if report["verdict_recommendation"] == "KILL":
            failed = [c["id"] for c in report["checks"] if c.get("status") != "pass"]
            return f"score_report KILL {','.join(failed)}".rstrip()
        return None


class _LiveCurves:
    """The exit rules' curve reads over the live price source and the launch book.

    A held mint without a fresh price is refreshed from its curve account first, so a
    reconnect or a quiet token never leaves its exit rules blind.
    """

    def __init__(
        self,
        prices: LivePriceSource,
        book: LaunchBook,
        refresh: Callable[[str], Awaitable[bool]] | None = None,
    ) -> None:
        self._prices = prices
        self._book = book
        self._refresh = refresh

    async def curve(self, mint: str) -> CurveSnapshot | None:
        snapshot = await self._prices.curve(mint)
        if snapshot is None and self._refresh is not None and await self._refresh(mint):
            snapshot = await self._prices.curve(mint)
        return snapshot

    def last_open_reserves(self, mint: str) -> tuple[int, int] | None:
        launch = self._book.get(mint)
        return None if launch is None else (launch.s_lamports, launch.t_units)


def _granted(root: OperatorRoot, seat: str, tool: str, ceiling: SideEffect, ids: IdFactory) -> Tool:
    try:
        with bind_correlation(CorrelationId.new(ids)):
            return root.registry.find(tool, max_side_effect=ceiling, bot=root.manifests[seat])
    except Exception as exc:
        raise LiveDeskError(
            f"{seat} has no grant for {tool}: run "
            f"`pumpgrok onboarding access --seat {seat} --tool {tool} --allow`"
        ) from exc


class LiveDesk:
    """The composed desk: feed with :meth:`feed`, tick with ``supervisor``, then :meth:`close`."""

    def __init__(
        self,
        *,
        root: OperatorRoot,
        prices: LivePriceSource,
        health: SourceSupervisor,
        clock: Clock,
        config: DeskConfig,
        filter_cfg: FilterSettings,
        exits: ExitsSettings,
        screener: Screener | None = None,
        seed: int = 0,
        health_path: str | None = None,
        curve_reader: CurveAccountReader | None = None,
    ) -> None:
        screen = root.risk.creator_screen
        if screen is None:
            raise LiveDeskError(FORENSICS_OFF)
        if not isinstance(root.adapter, PaperAdapter):
            raise LiveDeskError("the live-data desk trades on the paper adapter only")
        self.root, self.prices, self.health, self.clock = root, prices, health, clock
        self.config = config
        self.filter_cfg = filter_cfg
        self.book = LaunchBook(capacity=config.book_capacity, idle_ttl_s=config.idle_ttl_s)
        self.ids = IdFactory(clock, make_rng(seed))
        self._screen = screen
        self._adapter: PaperAdapter = root.adapter
        self._buy = _granted(root, SNIPER, "exec.place", SideEffect.PAPER_WRITE, self.ids)
        self._sell = _granted(root, EXIT, "exec.place", SideEffect.PAPER_WRITE, self.ids)
        self._screener = screener or ScoreReportScreener(
            _granted(root, RUG, "safety.score_report", SideEffect.READ, self.ids),
            self.ids,
            config.buy_lamports,
        )
        self.exits = ExitRules(
            store=root.store,
            curves=cast(Any, _LiveCurves(prices, self.book, self.refresh_held_price)),
            exits=exits,
            clock=clock,
            place_sell=self._place_sell,
            graduate=self._close_graduated,
        )
        self._curve_reader = curve_reader
        self._account_reads: dict[str, float] = {}
        self._screening: set[asyncio.Task[None]] = set()
        self._inflight: set[str] = set()
        self._last_mark = -MARK_EVERY_S
        self._orders = 0
        self._ticket_day = ""
        self._entries_halted = False
        self._ticket_seq = 0
        self.stats: dict[str, int] = {
            "frames": 0,
            "malformed": 0,
            "truncated": 0,
            "events": 0,
            "non_sol_quote": 0,
            "account_reads": 0,
        }
        self.supervisor = Supervisor(
            store=root.store,
            clock=clock,
            rng=make_rng(seed),
            cycles=self.cycles(),
            mode="paper",
            source="paper",
            correlation_id="desk",
            notifier=None,
            health_path=health_path,
            risk=root.risk,
            seat_cadences=DESK_SEAT_CADENCES,
        )

    async def reseed_held(self) -> int:
        """Put every position already open in the ledger back in the book as bought.

        The book is in memory and the ledger outlives the process: without this a position
        held across a restart would get no price from the feed, so no exit rule could fire.
        """
        now = self.clock.now()
        held = 0
        for position in await self._adapter.positions():
            launch = Launch(
                mint=position.mint,
                creator="",
                curve_account=_curve_address_or_empty(position.mint),
                name="",
                uri="",
                created_at=now,
                last_trade_at=now,
                s_lamports=0,
                t_units=0,
                stage=Stage.BOUGHT,
            )
            held += self.book.create(launch)
        return held

    async def refresh_held_price(self, mint: str) -> bool:
        """Price a held mint from its curve account; at most once per ``ACCOUNT_READ_EVERY_S``.

        Only bought launches are refreshed: entries still price from trade events alone.
        Returns True when a fresh observation was stored.
        """
        launch = self.book.get(mint)
        if self._curve_reader is None or launch is None or launch.stage is not Stage.BOUGHT:
            return False
        now = self.clock.now()
        if now - self._account_reads.get(mint, -math.inf) < ACCOUNT_READ_EVERY_S:
            return False
        self._account_reads[mint] = now
        account = launch.curve_account or _curve_address_or_empty(mint)
        if not account:
            return False
        state = await self._curve_reader.read(account)
        if state is None:
            return False
        launch.s_lamports = state.virtual_sol_reserves_lamports
        launch.t_units = state.virtual_token_reserves_units
        launch.real_sol_lamports = state.real_sol_reserves_lamports
        launch.complete = launch.complete or state.complete
        self.stats["account_reads"] += 1
        try:
            self.prices.observe_account_read(
                CurveObservation(
                    mint=mint,
                    ts_utc=self.clock.utc_iso(),
                    s_lamports=launch.s_lamports,
                    t_units=launch.t_units,
                    complete=launch.complete,
                    source=LIVE_SOURCE,
                )
            )
        except OverflowError:
            log.warning("live price capacity full; %s not priced", mint[:8])
            return False
        return True

    # -- feed ---------------------------------------------------------------

    def apply_frame(self, frame: Mapping[str, object]) -> int:
        """Fold one logs notification into the book and the price source. Returns events applied."""
        self.stats["frames"] += 1
        extracted = _notification_value(frame)
        if extracted is None:
            self.stats["malformed"] += 1
            return 0
        now = self.clock.now()
        self.health.note_frame(now)
        _signature, err, logs = extracted
        if err is not None:
            return 0
        if _TRUNCATED in logs:
            self.stats["truncated"] += 1
        applied = 0
        for _position, payload in _pump_payloads(logs):
            try:
                event = decode_program_data(payload)
            except EventDecodeError:
                continue
            applied += self._apply_event(event, now)
        self.stats["events"] += applied
        return applied

    def _apply_event(self, event: object, now: float) -> int:
        if isinstance(event, CreateEvent):
            return int(
                self.book.create(
                    Launch(
                        mint=event.mint,
                        creator=event.creator or event.user,
                        curve_account=event.bonding_curve,
                        name=event.name,
                        uri=event.uri,
                        created_at=now,
                        last_trade_at=now,
                        s_lamports=event.virtual_sol_reserves,
                        t_units=event.virtual_token_reserves,
                    )
                )
            )
        if isinstance(event, TradeEvent):
            return self._apply_trade(event, now)
        if isinstance(event, CompleteEvent):
            launch = self.book.complete(event.mint)
            if launch is None:
                return 0
            self._observe(launch)
            return 1
        return 0

    def _apply_trade(self, event: TradeEvent, now: float) -> int:
        if event.virtual_sol_reserves == 0:
            # A curve quoted in another token reports zero SOL reserves; it has no
            # SOL price, so an unbought launch leaves the book.
            held = self.book.get(event.mint)
            if held is not None and held.stage is not Stage.BOUGHT:
                self.book.drop(event.mint)
                self.stats["non_sol_quote"] += 1
            return 0
        launch = self.book.trade(
            event.mint,
            user=event.user,
            is_buy=event.is_buy,
            s_lamports=event.virtual_sol_reserves,
            t_units=event.virtual_token_reserves,
            real_sol_lamports=event.real_sol_reserves,
            at=now,
        )
        if launch is None:
            return 0
        if event.virtual_token_reserves > 0:
            self._observe(launch)
        return 1

    def _observe(self, launch: Launch) -> None:
        if launch.s_lamports <= 0 or launch.t_units <= 0:
            return
        try:
            self.prices.observe(
                CurveObservation(
                    mint=launch.mint,
                    ts_utc=self.clock.utc_iso(),
                    s_lamports=launch.s_lamports,
                    t_units=launch.t_units,
                    complete=launch.complete,
                    source=LIVE_SOURCE,
                )
            )
        except OverflowError:
            log.warning("live price capacity full; %s not priced", launch.mint[:8])

    async def feed(self, open_socket: SocketOpener) -> None:
        """Read the logs socket until cancelled; reconnect with the source supervisor's backoff."""
        while True:
            try:
                async for frame in open_socket():
                    self.apply_frame(frame)
                log.warning("logs socket closed; reconnecting")
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                log.warning("logs socket failed (%s); reconnecting", type(exc).__name__)
            self.health.note_failure()
            await self.clock.sleep(self.health.next_delay_s())

    # -- seats --------------------------------------------------------------

    def cycles(self) -> dict[str, Cycle]:
        return {
            "bot-00-chief": self._chief,
            "bot-01-scout": self._scout,
            "bot-02-risk": self._risk,
            "bot-03-whale": self._whale,
            SNIPER: self._sniper,
            RUG: self._rug,
            EXIT: self._exit,
            "bot-07-shill": self._idle,
            "bot-08-signal": self._idle,
            "bot-09-journal": self._journal,
        }

    async def _chief(self, ctx: SeatContext) -> dict[str, Any]:
        return {"autonomy": ctx.autonomy_level}

    async def _scout(self, ctx: SeatContext) -> dict[str, Any]:
        stages = {stage.value: len(self.book.at(stage)) for stage in Stage}
        return {**stages, "overflow": self.book.overflow, **self.stats}

    async def _risk(self, ctx: SeatContext) -> dict[str, Any]:
        await self._refresh_marks()
        halt = self.root.risk.evaluate_halts(source="paper", correlation_id=ctx.correlation_id)
        return {"halt": halt}

    async def _whale(self, ctx: SeatContext) -> dict[str, Any]:
        return {"feed": str(self.health.status_at(self.clock.now()))}

    async def _idle(self, ctx: SeatContext) -> dict[str, Any]:
        return {}

    async def _journal(self, ctx: SeatContext) -> dict[str, Any]:
        return {"orders": self._orders}

    async def _rug(self, ctx: SeatContext) -> dict[str, Any]:
        """Expire idle launches, then screen each one the candidate filter now admits."""
        if self._entries_halted:
            return {"halted": True}
        now = self.clock.now()
        expired = self.book.expire(now)
        started = 0
        for launch in self.book.at(Stage.WATCHING):
            if len(self._screening) >= self.config.screen_concurrency:
                break
            if launch.complete or not self._admitted(launch, now):
                continue
            self.book.advance(launch.mint, Stage.SCREENING)
            self._start_screen(launch)
            started += 1
        return {"expired": len(expired), "screening": len(self._screening), "started": started}

    def _start_screen(self, launch: Launch) -> None:
        launch.screens += 1
        task = asyncio.ensure_future(self._screen_one(launch))
        self._screening.add(task)
        task.add_done_callback(self._screening.discard)

    def _rescreen_if_expired(self, launch: Launch) -> str | None:
        """Re-screen a ready launch whose forensics verdict expired while it waited.

        Returns the sniper outcome when the launch cannot be bought now, None when its
        verdict is still fresh. The forensics cache lives as long as the verdict, so an
        expired verdict always reruns the dev check rather than restamping an old one.
        """
        if self._screen.refusal(launch.mint, self.clock.now()) is None:
            return None
        if launch.screens >= MAX_SCREENS:
            self.book.drop(launch.mint)
            return "dropped:screen_expired"
        if len(self._screening) >= self.config.screen_concurrency:
            return WAITING_FOR_SCREEN
        self.book.rescreen(launch.mint)
        self._start_screen(launch)
        return "rescreening"

    def _admitted(self, launch: Launch, now: float) -> bool:
        verdict = decide_token(tick_to_candidate(launch.row(now)), self.filter_cfg, now)
        return verdict.decision == BUY

    async def _screen_one(self, launch: Launch) -> None:
        try:
            refusal = await self._screener(launch)
            if refusal is None:
                refusal = self._screen.refusal(launch.mint, self.clock.now())
        except Exception as exc:
            refusal = f"screen failed: {type(exc).__name__}"
        if refusal is not None:
            log.info("skip %s (%s)", launch.mint[:8], refusal)
            self.book.drop(launch.mint)
            return
        self.book.advance(launch.mint, Stage.READY)

    def halt_entries(self) -> None:
        """Stop screening and buying; exits keep running. Used at shutdown."""
        self._entries_halted = True

    async def _sniper(self, ctx: SeatContext) -> dict[str, Any]:
        if ctx.observe_only or self._entries_halted:
            return {"orders": 0, "observe_only": ctx.observe_only}
        results: dict[str, str] = {}
        for launch in self.book.at(Stage.READY):
            outcome = self._rescreen_if_expired(launch) or await self._buy_one(launch.mint)
            results[launch.mint] = outcome
            if outcome not in (WAITING_FOR_PRICE, WAITING_FOR_SCREEN):
                log.info("buy %s: %s", launch.mint[:8], outcome)
        return {"orders": len(results), "results": results}

    async def _buy_one(self, mint: str) -> str:
        """Buy one ready launch. Each await can let the feed evict it, so recheck first."""
        launch = self.book.get(mint)
        if launch is None or launch.stage is not Stage.READY:
            return "skipped:left_book"
        ticket = await self._claim(mint)
        if not ticket.startswith("SOL-"):
            return ticket
        self._inflight.add(mint)
        try:
            await self._refresh_marks(force=True)
            status, reason = await self._place_buy(launch, ticket)
        except Exception as exc:
            # The order may or may not exist: keep it bought, the exit seat releases it if flat
            log.warning("buy %s failed: %s", mint[:8], type(exc).__name__)
            return f"error:{type(exc).__name__}"
        finally:
            self._inflight.discard(mint)
        if status not in FILLED:
            self.book.drop(mint)
            return f"{status}:{reason}"
        return status

    async def _claim(self, mint: str) -> str:
        """Move a ready launch to bought with its ticket, or say why it is skipped."""
        # The curve read also fills the reserves cache the risk liquidity floor reads.
        # A reconnect or a quiet spell fences the last price; the launch stays ready
        # until its next trade prices it again, or idle expiry drops it.
        if await self.prices.curve(mint) is None:
            return WAITING_FOR_PRICE
        if not self.book.advance(mint, Stage.BOUGHT):
            return "skipped:left_book"
        ticket = self._ticket()
        if ticket is None:
            self.book.drop(mint)
            return "skipped:tickets_exhausted"
        return ticket

    async def _exit(self, ctx: SeatContext) -> dict[str, Any]:
        sold = [] if ctx.observe_only else await self.exits.check(self.clock.now())
        held = {position.mint for position in await self._adapter.positions()}
        closed = [
            launch.mint
            for launch in self.book.at(Stage.BOUGHT)
            if launch.mint not in held and launch.mint not in self._inflight
        ]
        for mint in closed:
            self.book.drop(mint)
        return {"rule_sells": len(sold), "open": len(held), "released": len(closed)}

    # -- orders -------------------------------------------------------------

    def _ticket(self) -> str | None:
        """The next unused BUY ticket of the UTC day, or None once the day's 999 are used.

        Seeded from the ledger on the first BUY of a day, so a restart never reissues a
        ticket the exit rules have already closed.
        """
        day = datetime.fromtimestamp(self.clock.now(), UTC).strftime("%Y%m%d")
        if day != self._ticket_day:
            prefix = f"SOL-{day}-"
            used = [
                int(ticket[len(prefix) :])
                for row in self.root.store.read(types=list(TICKET_ROWS), limit=None)
                if isinstance(ticket := (row.get("payload") or {}).get("ticket_id"), str)
                and ticket.startswith(prefix)
                and ticket[len(prefix) :].isdigit()
            ]
            self._ticket_day, self._ticket_seq = day, max(used, default=0)
        if self._ticket_seq >= MAX_TICKETS_PER_DAY:
            return None
        self._ticket_seq += 1
        self._orders += 1
        return f"SOL-{day}-{self._ticket_seq:03d}"

    async def _settle(self, tool: Tool, seat: str, fields: dict[str, Any]) -> tuple[str, str]:
        decision_id = self.ids.ulid()
        payload = tool.spec.input_model.model_validate(
            {
                **fields,
                "decision_id": decision_id,
                "max_slippage_bps": self.config.slippage_bps,
                "approval_id": f"apr-{self.ids.ulid()}",
            }
        )
        with bind_seat(seat), bind_correlation(CorrelationId.new(self.ids)):
            settled = await _await_order(self.clock, tool(payload))
        result = settled.model_dump(mode="json")
        return str(result["status"]), str(result["reason"] or "")

    async def _place_buy(self, launch: Launch, ticket: str) -> tuple[str, str]:
        return await self._settle(
            self._buy,
            SNIPER,
            {
                "ticket_id": ticket,
                "mint": launch.mint,
                "side": "buy",
                "size_lamports": self.config.buy_lamports,
            },
        )

    async def _place_sell(self, mint: str, ticket: str, units: int, rule: str) -> dict[str, Any]:
        status, reason = await self._settle(
            self._sell,
            EXIT,
            {
                "ticket_id": ticket,
                "mint": mint,
                "side": "sell",
                "token_units": units,
                "exit_reason": rule,
            },
        )
        return {"status": status, "reason": reason}

    async def _close_graduated(self, mint: str, last_s: int, last_t: int) -> dict[str, Any] | None:
        with bind_seat(EXIT):
            return await self._adapter.close_on_graduation(
                mint, last_s=last_s, last_t=last_t, source="paper"
            )

    async def _refresh_marks(self, *, force: bool = False) -> None:
        now = self.clock.now()
        if not force and now - self._last_mark < MARK_EVERY_S:
            return
        self._last_mark = now
        await self._adapter.mark_open_positions(source="paper")

    # -- lifecycle ----------------------------------------------------------

    async def drain_screening(self) -> None:
        """Wait for every screening task in flight (tests, shutdown)."""
        if self._screening:
            await asyncio.gather(*list(self._screening), return_exceptions=True)

    async def close(self) -> None:
        for task in list(self._screening):
            task.cancel()
        await self.drain_screening()
        with contextlib.suppress(Exception):
            await self.root.client.aclose()
        self.health.close()

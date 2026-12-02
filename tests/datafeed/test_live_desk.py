from __future__ import annotations

import asyncio
import base64
import struct
from collections.abc import AsyncIterator, Mapping
from pathlib import Path
from typing import Any

import pytest

import pumpgrok.tools as tools_module
from pumpgrok.config.settings import FilterSettings, load_settings
from pumpgrok.core.ids import IdFactory
from pumpgrok.datafeed.curve_account import bonding_curve_address
from pumpgrok.datafeed.launches import Launch, Stage
from pumpgrok.datafeed.live_desk import DeskConfig, LiveDesk, LiveDeskError, ScoreReportScreener
from pumpgrok.datafeed.logs import PUMP_PROGRAM_ID
from pumpgrok.datafeed.price import LivePriceSource
from pumpgrok.events.sources import SourceSupervisor
from pumpgrok.ledger.autonomy import autonomy_rows
from pumpgrok.ledger.store import LedgerStore
from pumpgrok.replay.clock import FixtureClock, format_ts_utc
from pumpgrok.replay.rng import make_rng
from pumpgrok.risk.creator_screen import ScreenEntry
from pumpgrok.supervisor.seat_task import SeatContext
from pumpgrok.tools import OperatorRoot, compose_operator_root, ensure_paper_genesis
from pumpgrok.tools.onchain import pump_events
from pumpgrok.tools.onchain.curve_layout import CurveState
from pumpgrok.tools.onchain.pump_events import _base58
from pumpgrok.tools.safety.score_report import SCORE_SPEC

ROOT = Path(__file__).resolve().parents[2]
START = 1_764_547_200.0
TRADE_DISC = bytes.fromhex("bddb7fd34ee661ee")
CREATE_DISC = bytes.fromhex("1b72a94ddeeb6376")


def _raw(n: int) -> bytes:
    return bytes([n]) * 32


MINT, CURVE, CREATOR = _base58(_raw(11)), _base58(_raw(12)), _base58(_raw(13))
BUYERS = [_raw(20 + i) for i in range(6)]


def _u64(v: int) -> bytes:
    return struct.pack("<Q", v)


def _str(v: str) -> bytes:
    raw = v.encode()
    return struct.pack("<I", len(raw)) + raw


def _create(vsol: int, vtok: int) -> bytes:
    return CREATE_DISC + (
        _str("Alpha")
        + _str("ALPHA")
        + _str("https://ipfs.io/ipfs/alpha")
        + _raw(11)
        + _raw(12)
        + _raw(13)
        + _raw(13)
        + struct.pack("<q", 0)
        + _u64(vtok)
        + _u64(vsol)
        + _u64(0)
        + _u64(1_000_000_000_000_000)
    )


def _trade(user: bytes, *, is_buy: bool, vsol: int, vtok: int) -> bytes:
    return TRADE_DISC + (
        _raw(11)
        + _u64(100_000_000)
        + _u64(3_000_000_000_000)
        + (b"\x01" if is_buy else b"\x00")
        + user
        + struct.pack("<q", 0)
        + _u64(vsol)
        + _u64(vtok)
        + _u64(max(vsol - 30_000_000_000, 0))
        + _u64(0)
        + _raw(1)
        + _u64(95)
        + _u64(0)
        + _raw(13)
        + _u64(5)
        + _u64(0)
        + b"\x00"
        + _u64(0) * 3
        + struct.pack("<q", 0)
        + _str("buy" if is_buy else "sell")
        + b"\x00"
    )


def _frame(*events: bytes, sig: str = "sig") -> dict[str, object]:
    logs = [f"Program {PUMP_PROGRAM_ID} invoke [1]"]
    logs += [f"Program data: {base64.b64encode(e).decode()}" for e in events]
    logs.append(f"Program {PUMP_PROGRAM_ID} success")
    value = {"signature": sig, "err": None, "logs": logs}
    return {"jsonrpc": "2.0", "method": "logsNotification", "params": {"result": {"value": value}}}


class _Screener:
    """Fake rug screen: writes the forensics verdict the risk engine will read."""

    def __init__(self, root: OperatorRoot, clock: FixtureClock, verdict: str) -> None:
        self.root, self.clock, self.verdict = root, clock, verdict
        self.screened: list[str] = []

    async def __call__(self, launch: Launch) -> str | None:
        self.screened.append(launch.creator)
        screen = self.root.risk.creator_screen
        assert screen is not None
        codes = ("RUGGER_LINK",) if self.verdict == "KILL" else ()
        screen.record(launch.mint, ScreenEntry(self.verdict, codes, self.clock.now()))  # type: ignore[arg-type]
        return None


def _desk(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    *,
    forensics: bool = True,
    verdict: str = "PASS",
    fresh: bool = True,
    curve_reader: Any = None,
) -> tuple[LiveDesk, _Screener | None, FixtureClock]:
    clock = FixtureClock(start=START)
    ledger = tmp_path / "ledger.sqlite"
    settings = load_settings()
    if fresh:
        store = LedgerStore(str(ledger))
        ensure_paper_genesis(store, settings.risk)
        store.append_batch(
            autonomy_rows(
                "autonomous-paper",
                "human:test",
                previous="manual-ticket",
                ts_utc=format_ts_utc(START),
                source="paper",
                correlation_id="desk",
            )
        )
        store.close()
    monkeypatch.setattr(
        tools_module, "build_forensics_runner", lambda *a, **k: object() if forensics else None
    )
    health = SourceSupervisor(clock, make_rng(1), path=tmp_path / "cursor.sqlite")
    prices = LivePriceSource(clock=clock, health=health, max_age_s=300.0, max_observations=64)
    root = compose_operator_root(
        data_dir=tmp_path / "desk",
        repo_root=ROOT,
        settings=settings,
        clock=clock,
        ledger_path=ledger,
        live_source=prices,
        p_drop=0.0,
    )
    screener = _Screener(root, clock, verdict)
    try:
        desk = LiveDesk(
            root=root,
            prices=prices,
            health=health,
            clock=clock,
            config=DeskConfig(buy_lamports=10_000_000, slippage_bps=300),
            filter_cfg=FilterSettings(min_unique_buyers=5, min_age_seconds=120.0),
            exits=settings.exits,
            screener=screener,
            curve_reader=curve_reader,
        )
    except LiveDeskError:
        asyncio.run(root.client.aclose())
        root.store.close()
        health.close()
        raise
    return desk, screener, clock


def _launch_and_buyers(desk: LiveDesk, clock: FixtureClock) -> None:
    vsol, vtok = 30_000_000_000, 1_073_000_000_000_000
    desk.apply_frame(_frame(_create(vsol, vtok), sig="create"))
    for i, buyer in enumerate(BUYERS):
        clock.advance_to(START + 10 * (i + 1))
        vsol += 1_000_000_000
        vtok -= 30_000_000_000_000
        desk.apply_frame(_frame(_trade(buyer, is_buy=True, vsol=vsol, vtok=vtok), sig=f"t{i}"))
    clock.advance_to(START + 130)


async def _one_pass(desk: LiveDesk) -> dict[str, Mapping[str, Any] | None]:
    cycles = desk.cycles()
    results: dict[str, Mapping[str, Any] | None] = {}
    for seat in ("bot-05-rug", "bot-04-sniper"):
        ctx = SeatContext(seat_id=seat, clock=desk.clock, rng=make_rng(0), store=desk.root.store)
        results[seat] = await cycles[seat](ctx)
        await desk.drain_screening()
    return results


def _rows(desk: LiveDesk, kind: str) -> list[dict[str, Any]]:
    return [row for row in desk.root.store.read(limit=None) if row.get("type") == kind]


def test_a_screened_launch_reaches_the_paper_adapter_which_refuses_unverified_prices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)

        result = asyncio.run(_one_pass(desk))

        assert screener is not None and screener.screened == [CREATOR]
        assert result["bot-04-sniper"] == {
            "orders": 1,
            "results": {MINT: "rejected:data_unavailable"},
        }
        [rejected] = _rows(desk, "OrderRejected")
        assert rejected["payload"]["detail"].startswith("rpc entry price is not admitted")
        assert _rows(desk, "PositionOpened") == []
        assert len(desk.book) == 0
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_dev_killed_by_forensics_is_never_bought(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, _screener, clock = _desk(tmp_path, monkeypatch, verdict="KILL")
    try:
        _launch_and_buyers(desk, clock)

        asyncio.run(_one_pass(desk))

        assert _rows(desk, "OrderRejected") == []
        assert _rows(desk, "PositionOpened") == []
        assert len(desk.book) == 0
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_launch_the_filter_refuses_is_not_screened(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, screener, clock = _desk(tmp_path, monkeypatch)
    try:
        desk.apply_frame(_frame(_create(30_000_000_000, 1_073_000_000_000_000)))
        clock.advance_to(START + 130)

        asyncio.run(_one_pass(desk))

        assert screener is not None and screener.screened == []
        assert [launch.stage for launch in desk.book] == [Stage.WATCHING]
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_the_desk_refuses_to_build_with_forensics_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    with pytest.raises(LiveDeskError, match="forensics is off"):
        _desk(tmp_path, monkeypatch, forensics=False)


def test_creator_trades_never_count_as_buyers(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, _screener, _clock = _desk(tmp_path, monkeypatch)
    try:
        desk.apply_frame(_frame(_create(30_000_000_000, 1_073_000_000_000_000)))
        desk.apply_frame(
            _frame(_trade(_raw(13), is_buy=True, vsol=31_000_000_000, vtok=10**15), sig="dev")
        )

        launch = desk.book.get(MINT)
        assert launch is not None
        assert (launch.buyers, launch.s_lamports, launch.creator) == (
            set(),
            31_000_000_000,
            CREATOR,
        )
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


class _ScoreTool:
    def __init__(self, verdict: str) -> None:
        self.spec = SCORE_SPEC
        self.verdict = verdict
        self.calls: list[dict[str, Any]] = []

    async def __call__(self, payload: Any) -> Any:
        self.calls.append(payload.model_dump())
        verdict = self.verdict

        class _Out:
            def model_dump(self, mode: str = "json") -> dict[str, Any]:
                checks = [{"id": "authorities", "status": "fail" if verdict == "KILL" else "pass"}]
                return {"verdict_recommendation": verdict, "checks": checks}

        return _Out()


@pytest.mark.parametrize(
    ("verdict", "refusal"), [("CLEAR", None), ("KILL", "score_report KILL authorities")]
)
def test_score_report_screener_passes_the_creator_and_refuses_a_kill(
    verdict: str, refusal: str | None
) -> None:
    tool = _ScoreTool(verdict)
    screener = ScoreReportScreener(
        tool,
        IdFactory(FixtureClock(start=START), make_rng(1)),
        10_000_000,
    )
    launch = Launch(
        mint=MINT,
        creator=CREATOR,
        curve_account=CURVE,
        name="Alpha",
        uri="u",
        created_at=START,
        last_trade_at=START,
        s_lamports=1,
        t_units=1,
    )

    assert asyncio.run(screener(launch)) == refusal
    assert (tool.calls[0]["mint"], tool.calls[0]["creator"], tool.calls[0]["curve_account"]) == (
        MINT,
        CREATOR,
        CURVE,
    )


async def _frames(*frames: dict[str, object]) -> AsyncIterator[dict[str, object]]:
    for frame in frames:
        yield frame


def test_feed_reconnects_after_a_socket_failure_and_keeps_reading(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, _screener, _clock = _desk(tmp_path, monkeypatch)
    opened: list[int] = []

    def opener() -> AsyncIterator[dict[str, object]]:
        opened.append(len(opened))
        if len(opened) == 1:
            return _broken(_frame(_create(30_000_000_000, 1_073_000_000_000_000)))
        if len(opened) == 2:
            return _frames(_frame(_trade(BUYERS[0], is_buy=True, vsol=31 * 10**9, vtok=10**15)))
        raise asyncio.CancelledError

    slept: list[float] = []

    async def _no_wait(seconds: float) -> None:
        slept.append(seconds)

    monkeypatch.setattr(desk.health, "next_delay_s", lambda: 1.5)
    monkeypatch.setattr(desk.clock, "sleep", _no_wait)
    try:
        with pytest.raises(asyncio.CancelledError):
            asyncio.run(desk.feed(opener))

        launch = desk.book.get(MINT)
        assert opened == [0, 1, 2]
        assert slept == [1.5, 1.5]
        assert launch is not None and launch.buyers == {_base58(BUYERS[0])}
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


async def _broken(*frames: dict[str, object]) -> AsyncIterator[dict[str, object]]:
    for frame in frames:
        yield frame
    raise ConnectionError("socket dropped")


def _admit_live_prices(monkeypatch: pytest.MonkeyPatch) -> None:
    """Test-only: simulate a human-reviewed event decoder, which opens the real price gate."""
    monkeypatch.setattr(pump_events, "EVENT_DECODE_REVIEWED_BY", "human:test")
    monkeypatch.setattr(pump_events, "EVENT_DECODE_STATUS", "VERIFIED")


async def _seat(desk: LiveDesk, seat: str) -> Mapping[str, Any] | None:
    ctx = SeatContext(seat_id=seat, clock=desk.clock, rng=make_rng(0), store=desk.root.store)
    return await desk.cycles()[seat](ctx)


def test_a_filled_buy_is_held_then_sold_on_the_stop_loss(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, _screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        result = asyncio.run(_one_pass(desk))
        assert result["bot-04-sniper"] == {"orders": 1, "results": {MINT: "filled"}}
        assert [launch.stage for launch in desk.book] == [Stage.BOUGHT]

        clock.advance_to(START + 140)
        desk.apply_frame(
            _frame(_trade(BUYERS[1], is_buy=False, vsol=20_000_000_000, vtok=10**15), sig="dump")
        )
        exit_result = asyncio.run(_seat(desk, "bot-06-exit"))

        assert exit_result == {"rule_sells": 1, "open": 0, "released": 1}
        [closed] = _rows(desk, "PositionClosed")
        assert closed["payload"]["mint"] == MINT
        assert len(desk.book) == 0
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_restarted_desk_reseeds_open_positions_and_continues_tickets(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, _screener, clock = _desk(tmp_path, monkeypatch)
    _launch_and_buyers(desk, clock)
    asyncio.run(_one_pass(desk))
    asyncio.run(desk.close())
    desk.root.store.close()

    again, _screener2, _clock2 = _desk(tmp_path, monkeypatch, fresh=False)
    try:
        assert asyncio.run(again.reseed_held()) == 1
        assert [(launch.mint, launch.stage) for launch in again.book] == [(MINT, Stage.BOUGHT)]
        assert again._ticket() == "SOL-20251201-002"
    finally:
        asyncio.run(again.close())
        again.root.store.close()


def test_a_launch_evicted_before_its_buy_is_skipped(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, _screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_seat(desk, "bot-05-rug"))
        asyncio.run(desk.drain_screening())
        desk.book.drop(MINT)

        assert asyncio.run(desk._buy_one(MINT)) == "skipped:left_book"
        assert _rows(desk, "OrderRejected") == []
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_curve_quoted_in_another_token_leaves_the_book_unpriced(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, screener, clock = _desk(tmp_path, monkeypatch)
    try:
        desk.apply_frame(_frame(_create(30_000_000_000, 1_073_000_000_000_000), sig="create"))
        for i, buyer in enumerate(BUYERS):
            clock.advance_to(START + 10 * (i + 1))
            desk.apply_frame(
                _frame(_trade(buyer, is_buy=True, vsol=0, vtok=10**15 - i), sig=f"q{i}")
            )
        clock.advance_to(START + 130)

        result = asyncio.run(_one_pass(desk))

        assert len(desk.book) == 0
        assert desk.stats["non_sol_quote"] == 1
        assert asyncio.run(desk.prices.curve(MINT)) is None
        assert screener is not None and screener.screened == []
        assert result["bot-04-sniper"] == {"orders": 0, "results": {}}
        assert _rows(desk, "OrderRejected") == []
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_ready_launch_without_a_fresh_price_waits_for_its_next_trade(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, _screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_seat(desk, "bot-05-rug"))
        asyncio.run(desk.drain_screening())
        assert [launch.stage for launch in desk.book] == [Stage.READY]

        desk.health.note_failure()  # a reconnect fences every stored price
        result = asyncio.run(_seat(desk, "bot-04-sniper"))
        assert result == {"orders": 1, "results": {MINT: "waiting:no_fresh_price"}}
        assert [launch.stage for launch in desk.book] == [Stage.READY]

        clock.advance_to(START + 135)
        desk.apply_frame(
            _frame(
                _trade(BUYERS[0], is_buy=True, vsol=37_000_000_000, vtok=890 * 10**12),
                sig="after-reconnect",
            )
        )
        result = asyncio.run(_seat(desk, "bot-04-sniper"))
        assert result == {"orders": 1, "results": {MINT: "filled"}}
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


class _Reader:
    """Fake curve account reads: a scripted state per call, counting reads."""

    def __init__(self, state: CurveState | None) -> None:
        self.state = state
        self.reads: list[str] = []

    async def read(self, curve_account: str) -> CurveState | None:
        self.reads.append(curve_account)
        return self.state


def _dumped_curve() -> CurveState:
    return CurveState(
        virtual_sol_reserves_lamports=20_000_000_000,
        virtual_token_reserves_units=10**15,
        real_sol_reserves_lamports=0,
        real_token_reserves_units=10**15 - 279_900_000_000_000,
        total_supply_units=10**15,
        complete=False,
    )


def test_a_held_position_with_a_fenced_price_exits_from_its_curve_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    reader = _Reader(_dumped_curve())
    desk, _screener, clock = _desk(tmp_path, monkeypatch, curve_reader=reader)
    try:
        _launch_and_buyers(desk, clock)
        assert asyncio.run(_one_pass(desk))["bot-04-sniper"] == {
            "orders": 1,
            "results": {MINT: "filled"},
        }
        # The socket drops and the token never trades again: no event will price it.
        clock.advance_to(START + 140)
        desk.health.note_failure()

        exit_result = asyncio.run(_seat(desk, "bot-06-exit"))

        assert reader.reads == [CURVE]
        assert desk.stats["account_reads"] == 1
        assert exit_result == {"rule_sells": 1, "open": 0, "released": 1}
        [closed] = _rows(desk, "PositionClosed")
        assert closed["payload"]["reason"] == "stop_loss"
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_account_reads_are_throttled_and_never_price_an_entry(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    reader = _Reader(None)
    desk, _screener, clock = _desk(tmp_path, monkeypatch, curve_reader=reader)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_seat(desk, "bot-05-rug"))
        asyncio.run(desk.drain_screening())
        desk.health.note_failure()
        assert asyncio.run(desk.refresh_held_price(MINT)) is False  # ready, not bought
        assert reader.reads == []

        desk.book.advance(MINT, Stage.BOUGHT)
        assert asyncio.run(desk.refresh_held_price(MINT)) is False  # read failed
        assert asyncio.run(desk.refresh_held_price(MINT)) is False  # throttled
        clock.advance_to(START + 133)
        asyncio.run(desk.refresh_held_price(MINT))
        assert reader.reads == [CURVE, CURVE]
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_reseeded_position_knows_its_curve_account(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, _screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_one_pass(desk))
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()
    again, _s, _c = _desk(tmp_path, monkeypatch, fresh=False)
    try:
        assert asyncio.run(again.reseed_held()) == 1
        [held] = list(again.book)
        assert held.curve_account == bonding_curve_address(MINT)
    finally:
        asyncio.run(again.close())
        again.root.store.close()


def test_a_ready_launch_whose_verdict_expired_is_screened_again_then_bought(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _admit_live_prices(monkeypatch)
    desk, screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_seat(desk, "bot-05-rug"))
        asyncio.run(desk.drain_screening())
        assert screener is not None and len(screener.screened) == 1

        clock.advance_to(START + 130 + 121)  # the verdict is now past its 120 s life
        desk.apply_frame(
            _frame(
                _trade(BUYERS[0], is_buy=True, vsol=37_000_000_000, vtok=890 * 10**12),
                sig="late",
            )
        )
        assert asyncio.run(_seat(desk, "bot-04-sniper")) == {
            "orders": 1,
            "results": {MINT: "rescreening"},
        }
        asyncio.run(desk.drain_screening())
        assert len(screener.screened) == 2

        assert asyncio.run(_seat(desk, "bot-04-sniper")) == {
            "orders": 1,
            "results": {MINT: "filled"},
        }
        assert _rows(desk, "OrderRejected") == []
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()


def test_a_launch_is_dropped_after_its_last_allowed_screen_expires(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    desk, screener, clock = _desk(tmp_path, monkeypatch)
    try:
        _launch_and_buyers(desk, clock)
        asyncio.run(_seat(desk, "bot-05-rug"))
        asyncio.run(desk.drain_screening())
        now = START + 130
        outcomes = []
        for _ in range(3):
            now += 121
            clock.advance_to(now)
            outcomes.append(asyncio.run(_seat(desk, "bot-04-sniper")))
            asyncio.run(desk.drain_screening())
        assert [o["results"][MINT] for o in outcomes if o] == [
            "rescreening",
            "rescreening",
            "dropped:screen_expired",
        ]
        assert screener is not None and len(screener.screened) == 3
        assert len(desk.book) == 0
    finally:
        asyncio.run(desk.close())
        desk.root.store.close()

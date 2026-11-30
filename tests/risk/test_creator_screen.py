"""Creator screen: with forensics attached, a BUY needs a fresh PASS; sells never consult it."""

from __future__ import annotations

import asyncio
import random
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from typing import get_args

import pytest

import pumpgrok.tools as tools_module
from pumpgrok.config.settings import load_settings
from pumpgrok.core.adapter import OrderRequest
from pumpgrok.core.ids import IdFactory
from pumpgrok.core.risk_budget import RiskBudget
from pumpgrok.ledger.store import LedgerStore
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.risk.creator_screen import (
    SCREEN_TTL_S,
    VERDICTS,
    CreatorScreen,
    ScreenEntry,
    ScreeningProvider,
)
from pumpgrok.risk.engine import RiskEngine
from pumpgrok.tools import build_operator_registry
from pumpgrok.tools.safety.forensics.model import DevForensicsReport, Finding, Verdict

ROOT = Path(__file__).resolve().parents[2]
START = datetime(2026, 10, 21, 0, 0, 0, tzinfo=UTC).timestamp()
EQUITY = 10_000_000_000
MINT = "So11111111111111111111111111111111111111112"
CREATOR = "4Nd1mBQtrMJVYVfKf2PJy9NZUZdTAsp7D4xWLs4gDB4T"
BIG_RESERVES = (42_000_000_000, 764_000_000_000_000)


def _engine(tmp_path: Path, clock: FixtureClock, screen: CreatorScreen | None) -> RiskEngine:
    store = LedgerStore(str(tmp_path / "ledger.sqlite"))
    store.set_meta("initial_equity_lamports", str(EQUITY))
    store.set_meta("source", "paper")
    return RiskEngine(
        store=store,
        ids=IdFactory(clock, random.Random(11)),
        clock=clock,
        autonomy="manual-ticket",
        budget=RiskBudget(),
        get_reserves=lambda _mint: BIG_RESERVES,
        creator_screen=screen,
    )


def _order(side: str, decision_id: str = "01ARZ3NDEKTSV4RRFFQ69G5FAV") -> OrderRequest:
    return OrderRequest(
        ticket_id="SOL-20260201-001",
        mint=MINT,
        side=side,
        decision_id=decision_id,
        size_lamports=200_000_000,
        max_slippage_bps=50,
        approval_id="apr-01ARZ3NDEKTSV4RRFFQ69G5FAW",
        correlation_id="test",
    )


def _report(verdict: Verdict, *kill_codes: str) -> DevForensicsReport:
    return DevForensicsReport(
        verdict=verdict,
        trust_score=Decimal(80),
        findings=tuple(Finding(code, "kill", "test") for code in kill_codes),
        components={},
        linked_wallets=(),
        cluster_share=Decimal(0),
        blind_reasons=(),
    )


def test_screen_verdicts_match_the_forensics_verdict_literal() -> None:
    assert frozenset(get_args(Verdict)) == VERDICTS


def test_buy_without_a_verdict_is_refused(tmp_path: Path) -> None:
    engine = _engine(tmp_path, FixtureClock(start=START), CreatorScreen())

    decision = engine.check(_order("buy"), seat="bot-04-sniper")

    assert (decision.passed, decision.reason) == (False, "creator_screen")


@pytest.mark.parametrize(
    ("report", "detail"),
    [
        (_report("KILL", "PRIOR_DUMP"), "forensics KILL PRIOR_DUMP"),
        (_report("LOW_TRUST"), "forensics LOW_TRUST"),
        (_report("BLIND"), "forensics BLIND"),
        (None, "forensics BLIND"),
    ],
)
def test_buy_refused_unless_the_verdict_is_pass(
    tmp_path: Path, report: DevForensicsReport | None, detail: str
) -> None:
    clock = FixtureClock(start=START)
    screen = CreatorScreen()
    screen.record_report(MINT, report, at=clock.now())
    engine = _engine(tmp_path, clock, screen)

    decision = engine.check(_order("buy"), seat="bot-04-sniper")

    assert (decision.passed, decision.reason) == (False, "creator_screen")
    assert screen.refusal(MINT, clock.now()) == f"{detail} mint={MINT}"


def test_fresh_pass_admits_and_an_aged_pass_refuses_the_same_order(tmp_path: Path) -> None:
    clock = FixtureClock(start=START)
    screen = CreatorScreen()
    screen.record(MINT, ScreenEntry("PASS", (), clock.now()))
    engine = _engine(tmp_path, clock, screen)
    order = _order("buy")

    admitted = engine.check(order, seat="bot-04-sniper")
    clock.jump(SCREEN_TTL_S + 1)
    aged = engine.check(order, seat="bot-04-sniper")

    assert admitted.reason != "creator_screen"
    assert (aged.passed, aged.reason) == (False, "creator_screen")


def test_a_kill_after_a_pass_is_not_served_from_the_decision_cache(tmp_path: Path) -> None:
    clock = FixtureClock(start=START)
    screen = CreatorScreen()
    screen.record(MINT, ScreenEntry("PASS", (), clock.now()))
    engine = _engine(tmp_path, clock, screen)
    order = _order("buy")

    engine.check(order, seat="bot-04-sniper")
    screen.record(MINT, ScreenEntry("KILL", ("DEV_SELLING_NOW",), clock.now()))
    after = engine.check(order, seat="bot-04-sniper")

    assert (after.passed, after.reason) == (False, "creator_screen")


def test_sells_never_consult_the_screen(tmp_path: Path) -> None:
    engine = _engine(tmp_path, FixtureClock(start=START), CreatorScreen())

    decision = engine.check(_order("sell"), seat="bot-06-exit", exit_reason="stop_loss")

    assert decision.reason != "creator_screen"


def test_no_screen_attached_leaves_buys_to_the_other_steps(tmp_path: Path) -> None:
    engine = _engine(tmp_path, FixtureClock(start=START), None)

    decision = engine.check(_order("buy"), seat="bot-04-sniper")

    assert decision.reason != "creator_screen"


def test_screening_provider_records_what_the_runner_returns() -> None:
    clock = FixtureClock(start=START)
    screen = CreatorScreen()

    class _Runner:
        async def run(self, mint: str, creator: str) -> DevForensicsReport | None:
            return _report("KILL", "RUGGER_LINK")

    provider = ScreeningProvider(_Runner(), screen, clock)
    report = asyncio.run(provider.run(MINT, CREATOR))

    assert report is not None and report.verdict == "KILL"
    assert screen.refusal(MINT, clock.now()) == f"forensics KILL RUGGER_LINK mint={MINT}"


def test_capacity_evicts_the_oldest_mint() -> None:
    screen = CreatorScreen(capacity=1)
    screen.record("mint-a", ScreenEntry("PASS", (), START))
    screen.record("mint-b", ScreenEntry("PASS", (), START))

    assert screen.refusal("mint-a", START) == "no forensics verdict for mint=mint-a"
    assert screen.refusal("mint-b", START) is None


def _registry_engine(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, *, enabled: bool
) -> RiskEngine:
    built: list[RiskEngine] = []

    class _RecordingEngine(RiskEngine):
        def __init__(self, *args: object, **kwargs: object) -> None:
            super().__init__(*args, **kwargs)  # type: ignore[arg-type]
            built.append(self)

    monkeypatch.setattr(tools_module, "RiskEngine", _RecordingEngine)
    settings = load_settings()
    forensics = settings.forensics.model_copy(
        update={
            "enabled": enabled,
            "flagged_path": str(tmp_path / "flagged.json"),
            "snapshot_path": str(tmp_path / "snapshots.jsonl"),
        }
    )
    settings = settings.model_copy(update={"forensics": forensics})
    _reg, _manifests, client = build_operator_registry(
        data_dir=tmp_path / "desk",
        repo_root=ROOT,
        settings=settings,
        clock=FixtureClock(start=START),
        ledger_path=tmp_path / "ledger.sqlite",
        p_drop=0.0,
    )
    asyncio.run(client.aclose())
    assert len(built) == 1
    return built[0]


def test_enabled_forensics_gates_buys_at_the_composition_root(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _registry_engine(tmp_path, monkeypatch, enabled=True)

    decision = engine.check(_order("buy"), seat="bot-04-sniper")

    assert engine.creator_screen is not None
    assert (decision.passed, decision.reason) == (False, "creator_screen")


def test_disabled_forensics_attaches_no_screen(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = _registry_engine(tmp_path, monkeypatch, enabled=False)

    assert engine.creator_screen is None

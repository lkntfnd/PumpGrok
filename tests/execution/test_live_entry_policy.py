"""The live entry policy reads LIVE_RPC; it admits prices only with a reviewed event decoder."""

from __future__ import annotations

from pathlib import Path

import pytest

from pumpgrok.datafeed.price import LivePriceSource
from pumpgrok.events.sources import SourceSupervisor
from pumpgrok.execution.entry_hook import BoundEntryPolicy
from pumpgrok.execution.paper_adapter.models import CurveSnapshot
from pumpgrok.execution.paper_factory import _compose_live
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.replay.rng import make_rng
from pumpgrok.tools.onchain import pump_events
from pumpgrok.tools.onchain.curve_layout import CurveProvenance


def _source(tmp_path: Path) -> tuple[LivePriceSource, SourceSupervisor]:
    clock = FixtureClock(start=1_000.0)
    health = SourceSupervisor(clock, make_rng(1), path=tmp_path / "cursor.sqlite")
    return LivePriceSource(clock=clock, health=health, max_age_s=60.0, max_observations=4), health


def _snapshot(source: str) -> CurveSnapshot:
    return CurveSnapshot(
        mint="m", s_lamports=31_000_000_000, t_units=10**15, complete=False, source=source, ts=1.0
    )


def test_a_live_binding_reads_live_rpc_and_waits_for_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, health = _source(tmp_path)
    try:
        policy = BoundEntryPolicy(live, supported=(LivePriceSource,), live=True)
        assert policy.provenance is CurveProvenance.LIVE_RPC
        assert policy.check_snapshot(_snapshot("rpc")) is not None

        monkeypatch.setattr(pump_events, "EVENT_DECODE_REVIEWED_BY", "human:reviewer")
        monkeypatch.setattr(pump_events, "EVENT_DECODE_STATUS", "VERIFIED")
        assert policy.check_snapshot(_snapshot("rpc")) is None
        assert policy.check_snapshot(_snapshot("fixture")) is not None
    finally:
        health.close()


def test_an_unbound_policy_admits_nothing_even_when_reviewed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    live, health = _source(tmp_path)
    try:
        monkeypatch.setattr(pump_events, "EVENT_DECODE_REVIEWED_BY", "human:reviewer")
        monkeypatch.setattr(pump_events, "EVENT_DECODE_STATUS", "VERIFIED")
        policy = BoundEntryPolicy(live, supported=(LivePriceSource,))
        assert policy.provenance is CurveProvenance.UNKNOWN
        assert policy.check_snapshot(_snapshot("rpc")) is not None
    finally:
        health.close()


def test_a_policy_cannot_bind_replay_and_live_at_once(tmp_path: Path) -> None:
    live, health = _source(tmp_path)
    try:
        with pytest.raises(ValueError, match="not both"):
            BoundEntryPolicy(
                live,
                supported=(LivePriceSource,),
                replay=object(),  # type: ignore[arg-type]
                live=True,
            )
    finally:
        health.close()


def test_the_paper_factory_binds_the_live_source_as_live_rpc(tmp_path: Path) -> None:
    live, health = _source(tmp_path)
    try:
        policy, served = _compose_live(
            live, replay=None, price_source=None, source="paper", reserves_observer=None
        )
        assert served is live
        assert isinstance(policy, BoundEntryPolicy)
        assert policy.provenance is CurveProvenance.LIVE_RPC
    finally:
        health.close()

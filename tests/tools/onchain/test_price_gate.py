"""Entry price admission fails closed unless replay is verified or live events are reviewed."""

from __future__ import annotations

import ast
from pathlib import Path

import pytest

from pumpgrok.tools.onchain import curve_layout, pump_events
from pumpgrok.tools.onchain.curve_layout import CurveProvenance, rpc_curve_price_allowed

NON_REPLAY_PROVENANCES = [
    CurveProvenance.UNVERIFIED_FIXTURE,
    CurveProvenance.LIVE_RPC,
    CurveProvenance.UNKNOWN,
]


@pytest.mark.parametrize("provenance", NON_REPLAY_PROVENANCES)
def test_non_replay_snapshot_labelled_fixture_is_refused(provenance: CurveProvenance) -> None:
    assert rpc_curve_price_allowed(curve_source="fixture", provenance=provenance) is False


def test_verified_replay_provenance_is_admitted() -> None:
    assert (
        rpc_curve_price_allowed(curve_source="fixture", provenance=CurveProvenance.VERIFIED_REPLAY)
        is True
    )


@pytest.mark.parametrize(
    "source",
    ["unknown_live_feed", "solana_rpc", "rpc:verified", "RPC", "rpc", "rest", "pumpportal"],
)
def test_unknown_source_is_refused_even_with_verified_replay(source: str) -> None:
    assert (
        rpc_curve_price_allowed(curve_source=source, provenance=CurveProvenance.VERIFIED_REPLAY)
        is False
    )


@pytest.mark.parametrize("source", ["unknown_live_feed", "rpc", "rest", "pumpportal", "fixture"])
def test_unknown_provenance_is_refused_for_any_source(source: str) -> None:
    assert rpc_curve_price_allowed(curve_source=source, provenance=CurveProvenance.UNKNOWN) is False


def test_live_rpc_is_refused_even_with_verified_layout(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(curve_layout, "LAYOUT_STATUS", "VERIFIED")
    assert rpc_curve_price_allowed(curve_source="rpc", provenance=CurveProvenance.LIVE_RPC) is False


def test_provenance_argument_is_required() -> None:
    with pytest.raises(TypeError):
        rpc_curve_price_allowed(curve_source="fixture")  # type: ignore[call-arg]


def _review_events(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pump_events, "EVENT_DECODE_REVIEWED_BY", "human:reviewer")
    monkeypatch.setattr(pump_events, "EVENT_DECODE_STATUS", "VERIFIED")


def test_an_unreviewed_event_decoder_refuses_live_rpc() -> None:
    # tests/conftest.py runs every test unreviewed, whatever the shipped value.
    assert pump_events.EVENT_DECODE_REVIEWED_BY is None
    assert pump_events.EVENT_DECODE_STATUS == "ASSUMED"
    assert rpc_curve_price_allowed(curve_source="rpc", provenance=CurveProvenance.LIVE_RPC) is False


def test_the_shipped_reviewer_is_a_named_human() -> None:
    tree = ast.parse(Path(pump_events.__file__).read_text("utf-8"))
    [value] = [
        node.value
        for node in tree.body
        if isinstance(node, ast.AnnAssign)
        and isinstance(node.target, ast.Name)
        and node.target.id == "EVENT_DECODE_REVIEWED_BY"
    ]
    assert isinstance(value, ast.Constant)
    assert isinstance(value.value, str)
    assert value.value.startswith("human:")
    assert pump_events.decode_status(reviewed_by=value.value) == "VERIFIED"


def test_a_reviewed_event_decoder_admits_live_rpc(monkeypatch: pytest.MonkeyPatch) -> None:
    _review_events(monkeypatch)
    assert rpc_curve_price_allowed(curve_source="rpc", provenance=CurveProvenance.LIVE_RPC) is True


def test_a_verified_status_without_a_reviewer_is_refused(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(pump_events, "EVENT_DECODE_STATUS", "VERIFIED")
    assert rpc_curve_price_allowed(curve_source="rpc", provenance=CurveProvenance.LIVE_RPC) is False


@pytest.mark.parametrize("source", ["fixture", "RPC", "rpc:verified", "pumpportal", "rest"])
def test_reviewed_events_admit_only_the_live_label(
    monkeypatch: pytest.MonkeyPatch, source: str
) -> None:
    _review_events(monkeypatch)
    assert (
        rpc_curve_price_allowed(curve_source=source, provenance=CurveProvenance.LIVE_RPC) is False
    )


@pytest.mark.parametrize(
    "provenance", [CurveProvenance.UNVERIFIED_FIXTURE, CurveProvenance.UNKNOWN]
)
def test_reviewed_events_do_not_admit_other_provenances(
    monkeypatch: pytest.MonkeyPatch, provenance: CurveProvenance
) -> None:
    _review_events(monkeypatch)
    for source in ("rpc", "fixture"):
        assert rpc_curve_price_allowed(curve_source=source, provenance=provenance) is False

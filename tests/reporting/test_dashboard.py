"""Desk dashboard: model from the paper ledger + forensics logs, self-contained HTML."""

from __future__ import annotations

import json
import re
from decimal import Decimal
from pathlib import Path

from pumpgrok.ledger.store import LedgerStore
from pumpgrok.reporting.dashboard import build_dashboard_model, render_dashboard
from pumpgrok.tools.safety.forensics.analytics import Outcome, OutcomeLog, Snapshot, SnapshotLog

INITIAL = 1_000_000_000
DAY = "2026-10-20"
MINT = "So11111111111111111111111111111111111111112"
CID = "01J0000000000000000000000"


def _append(store: LedgerStore, type: str, payload: dict[str, object], ts: str) -> None:
    store.append(
        ts_utc=ts,
        source="paper",
        correlation_id=CID,
        idempotency_key=f"{type}-{ts}",
        type=type,
        payload=payload,
    )


def _ledger(path: Path, *, close: bool) -> Path:
    ledger = path / "ledger.sqlite"
    store = LedgerStore(ledger)
    try:
        store.set_meta("initial_equity_lamports", str(INITIAL))
        _append(
            store,
            "FillRecorded",
            {
                "source": "paper",
                "order_id": "o1",
                "decision_id": "d1",
                "side": "buy",
                "mint": MINT,
                "filled_lamports": 200_000_000,
                "filled_units": 1000,
                "filled_fraction": "1",
                "price_avg": "0.00005",
                "venue_fee_lamports": 2_000_000,
                "network_cost_lamports": 9_000,
                "cash_delta_lamports": -200_009_000,
            },
            DAY + "T10:00:00Z",
        )
        _append(
            store,
            "PositionOpened",
            {
                "source": "paper",
                "mint": MINT,
                "price_entry": "0.00005",
                "token_units": 1000,
                "cost_basis_lamports": 200_009_000,
                "opened_ts_utc": DAY + "T10:00:00Z",
            },
            DAY + "T10:00:00Z",
        )
        _append(
            store,
            "MarkToMarket",
            {
                "source": "paper",
                "ts_source": "curve",
                "cash_lamports": 799_991_000,
                "equity_lamports": 979_991_000,
                "unrealized_lamports": -20_009_000,
                "prices_json": json.dumps(
                    {MINT: {"mtm_lamports": 180_000_000, "spot": "0.00005", "source": "curve"}}
                ),
            },
            DAY + "T12:00:00Z",
        )
        if close:
            _append(
                store,
                "FillRecorded",
                {
                    "source": "paper",
                    "order_id": "o2",
                    "decision_id": "d2",
                    "side": "sell",
                    "mint": MINT,
                    "filled_lamports": 205_000_000,
                    "filled_units": 1000,
                    "filled_fraction": "1",
                    "price_avg": "0.00006",
                    "venue_fee_lamports": 2_000_000,
                    "network_cost_lamports": 9_000,
                    "cash_delta_lamports": 203_000_000,
                },
                DAY + "T15:00:00Z",
            )
            _append(
                store,
                "PositionClosed",
                {
                    "source": "paper",
                    "mint": MINT,
                    "price_exit": "0.00006",
                    "proceeds_lamports": 203_000_000,
                    "realized_pnl_lamports": 2_991_000,
                    "reason": "take_profit",
                    "pnl_pct": "0.0149",
                    "hold_seconds": 18_000,
                    "venue_tx_ref": "dry_run:x",
                },
                DAY + "T15:00:00Z",
            )
    finally:
        store.close()
    return ledger


def _logs(tmp: Path) -> tuple[SnapshotLog, OutcomeLog]:
    snaps, outs = SnapshotLog(tmp / "s.jsonl"), OutcomeLog(tmp / "o.jsonl")
    for i, (verdict, label) in enumerate(
        (("KILL", "RUG"), ("PASS", "GRADUATED"), ("PASS", "RUG"), ("PASS", None))
    ):
        s = Snapshot(
            taken_at=1000 + i,
            mint=f"m{i}",
            creator="c",
            curve="k",
            verdict=verdict,  # type: ignore[arg-type]
            trust_score=Decimal(70),
            codes=("PRIOR_DUMP",) if verdict == "KILL" else (),
            cluster_share=Decimal("0.05"),
            dev_acquired_units=1,
            dev_sold_units=0,
        )
        snaps.append(s)
        if label:
            outs.append(Outcome(s.mint, s.taken_at, label, 9999, Decimal(0)))  # type: ignore[arg-type]
    return snaps, outs


# # Model


def test_empty_desk_model(tmp_path: Path) -> None:
    model = build_dashboard_model(tmp_path / "missing.sqlite", generated_at="2026-11-30T00:00:00Z")
    assert model["desk"]["empty"] is True
    assert model["desk"]["equity"] == []
    assert model["rules"]["cases"] == 0


def test_desk_series_and_drawdown(tmp_path: Path) -> None:
    model = build_dashboard_model(_ledger(tmp_path, close=False), generated_at="x")
    desk = model["desk"]
    assert desk["empty"] is False
    assert [p["t"] for p in desk["equity"]] == [DAY + "T10:00:00Z", DAY + "T12:00:00Z"]
    assert desk["initial_sol"] == "1.000000000"
    assert desk["fills"] == 1 and desk["closed"] == 0 and desk["win_rate"] is None
    assert Decimal(desk["max_drawdown_pct"]) > 0
    assert all(Decimal(p["v"]) <= 0 for p in desk["drawdown"])


def test_closed_trades_and_win_rate(tmp_path: Path) -> None:
    desk = build_dashboard_model(_ledger(tmp_path, close=True), generated_at="x")["desk"]
    assert desk["closed"] == 1 and desk["win_rate"] == "1"
    (trade,) = desk["trades"]
    assert trade["mint"] == MINT and trade["reason"] == "take_profit"
    assert trade["pnl_sol"] == "0.002991000" and trade["pnl_pct"] == "1.50"


def test_rules_section_from_logs(tmp_path: Path) -> None:
    snaps, outs = _logs(tmp_path)
    rules = build_dashboard_model(
        tmp_path / "none.sqlite", snapshots=snaps, outcomes=outs, generated_at="x"
    )["rules"]
    assert rules["cases"] == 3 and rules["pending"] == 1
    assert rules["matrix"]["KILL"]["RUG"] == 1
    assert rules["rates"]["rug_catch_rate"] == "0.5"
    assert rules["per_code"][0]["code"] == "PRIOR_DUMP"
    assert len(rules["sweep"]) == 13


# # Render


def test_render_is_self_contained_and_escapes_data(tmp_path: Path) -> None:
    snaps, outs = _logs(tmp_path)
    model = build_dashboard_model(
        _ledger(tmp_path, close=True), snapshots=snaps, outcomes=outs, generated_at="x"
    )
    model["desk"]["trades"][0]["mint"] = "</script><img src=x onerror=alert(1)>"
    html = render_dashboard(model)
    assert html.startswith("<!DOCTYPE html>")
    assert not re.search(r"""(src|href)\s*=\s*["']?https?://""", html)
    assert "</script><img" not in html
    assert html.count("<details") >= 3
    assert "prefers-color-scheme: dark" in html
    payload = html.split('<script type="application/json" id="desk-data">')[1].split("</script>")[0]
    assert json.loads(payload)["rules"]["cases"] == 3


def test_render_empty_desk_explains_next_step(tmp_path: Path) -> None:
    html = render_dashboard(build_dashboard_model(tmp_path / "missing.sqlite", generated_at="x"))
    assert "pumpgrok run --mode paper" in html

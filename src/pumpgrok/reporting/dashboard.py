"""Desk dashboard: paper P/L from the ledger plus rug-rule efficacy, as one offline HTML page.

The ledger is read read-only (``read_snapshot``). Forensics efficacy joins decision-time
snapshots to later outcome labels, so it never scores a rule on hindsight.
"""

from __future__ import annotations

import json
from decimal import Decimal
from pathlib import Path
from typing import Any

from pumpgrok.ledger.reducer import initial_state, reduce
from pumpgrok.ledger.views import (
    equity_curve,
    profit_factor,
    unrealized_pnl_lamports,
    win_rate,
)
from pumpgrok.reporting.daily import read_snapshot
from pumpgrok.reporting.dashboard_page import PAGE
from pumpgrok.reporting.render import sol
from pumpgrok.tools.safety.forensics.analytics import (
    OutcomeLog,
    SnapshotLog,
    evaluate_rules,
    join_cases,
)

_MAX_TRADES = 50
_FAR = "9999-12-31T00:00:00Z"


def _s(v: Decimal | None) -> str | None:
    return None if v is None else str(v)


# # Desk


def _drawdown(points: list[tuple[str, int]], initial: int) -> list[dict[str, str]]:
    peak = initial
    out: list[dict[str, str]] = []
    for ts, eq in points:
        peak = max(peak, eq)
        dd = Decimal(eq) / Decimal(peak) - 1 if peak > 0 else Decimal(0)
        out.append({"t": ts, "v": str(dd.quantize(Decimal("0.000001")))})
    return out


def _trades(events: list[dict[str, Any]]) -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for ev in events:
        if ev["type"] != "PositionClosed":
            continue
        p = ev["payload"]
        pnl = int(p.get("realized_pnl_lamports", 0))
        basis = int(p.get("proceeds_lamports", 0)) - pnl
        rows.append(
            {
                "t": str(ev["ts_utc"]),
                "mint": str(p.get("mint", "")),
                "reason": str(p.get("reason", "")),
                "pnl_sol": sol(pnl),
                "pnl_pct": f"{Decimal(pnl) * 100 / Decimal(basis):.2f}" if basis else "n/a",
            }
        )
    return list(reversed(rows))[:_MAX_TRADES]


def _desk(ledger_path: Path) -> dict[str, Any]:
    snap = read_snapshot(ledger_path)
    events = snap.events
    initial = snap.initial_equity_lamports
    first_day = str(events[0]["ts_utc"])[:10] if events else "1970-01-01"
    genesis = initial_state(source="paper", initial_equity_lamports=initial, day_utc=first_day)
    curve = equity_curve(events, genesis, snap.deposits)
    state = genesis
    for ev in events:
        state = reduce(state, ev, snap.deposits)

    last = curve[-1][1] if curve else initial
    dd = _drawdown(curve, initial)
    max_dd = -min((Decimal(p["v"]) for p in dd), default=Decimal(0)) * 100
    realized = sum(
        int(e["payload"].get("realized_pnl_lamports", 0))
        for e in events
        if e["type"] == "PositionClosed"
    )
    wr = win_rate(events, since_ts="", until_ts=_FAR)
    return {
        "empty": not curve,
        "initial_sol": sol(initial),
        "equity_sol": sol(last),
        "change_pct": f"{Decimal(last - initial) * 100 / Decimal(initial):.2f}"
        if initial
        else "0.00",
        "realized_sol": sol(realized),
        "unrealized_sol": sol(unrealized_pnl_lamports(state)),
        "fills": sum(1 for e in events if e["type"] == "FillRecorded"),
        "closed": sum(1 for e in events if e["type"] == "PositionClosed"),
        "win_rate": _s(wr),
        "profit_factor": profit_factor(events, since_ts="", until_ts=_FAR),
        "max_drawdown_pct": f"{max_dd:.2f}",
        "equity": [{"t": ts, "v": sol(eq)} for ts, eq in curve],
        "drawdown": dd,
        "trades": _trades(events),
    }


# # Rules


def _rules(snapshots: SnapshotLog | None, outcomes: OutcomeLog | None) -> dict[str, Any]:
    snaps = snapshots.read() if snapshots else []
    outs = outcomes.read() if outcomes else []
    cases = join_cases(snaps, outs)
    eff = evaluate_rules(cases)
    ranked = sorted(eff.per_code.items(), key=lambda kv: (-kv[1]["fires"], kv[0]))
    per_code = [{"code": code, **counts} for code, counts in ranked]
    return {
        "cases": eff.cases,
        "pending": len(snaps) - len(cases),
        "matrix": eff.matrix,
        "rates": {
            "rug_catch_rate": _s(eff.rug_catch_rate),
            "false_kill_rate": _s(eff.false_kill_rate),
            "pass_rug_rate": _s(eff.pass_rug_rate),
        },
        "per_code": per_code,
        "sweep": [
            {
                "pass_score": str(r.pass_score),
                "passed": r.passed,
                "rugs_passed": r.rugs_passed,
                "graduated_passed": r.graduated_passed,
                "died_passed": r.died_passed,
            }
            for r in eff.sweep
        ],
    }


def build_dashboard_model(
    ledger_path: Path,
    *,
    snapshots: SnapshotLog | None = None,
    outcomes: OutcomeLog | None = None,
    generated_at: str,
    pass_score: Decimal = Decimal(60),
) -> dict[str, Any]:
    return {
        "generated_at": generated_at,
        "pass_score": str(pass_score),
        "desk": _desk(ledger_path),
        "rules": _rules(snapshots, outcomes),
    }


# # Render


def render_dashboard(model: dict[str, Any]) -> str:
    """One self-contained page. Data rides as JSON with every ``<`` escaped."""
    payload = json.dumps(model, sort_keys=True).replace("<", "\\u003c").replace(">", "\\u003e")
    return PAGE.replace("__DESK_DATA__", payload)

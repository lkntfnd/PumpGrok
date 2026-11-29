"""Operator jobs: dashboard write is read-only on the ledger; empty logs label nothing."""

from __future__ import annotations

from pathlib import Path

from pumpgrok.reporting.forensics_ops import label_outcomes, write_dashboard
from pumpgrok.tools.safety.forensics.options import ForensicsConfig


def _opts(tmp: Path) -> ForensicsConfig:
    return ForensicsConfig(snapshot_path=str(tmp / "s.jsonl"), outcome_path=str(tmp / "o.jsonl"))


def test_write_dashboard_is_atomic_and_never_creates_a_ledger(tmp_path: Path) -> None:
    out = write_dashboard(_opts(tmp_path), tmp_path / "out" / "d.html", root=tmp_path)
    assert out.read_text(encoding="utf-8").startswith("<!DOCTYPE html>")
    assert not (tmp_path / "var" / "ledger.sqlite").exists()
    assert not list((tmp_path / "out").glob("*.tmp"))


async def test_label_outcomes_with_no_snapshots_reads_nothing(tmp_path: Path) -> None:
    wrote = await label_outcomes(
        _opts(tmp_path), rpc_endpoints=["https://rpc.example.invalid"], rpc_api_key=None, seed=1
    )
    assert wrote == 0

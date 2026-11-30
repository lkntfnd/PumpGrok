"""Operator jobs: dashboard write is read-only on the ledger; empty logs label nothing."""

from __future__ import annotations

from pathlib import Path

from pydantic import SecretStr

from pumpgrok.reporting.forensics_ops import (
    flag_address,
    forensics_status,
    label_outcomes,
    write_dashboard,
)
from pumpgrok.tools.safety.forensics.book import FlaggedBook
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


# # Flag and status


def test_flag_address_adds_a_manual_entry(tmp_path: Path) -> None:
    opts = ForensicsConfig(flagged_path=str(tmp_path / "f.json"))
    addr = "So11111111111111111111111111111111111111112"
    assert flag_address(opts, addr, at=1_780_000_000) is True
    assert flag_address(opts, addr, at=1_780_000_001) is False  # already flagged
    assert FlaggedBook(tmp_path / "f.json").addresses() == frozenset({addr})


def test_status_reports_counts_and_never_the_key(tmp_path: Path) -> None:
    opts = ForensicsConfig(
        enabled=True,
        helius_api_key=SecretStr("hk-SECRET-123"),
        flagged_path=str(tmp_path / "f.json"),
        snapshot_path=str(tmp_path / "s.jsonl"),
        outcome_path=str(tmp_path / "o.jsonl"),
    )
    flag_address(opts, "So11111111111111111111111111111111111111112", at=1)
    lines = forensics_status(opts)
    text = "\n".join(lines)
    assert "hk-SECRET-123" not in text
    assert "enabled: yes" in text and "helius key: set" in text and "plan: free" in text
    assert "flagged addresses: 1" in text and "snapshots: 0" in text and "labelled: 0" in text


def test_status_without_key_says_desk_rpc(tmp_path: Path) -> None:
    text = "\n".join(forensics_status(ForensicsConfig(flagged_path=str(tmp_path / "f.json"))))
    assert (
        "helius key: not set" in text
        and "reads via: desk RPC list" in text
        and "enabled: no" in text
    )

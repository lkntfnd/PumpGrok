"""ForensicsRunner + FlaggedBook: timeouts degrade to None, dumpers get remembered."""

from __future__ import annotations

import asyncio
import json
from dataclasses import replace
from pathlib import Path

import pytest

from pumpgrok.core.errors import DataStale
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.safety.forensics.analytics import SnapshotLog
from pumpgrok.tools.safety.forensics.book import FlaggedBook
from pumpgrok.tools.safety.forensics.model import (
    PUMP_SUPPLY_UNITS,
    DevEvidence,
    FundingHop,
    LaunchRecord,
)
from pumpgrok.tools.safety.forensics.runner import ForensicsRunner

T0 = 1_780_000_000
DEV, FUNDER, MINT = "D" * 44, "F" * 44, "M" * 44
PCT = PUMP_SUPPLY_UNITS // 100


def _evidence(*, dumped: bool) -> DevEvidence:
    prior = LaunchRecord(
        "P" * 44, T0 - 86_400, PUMP_SUPPLY_UNITS, 10 * PCT, 9 * PCT if dumped else 0, 9 * PCT, True
    )
    return DevEvidence(
        mint=MINT,
        creator=DEV,
        now=T0,
        current=None,
        prior_launches=(prior,),
        history_complete=True,
        funding_chain=(FundingHop(DEV, FUNDER, T0 - 90 * 86_400, True),),
        early_buyers=(),
        dev_held_units=0,
    )


class _Gather:
    def __init__(self, ev: DevEvidence | Exception) -> None:
        self.ev = ev

    async def __call__(self, *_a: object, **_k: object) -> DevEvidence:
        if isinstance(self.ev, Exception):
            raise self.ev
        return self.ev


def _runner(tmp_path: Path, gather: object, *, timeout_s: float = 5.0) -> ForensicsRunner:
    return ForensicsRunner(
        source=object(),  # type: ignore[arg-type]
        clock=FixtureClock(start=T0),
        book=FlaggedBook(tmp_path / "flagged.json"),
        timeout_s=timeout_s,
        gather=gather,  # type: ignore[arg-type]
    )


# # Book


def test_book_round_trips_and_is_case_exact(tmp_path: Path) -> None:
    book = FlaggedBook(tmp_path / "f.json")
    assert book.addresses() == frozenset()
    book.flag(DEV, code="PRIOR_DUMP", mint=MINT, at=T0)
    book.flag(DEV, code="PRIOR_DUMP", mint="Q" * 44, at=T0 + 1)
    again = FlaggedBook(tmp_path / "f.json")
    assert again.addresses() == frozenset({DEV})
    entry = json.loads((tmp_path / "f.json").read_text())["flagged"][DEV]
    assert entry["first_flagged_at"] == T0 and entry["mints"] == [MINT, "Q" * 44]


def test_book_seed_file_supports_manual_entries(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_text(
        json.dumps({"version": 1, "flagged": {FUNDER: {"codes": ["MANUAL"], "mints": []}}})
    )
    assert FlaggedBook(path).addresses() == frozenset({FUNDER})


def test_corrupt_book_fails_loud(tmp_path: Path) -> None:
    path = tmp_path / "f.json"
    path.write_text("{not json")
    with pytest.raises(ValueError, match="flagged book"):
        FlaggedBook(path).addresses()


# # Runner


async def test_runner_flags_dumping_creator(tmp_path: Path) -> None:
    runner = _runner(tmp_path, _Gather(_evidence(dumped=True)))
    report = await runner.run(MINT, DEV)
    assert report is not None and report.verdict == "KILL"
    assert DEV in FlaggedBook(tmp_path / "flagged.json").addresses()
    # The funder may be an exchange: never auto-flagged
    assert FUNDER not in FlaggedBook(tmp_path / "flagged.json").addresses()


async def test_flagged_funder_kills_next_dev(tmp_path: Path) -> None:
    FlaggedBook(tmp_path / "flagged.json").flag(FUNDER, code="MANUAL", mint=None, at=T0)
    runner = _runner(tmp_path, _Gather(_evidence(dumped=False)))
    report = await runner.run(MINT, DEV)
    assert report is not None and "RUGGER_LINK" in {f.code for f in report.findings}


async def test_clean_creator_is_not_flagged(tmp_path: Path) -> None:
    runner = _runner(tmp_path, _Gather(_evidence(dumped=False)))
    report = await runner.run(MINT, DEV)
    assert report is not None and report.verdict == "PASS"
    assert FlaggedBook(tmp_path / "flagged.json").addresses() == frozenset()


async def test_runner_timeout_returns_none(tmp_path: Path) -> None:
    clock = FixtureClock(start=T0)

    async def slow(*_a: object, **_k: object) -> DevEvidence:
        await clock.sleep(100)
        return _evidence(dumped=False)

    runner = ForensicsRunner(
        source=object(),  # type: ignore[arg-type]
        clock=clock,
        book=FlaggedBook(tmp_path / "flagged.json"),
        timeout_s=30,
        gather=slow,
    )
    task = asyncio.create_task(runner.run(MINT, DEV))
    await asyncio.sleep(0)
    clock.advance_to(T0 + 31)
    assert await task is None


async def test_runner_read_errors_return_none(tmp_path: Path) -> None:
    assert await _runner(tmp_path, _Gather(DataStale("x"))).run(MINT, DEV) is None


async def test_runner_corrupt_book_returns_none(tmp_path: Path) -> None:
    (tmp_path / "flagged.json").write_text("{bad")
    assert await _runner(tmp_path, _Gather(_evidence(dumped=False))).run(MINT, DEV) is None


async def test_runner_uses_clock_for_now(tmp_path: Path) -> None:
    seen: dict[str, object] = {}

    async def spy(
        mint: str, creator: str, source: object, *, now: int, limits: object
    ) -> DevEvidence:
        seen["now"] = now
        return replace(_evidence(dumped=False), now=now)

    await _runner(tmp_path, spy).run(MINT, DEV)
    assert seen["now"] == T0


# # Snapshots


async def test_runner_records_decision_snapshot(tmp_path: Path) -> None:
    log = SnapshotLog(tmp_path / "snaps.jsonl")
    runner = ForensicsRunner(
        source=object(),  # type: ignore[arg-type]
        clock=FixtureClock(start=T0),
        book=FlaggedBook(tmp_path / "flagged.json"),
        snapshots=log,
        gather=_Gather(_evidence(dumped=True)),
    )
    await runner.run(MINT, DEV)
    (snap,) = log.read()
    assert (snap.mint, snap.creator, snap.verdict, snap.codes) == (
        MINT,
        DEV,
        "KILL",
        ("PRIOR_DUMP",),
    )


async def test_snapshot_write_failure_never_breaks_the_verdict(tmp_path: Path) -> None:
    blocker = tmp_path / "not-a-dir"
    blocker.write_text("x")
    runner = ForensicsRunner(
        source=object(),  # type: ignore[arg-type]
        clock=FixtureClock(start=T0),
        snapshots=SnapshotLog(blocker / "snaps.jsonl"),
        gather=_Gather(_evidence(dumped=True)),
    )
    report = await runner.run(MINT, DEV)
    assert report is not None and report.verdict == "KILL"


# # Upgrades: short report cache


async def test_runner_reuses_a_fresh_report_for_the_same_pair(tmp_path: Path) -> None:
    clock = FixtureClock(start=T0)
    calls = {"n": 0}

    async def counting(*_a: object, **_k: object) -> DevEvidence:
        calls["n"] += 1
        return _evidence(dumped=False)

    log = SnapshotLog(tmp_path / "s.jsonl")
    runner = ForensicsRunner(
        source=object(), clock=clock, snapshots=log, gather=counting, cache_ttl_s=120
    )  # type: ignore[arg-type]
    a = await runner.run(MINT, DEV)
    b = await runner.run(MINT, DEV)
    assert a == b and calls["n"] == 1
    assert len(log.read()) == 1  # one decision, one snapshot
    clock.advance_to(T0 + 121)
    await runner.run(MINT, DEV)
    assert calls["n"] == 2


async def test_runner_never_caches_unavailable(tmp_path: Path) -> None:
    calls = {"n": 0}

    async def failing(*_a: object, **_k: object) -> DevEvidence:
        calls["n"] += 1
        raise DataStale("x")

    runner = ForensicsRunner(
        source=object(), clock=FixtureClock(start=T0), gather=failing, cache_ttl_s=120
    )  # type: ignore[arg-type]
    assert await runner.run(MINT, DEV) is None
    assert await runner.run(MINT, DEV) is None
    assert calls["n"] == 2

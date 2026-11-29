"""Rule analytics: decision-time snapshots, later outcome labels, rule efficacy.

Scanning a dev after the fact leaks the answer (a finished rug always shows the dev
selling), so evaluation only uses what the desk saw when it scored the token. Only
trades after the snapshot decide the label.
"""

from __future__ import annotations

import json
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, Literal, Protocol, get_args

from pumpgrok.tools.onchain.pump_events import TradeEvent
from pumpgrok.tools.safety.forensics.extract import TxView
from pumpgrok.tools.safety.forensics.model import DevEvidence, DevForensicsReport, Verdict

Label = Literal["RUG", "GRADUATED", "DIED"]
LABELS: tuple[str, ...] = get_args(Label)
VERDICTS: tuple[str, ...] = get_args(Verdict)
SWEEP_SCORES = tuple(Decimal(s) for s in range(30, 95, 5))


# # Records


@dataclass(frozen=True, slots=True)
class Snapshot:
    taken_at: int
    mint: str
    creator: str
    curve: str | None
    verdict: Verdict
    trust_score: Decimal | None
    codes: tuple[str, ...]
    cluster_share: Decimal
    dev_acquired_units: int
    dev_sold_units: int

    @classmethod
    def of(cls, ev: DevEvidence, report: DevForensicsReport) -> Snapshot:
        cur = ev.current
        return cls(
            taken_at=ev.now,
            mint=ev.mint,
            creator=ev.creator,
            curve=ev.current_curve,
            verdict=report.verdict,
            trust_score=report.trust_score,
            codes=tuple(f.code for f in report.findings if f.severity == "kill"),
            cluster_share=report.cluster_share,
            dev_acquired_units=cur.dev_acquired_units if cur else 0,
            dev_sold_units=cur.dev_sold_total_units if cur else 0,
        )

    @property
    def key(self) -> tuple[str, int]:
        return (self.mint, self.taken_at)


@dataclass(frozen=True, slots=True)
class Outcome:
    mint: str
    taken_at: int
    label: Label
    labeled_at: int
    dev_sold_fraction: Decimal

    @property
    def key(self) -> tuple[str, int]:
        return (self.mint, self.taken_at)


def _encode(row: object) -> str:
    def conv(v: object) -> object:
        if isinstance(v, Decimal):
            return str(v)
        if isinstance(v, tuple):
            return list(v)
        return v

    return json.dumps({k: conv(v) for k, v in asdict(row).items()}, sort_keys=True)  # type: ignore[call-overload]


def _dec(v: object) -> Decimal | None:
    return None if v is None else Decimal(str(v))


class _JsonlLog:
    def __init__(self, path: Path) -> None:
        self.path = path

    def _append(self, row: object) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(_encode(row) + "\n")

    def _rows(self) -> Iterable[dict[str, Any]]:
        if not self.path.exists():
            return
        for line in self.path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if isinstance(row, dict):
                yield row


class SnapshotLog(_JsonlLog):
    def append(self, snap: Snapshot) -> None:
        self._append(snap)

    def read(self) -> list[Snapshot]:
        out: list[Snapshot] = []
        for r in self._rows():
            try:
                out.append(
                    Snapshot(
                        taken_at=int(r["taken_at"]),
                        mint=str(r["mint"]),
                        creator=str(r["creator"]),
                        curve=r.get("curve"),
                        verdict=r["verdict"],
                        trust_score=_dec(r.get("trust_score")),
                        codes=tuple(r.get("codes") or ()),
                        cluster_share=Decimal(str(r["cluster_share"])),
                        dev_acquired_units=int(r["dev_acquired_units"]),
                        dev_sold_units=int(r["dev_sold_units"]),
                    )
                )
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
        return out


class OutcomeLog(_JsonlLog):
    def append(self, outcome: Outcome) -> None:
        self._append(outcome)

    def read(self) -> list[Outcome]:
        out: list[Outcome] = []
        for r in self._rows():
            try:
                out.append(
                    Outcome(
                        mint=str(r["mint"]),
                        taken_at=int(r["taken_at"]),
                        label=r["label"],
                        labeled_at=int(r["labeled_at"]),
                        dev_sold_fraction=Decimal(str(r["dev_sold_fraction"])),
                    )
                )
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
        return out


# # Labelling


def _dev_trades_after(snap: Snapshot, views: Sequence[TxView]) -> tuple[int, int]:
    """(bought, sold) by the creator on the mint strictly after the snapshot."""
    bought = sold = 0
    for view in views:
        if view.failed:
            continue
        for ev in view.events:
            if not isinstance(ev, TradeEvent) or ev.user != snap.creator or ev.mint != snap.mint:
                continue
            if ev.timestamp > snap.taken_at:
                bought += ev.token_amount if ev.is_buy else 0
                sold += 0 if ev.is_buy else ev.token_amount
    return bought, sold


def label_outcome(
    snap: Snapshot,
    creator_views: Sequence[TxView],
    *,
    curve_complete: bool | None,
    now: int,
    horizon_s: int,
    rug_sell_fraction: Decimal = Decimal("0.5"),
) -> Outcome | None:
    """RUG beats GRADUATED beats DIED; ``None`` while immature or unreadable."""
    bought, sold = _dev_trades_after(snap, creator_views)
    stake = snap.dev_acquired_units - snap.dev_sold_units + bought
    fraction = min(Decimal(1), Decimal(sold) / Decimal(stake)) if stake > 0 else Decimal(0)

    label: Label | None
    if fraction >= rug_sell_fraction:
        label = "RUG"
    elif curve_complete is True:
        label = "GRADUATED"
    elif now - snap.taken_at < horizon_s or curve_complete is None:
        label = None
    else:
        label = "DIED"
    if label is None:
        return None
    return Outcome(snap.mint, snap.taken_at, label, now, fraction)


class LabelSource(Protocol):
    async def signatures(self, address: str, *, max_items: int) -> tuple[list[str], bool]: ...
    async def views(self, signatures: Sequence[str]) -> list[TxView]: ...
    async def curve_complete(self, curve: str) -> bool | None: ...


async def label_pending(
    snapshots: SnapshotLog,
    outcomes: OutcomeLog,
    source: LabelSource,
    *,
    now: int,
    horizon_s: int = 86_400,
    creator_scan: int = 300,
) -> int:
    """Label every snapshot that has no outcome yet; returns how many were written."""
    done = {o.key for o in outcomes.read()}
    history: dict[str, list[TxView]] = {}
    wrote = 0
    for snap in snapshots.read():
        if snap.key in done:
            continue
        if snap.creator not in history:
            sigs, _ = await source.signatures(snap.creator, max_items=creator_scan)
            history[snap.creator] = await source.views(sigs)
        complete = await source.curve_complete(snap.curve) if snap.curve else None
        outcome = label_outcome(
            snap, history[snap.creator], curve_complete=complete, now=now, horizon_s=horizon_s
        )
        if outcome is not None:
            outcomes.append(outcome)
            done.add(snap.key)
            wrote += 1
    return wrote


# # Efficacy


@dataclass(frozen=True, slots=True)
class SweepRow:
    pass_score: Decimal
    passed: int
    rugs_passed: int
    graduated_passed: int
    died_passed: int


@dataclass(frozen=True, slots=True)
class RuleEfficacy:
    cases: int
    matrix: dict[str, dict[str, int]]
    rug_catch_rate: Decimal | None
    false_kill_rate: Decimal | None
    pass_rug_rate: Decimal | None
    per_code: dict[str, dict[str, int]]
    sweep: tuple[SweepRow, ...]


def _rate(num: int, den: int) -> Decimal | None:
    return Decimal(num) / Decimal(den) if den else None


def join_cases(
    snapshots: Sequence[Snapshot], outcomes: Sequence[Outcome]
) -> list[tuple[Snapshot, Outcome]]:
    by_key = {o.key: o for o in outcomes}
    return [(s, by_key[s.key]) for s in snapshots if s.key in by_key]


def evaluate_rules(cases: Sequence[tuple[Snapshot, Outcome]]) -> RuleEfficacy:
    matrix = {v: dict.fromkeys(LABELS, 0) for v in VERDICTS}
    per_code: dict[str, dict[str, int]] = {}
    for snap, out in cases:
        matrix[snap.verdict][out.label] += 1
        for code in snap.codes:
            row = per_code.setdefault(code, {"fires": 0, **dict.fromkeys(LABELS, 0)})
            row["fires"] += 1
            row[out.label] += 1

    totals = {lab: sum(matrix[v][lab] for v in VERDICTS) for lab in LABELS}
    passes = sum(matrix["PASS"].values())
    scored = [
        (s.trust_score, o.label)
        for s, o in cases
        if s.verdict in ("PASS", "LOW_TRUST") and s.trust_score is not None
    ]
    sweep = tuple(
        SweepRow(
            pass_score=line,
            passed=sum(1 for sc, _ in scored if sc >= line),
            rugs_passed=sum(1 for sc, lab in scored if sc >= line and lab == "RUG"),
            graduated_passed=sum(1 for sc, lab in scored if sc >= line and lab == "GRADUATED"),
            died_passed=sum(1 for sc, lab in scored if sc >= line and lab == "DIED"),
        )
        for line in SWEEP_SCORES
    )
    return RuleEfficacy(
        cases=len(cases),
        matrix=matrix,
        rug_catch_rate=_rate(matrix["KILL"]["RUG"], totals["RUG"]),
        false_kill_rate=_rate(matrix["KILL"]["GRADUATED"], totals["GRADUATED"]),
        pass_rug_rate=_rate(matrix["PASS"]["RUG"], passes),
        per_code=dict(sorted(per_code.items())),
        sweep=sweep,
    )

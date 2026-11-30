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
from pumpgrok.tools.safety.forensics.model import (
    PUMP_SUPPLY_UNITS,
    DevEvidence,
    DevForensicsReport,
    Verdict,
)

Label = Literal["RUG", "GRADUATED", "DIED"]
RugBy = Literal["dev", "cluster"]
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
    # Linked early buyers and what they held at decision time (rows before v2 read empty)
    cluster_wallets: tuple[str, ...] = ()
    cluster_units: int = 0
    supply_units: int = PUMP_SUPPLY_UNITS

    @classmethod
    def of(cls, ev: DevEvidence, report: DevForensicsReport) -> Snapshot:
        cur = ev.current
        linked = set(report.linked_wallets)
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
            cluster_wallets=report.linked_wallets,
            cluster_units=sum(b.held_units for b in ev.early_buyers if b.wallet in linked),
            supply_units=ev.supply_units,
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
    # Who dumped: the creator wallet or its linked cluster (rows before v2 read None)
    rug_by: RugBy | None = None
    cluster_sold_fraction: Decimal = Decimal(0)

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
                        cluster_wallets=tuple(r.get("cluster_wallets") or ()),
                        cluster_units=int(r.get("cluster_units", 0)),
                        supply_units=int(r.get("supply_units", PUMP_SUPPLY_UNITS)),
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
                        rug_by=r.get("rug_by"),
                        cluster_sold_fraction=Decimal(str(r.get("cluster_sold_fraction", 0))),
                    )
                )
            except (KeyError, TypeError, ValueError, ArithmeticError):
                continue
        return out


# # Labelling


def _trades_after(
    users: frozenset[str], mint: str, after: int, views: Sequence[TxView]
) -> tuple[int, int]:
    """(bought, sold) by ``users`` on ``mint`` strictly after ``after``; each tx counted once."""
    bought = sold = 0
    seen: set[str] = set()
    for view in views:
        if view.failed or view.signature in seen:
            continue
        seen.add(view.signature)
        for ev in view.events:
            if not isinstance(ev, TradeEvent) or ev.user not in users or ev.mint != mint:
                continue
            if ev.timestamp > after:
                bought += ev.token_amount if ev.is_buy else 0
                sold += 0 if ev.is_buy else ev.token_amount
    return bought, sold


def _fraction(sold: int, stake: int) -> Decimal:
    return min(Decimal(1), Decimal(sold) / Decimal(stake)) if stake > 0 else Decimal(0)


def label_outcome(
    snap: Snapshot,
    creator_views: Sequence[TxView],
    *,
    cluster_views: Sequence[TxView] = (),
    curve_complete: bool | None,
    now: int,
    horizon_s: int,
    rug_sell_fraction: Decimal = Decimal("0.5"),
    min_cluster_share: Decimal = Decimal("0.02"),
) -> Outcome | None:
    """RUG beats GRADUATED beats DIED; ``None`` while immature or unreadable.

    A rug is the creator, or a linked cluster holding at least ``min_cluster_share`` of
    supply at decision time, selling ``rug_sell_fraction`` or more after the snapshot.
    """
    bought, sold = _trades_after(frozenset({snap.creator}), snap.mint, snap.taken_at, creator_views)
    dev_fraction = _fraction(sold, snap.dev_acquired_units - snap.dev_sold_units + bought)
    c_bought, c_sold = _trades_after(
        frozenset(snap.cluster_wallets), snap.mint, snap.taken_at, cluster_views
    )
    cluster_fraction = _fraction(c_sold, snap.cluster_units + c_bought)
    cluster_counts = Decimal(snap.cluster_units) >= min_cluster_share * Decimal(snap.supply_units)

    rug_by: RugBy | None = None
    if dev_fraction >= rug_sell_fraction:
        rug_by = "dev"
    elif cluster_counts and cluster_fraction >= rug_sell_fraction:
        rug_by = "cluster"

    label: Label | None
    if rug_by is not None:
        label = "RUG"
    elif curve_complete is True:
        label = "GRADUATED"
    elif now - snap.taken_at < horizon_s or curve_complete is None:
        label = None
    else:
        label = "DIED"
    if label is None:
        return None
    return Outcome(snap.mint, snap.taken_at, label, now, dev_fraction, rug_by, cluster_fraction)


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
    wallet_scan: int = 50,
) -> int:
    """Label every snapshot that has no outcome yet; returns how many were written.

    Reads the creator's history and each linked cluster wallet's own short history
    (bundle wallets trade a handful of times), each address once per pass.
    """
    done = {o.key for o in outcomes.read()}
    history: dict[str, list[TxView]] = {}
    wrote = 0
    for snap in snapshots.read():
        if snap.key in done:
            continue
        for address, cap in (
            (snap.creator, creator_scan),
            *((w, wallet_scan) for w in snap.cluster_wallets),
        ):
            if address not in history:
                sigs, _ = await source.signatures(address, max_items=cap)
                history[address] = await source.views(sigs)
        cluster_views = [v for w in snap.cluster_wallets for v in history[w]]
        complete = await source.curve_complete(snap.curve) if snap.curve else None
        outcome = label_outcome(
            snap,
            history[snap.creator],
            cluster_views=cluster_views,
            curve_complete=complete,
            now=now,
            horizon_s=horizon_s,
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

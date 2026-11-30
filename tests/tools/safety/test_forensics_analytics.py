"""Forensics analytics: decision-time snapshots, outcome labels, rule efficacy."""

from __future__ import annotations

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path

from _forensics_fixtures import key, trade_event, tx

from pumpgrok.tools.safety.forensics.analytics import (
    Outcome,
    OutcomeLog,
    Snapshot,
    SnapshotLog,
    evaluate_rules,
    label_outcome,
    label_pending,
)
from pumpgrok.tools.safety.forensics.extract import view_transaction
from pumpgrok.tools.safety.forensics.model import (
    PUMP_SUPPLY_UNITS,
    DevEvidence,
    DevForensicsReport,
    EarlyBuyer,
    Finding,
    LaunchRecord,
)

T0 = 1_780_000_000
H = 86_400
PCT = PUMP_SUPPLY_UNITS // 100
DEV, MINT, CURVE = key(1), key(10), key(11)


def snap(
    mint: str = MINT,
    *,
    verdict: str = "PASS",
    score: str | None = "70",
    codes: tuple[str, ...] = (),
    taken_at: int = T0,
    acquired: int = 5 * PCT,
    sold: int = 0,
) -> Snapshot:
    return Snapshot(
        taken_at=taken_at,
        mint=mint,
        creator=DEV,
        curve=CURVE,
        verdict=verdict,  # type: ignore[arg-type]
        trust_score=Decimal(score) if score else None,
        codes=codes,
        cluster_share=Decimal("0.05"),
        dev_acquired_units=acquired,
        dev_sold_units=sold,
    )


# # Snapshot log


def test_snapshot_from_report_and_round_trip(tmp_path: Path) -> None:
    current = LaunchRecord(MINT, T0, PUMP_SUPPLY_UNITS, 5 * PCT, PCT, PCT, None)
    ev = DevEvidence(
        mint=MINT,
        creator=DEV,
        now=T0 + 5,
        current=current,
        prior_launches=(),
        history_complete=True,
        funding_chain=(),
        early_buyers=(),
        dev_held_units=4 * PCT,
        current_curve=CURVE,
    )
    report = DevForensicsReport(
        verdict="KILL",
        trust_score=Decimal("41.5"),
        findings=(Finding("PRIOR_DUMP", "kill", "x"),),
        components={},
        linked_wallets=(),
        cluster_share=Decimal("0.04"),
        blind_reasons=(),
    )
    log = SnapshotLog(tmp_path / "s.jsonl")
    log.append(Snapshot.of(ev, report))
    (got,) = log.read()
    assert got.taken_at == T0 + 5 and got.curve == CURVE and got.codes == ("PRIOR_DUMP",)
    assert got.trust_score == Decimal("41.5") and got.dev_sold_units == PCT


def test_snapshot_log_skips_garbage_lines(tmp_path: Path) -> None:
    path = tmp_path / "s.jsonl"
    log = SnapshotLog(path)
    log.append(snap())
    with path.open("a") as fh:
        fh.write("{broken\n")
    log.append(snap(key(12)))
    assert [s.mint for s in log.read()] == [MINT, key(12)]


# # Labelling


def _views(*raws: dict[str, object]) -> list[object]:
    return [v for i, r in enumerate(raws) if (v := view_transaction(f"s{i}", r))]


def test_dev_dump_after_snapshot_labels_rug_even_before_horizon() -> None:
    views = _views(
        tx(
            slot=9,
            ts=T0 + 600,
            events=[
                trade_event(mint=MINT, user=DEV, ts=T0 + 600, tokens=4 * PCT, sol=1, buy=False),
            ],
        )
    )
    out = label_outcome(snap(), views, curve_complete=False, now=T0 + 900, horizon_s=H)  # type: ignore[arg-type]
    assert out is not None and out.label == "RUG" and out.dev_sold_fraction == Decimal("0.8")


def test_sells_before_the_snapshot_do_not_leak_into_the_label() -> None:
    # Snapshot already saw the dev sell 3%; only later sells decide the label
    views = _views(
        tx(
            slot=9,
            ts=T0 - 60,
            events=[
                trade_event(mint=MINT, user=DEV, ts=T0 - 60, tokens=3 * PCT, sol=1, buy=False),
            ],
        )
    )
    out = label_outcome(
        snap(sold=3 * PCT), views, curve_complete=False, now=T0 + 2 * H, horizon_s=H
    )  # type: ignore[arg-type]
    assert out is not None and out.label == "DIED" and out.dev_sold_fraction == Decimal(0)


def test_graduated_curve_labels_graduated() -> None:
    out = label_outcome(snap(), [], curve_complete=True, now=T0 + 60, horizon_s=H)
    assert out is not None and out.label == "GRADUATED"


def test_immature_or_unreadable_stays_unlabelled() -> None:
    assert label_outcome(snap(), [], curve_complete=False, now=T0 + 60, horizon_s=H) is None
    assert label_outcome(snap(), [], curve_complete=None, now=T0 + 2 * H, horizon_s=H) is None


def test_other_users_and_other_mints_are_ignored() -> None:
    views = _views(
        tx(
            slot=9,
            ts=T0 + 10,
            events=[
                trade_event(mint=MINT, user=key(5), ts=T0 + 10, tokens=5 * PCT, sol=1, buy=False),
                trade_event(mint=key(12), user=DEV, ts=T0 + 10, tokens=5 * PCT, sol=1, buy=False),
            ],
        )
    )
    out = label_outcome(snap(), views, curve_complete=False, now=T0 + 2 * H, horizon_s=H)  # type: ignore[arg-type]
    assert out is not None and out.label == "DIED"


class _Source:
    def __init__(self) -> None:
        raw = tx(
            slot=9,
            ts=T0 + 30,
            events=[
                trade_event(mint=MINT, user=DEV, ts=T0 + 30, tokens=5 * PCT, sol=1, buy=False),
            ],
        )
        self.view = view_transaction("s", raw)

    async def signatures(self, _a: str, *, max_items: int) -> tuple[list[str], bool]:
        return ["s"], True

    async def views(self, _s: object) -> list[object]:
        return [self.view]

    async def curve_complete(self, _c: str) -> bool | None:
        return False


async def test_label_pending_writes_once(tmp_path: Path) -> None:
    snaps = SnapshotLog(tmp_path / "s.jsonl")
    snaps.append(snap())
    snaps.append(snap(key(12), taken_at=T0 + 10))  # no dev trade, immature -> pending
    outcomes = OutcomeLog(tmp_path / "o.jsonl")
    wrote = await label_pending(snaps, outcomes, _Source(), now=T0 + 3600, horizon_s=H)  # type: ignore[arg-type]
    assert wrote == 1
    assert await label_pending(snaps, outcomes, _Source(), now=T0 + 3600, horizon_s=H) == 0  # type: ignore[arg-type]
    (row,) = outcomes.read()
    assert row.mint == MINT and row.label == "RUG"
    assert json.loads((tmp_path / "o.jsonl").read_text().splitlines()[0])["label"] == "RUG"


# # Efficacy


def _cases() -> list[tuple[Snapshot, Outcome]]:
    def o(s: Snapshot, label: str) -> tuple[Snapshot, Outcome]:
        return s, Outcome(s.mint, s.taken_at, label, s.taken_at + H, Decimal(0))  # type: ignore[arg-type]

    return [
        o(snap(key(20), verdict="KILL", codes=("PRIOR_DUMP",)), "RUG"),
        o(snap(key(21), verdict="KILL", codes=("BUNDLED_LAUNCH",)), "RUG"),
        o(snap(key(22), verdict="KILL", codes=("BUNDLED_LAUNCH",)), "GRADUATED"),
        o(snap(key(23), verdict="PASS", score="80"), "GRADUATED"),
        o(snap(key(24), verdict="PASS", score="65"), "RUG"),
        o(snap(key(25), verdict="LOW_TRUST", score="40"), "DIED"),
        o(snap(key(26), verdict="BLIND", score=None), "RUG"),
    ]


def test_efficacy_matrix_and_rates() -> None:
    eff = evaluate_rules(_cases())
    assert eff.cases == 7
    assert eff.matrix["KILL"] == {"RUG": 2, "GRADUATED": 1, "DIED": 0}
    assert eff.rug_catch_rate == Decimal(2) / Decimal(4)
    assert eff.false_kill_rate == Decimal(1) / Decimal(2)
    assert eff.pass_rug_rate == Decimal(1) / Decimal(2)


def test_per_rule_hits() -> None:
    eff = evaluate_rules(_cases())
    assert eff.per_code["BUNDLED_LAUNCH"] == {"fires": 2, "RUG": 1, "GRADUATED": 1, "DIED": 0}
    assert eff.per_code["PRIOR_DUMP"]["fires"] == 1


def test_score_sweep_counts_only_scored_non_kill_cases() -> None:
    sweep = {row.pass_score: row for row in evaluate_rules(_cases()).sweep}
    assert (sweep[Decimal(60)].passed, sweep[Decimal(60)].rugs_passed) == (2, 1)
    assert (sweep[Decimal(70)].passed, sweep[Decimal(70)].rugs_passed) == (1, 0)
    assert sweep[Decimal(30)].passed == 3


def test_empty_efficacy_has_no_rates() -> None:
    eff = evaluate_rules([])
    assert eff.cases == 0 and eff.rug_catch_rate is None and eff.false_kill_rate is None


# # Cluster-aware labels: bundled rugs are dumped by linked wallets, not the dev


B1, B2 = key(31), key(32)


def csnap(*, cluster_units: int = 10 * PCT, taken_at: int = T0) -> Snapshot:
    return replace(snap(taken_at=taken_at), cluster_wallets=(B1, B2), cluster_units=cluster_units)


def _sell(user: str, ts: int, tokens: int) -> object:
    return view_transaction(
        f"s-{user[:4]}-{ts}",
        tx(
            slot=ts - T0 + 10,
            ts=ts,
            events=[trade_event(mint=MINT, user=user, ts=ts, tokens=tokens, sol=1, buy=False)],
        ),
    )


def test_snapshot_records_linked_cluster_and_old_rows_still_read(tmp_path: Path) -> None:
    current = LaunchRecord(MINT, T0, PUMP_SUPPLY_UNITS, 5 * PCT, 0, 0, None)
    ev = DevEvidence(
        mint=MINT,
        creator=DEV,
        now=T0,
        current=current,
        prior_launches=(),
        history_complete=True,
        funding_chain=(),
        dev_held_units=5 * PCT,
        current_curve=CURVE,
        early_buyers=(
            EarlyBuyer(B1, 0, DEV, 4 * PCT),
            EarlyBuyer(B2, 0, DEV, 6 * PCT),
            EarlyBuyer(key(33), 1, key(34), 9 * PCT),
        ),
    )
    report = DevForensicsReport(
        verdict="KILL",
        trust_score=Decimal(10),
        findings=(),
        components={},
        linked_wallets=(B1, B2),
        cluster_share=Decimal("0.15"),
        blind_reasons=(),
    )
    s = Snapshot.of(ev, report)
    assert s.cluster_wallets == (B1, B2) and s.cluster_units == 10 * PCT
    assert s.supply_units == PUMP_SUPPLY_UNITS

    path = tmp_path / "s.jsonl"
    log = SnapshotLog(path)
    log.append(s)
    legacy = json.loads(path.read_text().splitlines()[0])
    for k in ("cluster_wallets", "cluster_units", "supply_units"):
        legacy.pop(k)
    path.write_text(path.read_text() + json.dumps(legacy) + "\n")
    new, old = log.read()
    assert new.cluster_wallets == (B1, B2)
    assert (
        old.cluster_wallets == ()
        and old.cluster_units == 0
        and old.supply_units == PUMP_SUPPLY_UNITS
    )


def test_cluster_dump_labels_rug_by_cluster() -> None:
    views = [_sell(B1, T0 + 120, 4 * PCT), _sell(B2, T0 + 180, 2 * PCT)]
    out = label_outcome(
        csnap(), [], cluster_views=views, curve_complete=False, now=T0 + 600, horizon_s=H
    )  # type: ignore[arg-type]
    assert out is not None and out.label == "RUG" and out.rug_by == "cluster"
    assert out.cluster_sold_fraction == Decimal("0.6")


def test_dev_dump_still_labels_rug_by_dev() -> None:
    views = [_sell(DEV, T0 + 60, 4 * PCT)]
    out = label_outcome(csnap(), views, curve_complete=False, now=T0 + 600, horizon_s=H)  # type: ignore[arg-type]
    assert out is not None and out.label == "RUG" and out.rug_by == "dev"


def test_tiny_cluster_selling_is_not_a_rug() -> None:
    # A cluster under 2% of supply selling out is noise, not a rug
    views = [_sell(B1, T0 + 60, PCT)]
    out = label_outcome(
        csnap(cluster_units=PCT),
        [],
        cluster_views=views,
        curve_complete=False,
        now=T0 + 2 * H,
        horizon_s=H,
    )  # type: ignore[arg-type]
    assert out is not None and out.label == "DIED" and out.rug_by is None


def test_cluster_sells_before_the_snapshot_do_not_leak() -> None:
    views = [_sell(B1, T0 - 30, 9 * PCT)]
    out = label_outcome(
        csnap(), [], cluster_views=views, curve_complete=False, now=T0 + 2 * H, horizon_s=H
    )  # type: ignore[arg-type]
    assert out is not None and out.label == "DIED" and out.cluster_sold_fraction == Decimal(0)


def test_outcome_round_trip_keeps_rug_by_and_reads_old_rows(tmp_path: Path) -> None:
    path = tmp_path / "o.jsonl"
    log = OutcomeLog(path)
    log.append(
        Outcome(
            MINT,
            T0,
            "RUG",
            T0 + 1,
            Decimal("0.1"),
            rug_by="cluster",
            cluster_sold_fraction=Decimal("0.7"),
        )
    )
    row = json.loads(path.read_text())
    row.pop("rug_by"), row.pop("cluster_sold_fraction")
    path.write_text(path.read_text() + json.dumps(row) + "\n")
    new, old = log.read()
    assert new.rug_by == "cluster" and new.cluster_sold_fraction == Decimal("0.7")
    assert old.rug_by is None and old.cluster_sold_fraction == Decimal(0)


class _MapSource:
    """Per-address histories, counting reads."""

    def __init__(self, histories: dict[str, list[object]]) -> None:
        self.histories = histories
        self.asked: list[str] = []

    async def signatures(self, address: str, *, max_items: int) -> tuple[list[str], bool]:
        self.asked.append(address)
        return [address], True

    async def views(self, sigs: list[str]) -> list[object]:
        return [v for s in sigs for v in self.histories.get(s, [])]

    async def curve_complete(self, _c: str) -> bool | None:
        return False


async def test_label_pending_reads_each_cluster_wallet(tmp_path: Path) -> None:
    snaps = SnapshotLog(tmp_path / "s.jsonl")
    snaps.append(csnap())
    outcomes = OutcomeLog(tmp_path / "o.jsonl")
    source = _MapSource({B1: [_sell(B1, T0 + 50, 4 * PCT)], B2: [_sell(B2, T0 + 70, 3 * PCT)]})
    assert await label_pending(snaps, outcomes, source, now=T0 + 3600, horizon_s=H) == 1  # type: ignore[arg-type]
    (row,) = outcomes.read()
    assert row.label == "RUG" and row.rug_by == "cluster"
    assert set(source.asked) == {DEV, B1, B2}

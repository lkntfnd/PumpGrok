"""Dev-forensics rules: hard kills, trust score, BLIND (pure, no I/O)."""

from __future__ import annotations

from dataclasses import replace
from decimal import Decimal

import pytest

from pumpgrok.tools.safety.forensics.model import (
    PUMP_SUPPLY_UNITS,
    DevEvidence,
    EarlyBuyer,
    FundingHop,
    LaunchRecord,
)
from pumpgrok.tools.safety.forensics.rules import ForensicsThresholds, evaluate

NOW = 1_780_000_000
DAY = 86_400
MINT = "M" * 44
DEV = "D" * 44
FUNDER = "F" * 44
GRAND = "G" * 44
PCT = PUMP_SUPPLY_UNITS // 100


# # Builders


def launch(
    mint: str = "P" * 44,
    *,
    age_days: float = 10,
    stake_pct: int = 5,
    sold_fast_pct_of_stake: int = 0,
    graduated: bool | None = False,
) -> LaunchRecord:
    acquired = stake_pct * PCT
    return LaunchRecord(
        mint=mint,
        created_at=NOW - int(age_days * DAY),
        supply_units=PUMP_SUPPLY_UNITS,
        dev_acquired_units=acquired,
        dev_sold_fast_units=acquired * sold_fast_pct_of_stake // 100,
        dev_sold_total_units=acquired * sold_fast_pct_of_stake // 100,
        graduated=graduated,
    )


def evidence(**overrides: object) -> DevEvidence:
    base = DevEvidence(
        mint=MINT,
        creator=DEV,
        now=NOW,
        current=launch(MINT, age_days=0, stake_pct=3),
        prior_launches=(),
        history_complete=True,
        funding_chain=(
            FundingHop(wallet=DEV, funder=FUNDER, funded_at=NOW - 60 * DAY, complete=True),
            FundingHop(wallet=FUNDER, funder=GRAND, funded_at=NOW - 400 * DAY, complete=True),
        ),
        early_buyers=(),
        dev_held_units=3 * PCT,
    )
    return replace(base, **overrides)  # type: ignore[arg-type]


def codes(report: object) -> set[str]:
    return {f.code for f in report.findings}  # type: ignore[attr-defined]


# # Hard kills


def test_clean_established_dev_passes() -> None:
    priors = (launch(graduated=True), launch("Q" * 44, age_days=40, graduated=True))
    report = evaluate(evidence(prior_launches=priors), flagged=frozenset())
    assert report.verdict == "PASS"
    assert report.trust_score is not None and report.trust_score >= Decimal(60)
    assert not [f for f in report.findings if f.severity == "kill"]


def test_prior_dump_is_kill() -> None:
    rug = launch(stake_pct=8, sold_fast_pct_of_stake=90)
    report = evaluate(evidence(prior_launches=(rug,)), flagged=frozenset())
    assert report.verdict == "KILL"
    assert "PRIOR_DUMP" in codes(report)


def test_small_stake_fast_sell_is_not_a_dump() -> None:
    # Dev held 1% and sold it: noise, not a rug.
    tiny = launch(stake_pct=1, sold_fast_pct_of_stake=100)
    report = evaluate(evidence(prior_launches=(tiny,)), flagged=frozenset())
    assert "PRIOR_DUMP" not in codes(report)


def test_serial_launcher_with_mostly_dead_tokens_is_kill() -> None:
    priors = tuple(
        launch(c * 44, age_days=d, graduated=False) for c, d in (("A", 3), ("B", 9), ("C", 20))
    )
    report = evaluate(evidence(prior_launches=priors), flagged=frozenset())
    assert "SERIAL_LAUNCHER" in codes(report)
    assert report.verdict == "KILL"


def test_serial_launcher_with_graduations_is_only_warned() -> None:
    priors = tuple(
        launch(c * 44, age_days=d, graduated=True) for c, d in (("A", 3), ("B", 9), ("C", 20))
    )
    report = evaluate(evidence(prior_launches=priors), flagged=frozenset())
    assert "SERIAL_LAUNCHER" not in codes(report)
    assert "FREQUENT_LAUNCHER" in codes(report)


def test_old_launches_do_not_count_toward_serial_window() -> None:
    priors = tuple(
        launch(c * 44, age_days=d, graduated=False) for c, d in (("A", 40), ("B", 50), ("C", 60))
    )
    report = evaluate(evidence(prior_launches=priors), flagged=frozenset())
    assert "SERIAL_LAUNCHER" not in codes(report)


def test_flagged_dev_or_funder_up_to_two_hops_is_kill() -> None:
    for addr in (DEV, FUNDER, GRAND):
        report = evaluate(evidence(), flagged=frozenset({addr}))
        assert report.verdict == "KILL", addr
        assert "RUGGER_LINK" in codes(report)


def test_bundled_launch_over_threshold_is_kill() -> None:
    shared = "S" * 44
    fresh = NOW - 300
    buyers = (
        EarlyBuyer(
            wallet="b1" + "1" * 42,
            slot_offset=0,
            funder=shared,
            held_units=4 * PCT,
            funded_at=fresh,
        ),
        EarlyBuyer(
            wallet="b2" + "2" * 42,
            slot_offset=0,
            funder=shared,
            held_units=4 * PCT,
            funded_at=fresh,
        ),
        EarlyBuyer(wallet="b3" + "3" * 42, slot_offset=1, funder=DEV, held_units=5 * PCT),
    )
    report = evaluate(evidence(early_buyers=buyers), flagged=frozenset())
    # dev 3% + 4 + 4 + 5 = 16% >= 15%
    assert report.cluster_share == Decimal("0.16")
    assert "BUNDLED_LAUNCH" in codes(report)
    assert set(report.linked_wallets) == {b.wallet for b in buyers}


def test_independent_early_buyers_are_not_linked() -> None:
    buyers = tuple(
        EarlyBuyer(
            wallet=f"b{i}" + str(i) * 42,
            slot_offset=0,
            funder=f"f{i}" + str(i) * 42,
            held_units=5 * PCT,
        )
        for i in range(1, 4)
    )
    report = evaluate(evidence(early_buyers=buyers), flagged=frozenset())
    assert report.linked_wallets == ()
    assert "BUNDLED_LAUNCH" not in codes(report)


def test_buyer_funded_by_dev_funder_is_linked() -> None:
    buyer = EarlyBuyer(
        wallet="b" * 44, slot_offset=0, funder=FUNDER, held_units=PCT, funded_at=NOW - 60
    )
    report = evaluate(evidence(early_buyers=(buyer,)), flagged=frozenset())
    assert report.linked_wallets == (buyer.wallet,)


def test_shared_funder_long_before_launch_is_not_linked() -> None:
    # Two old wallets funded by the same busy address months ago: coincidence, not a bundle
    old = NOW - 90 * DAY
    buyers = tuple(
        EarlyBuyer(
            wallet=f"b{i}" + str(i) * 42,
            slot_offset=0,
            funder="S" * 44,
            held_units=8 * PCT,
            funded_at=old,
        )
        for i in (1, 2)
    )
    report = evaluate(evidence(early_buyers=buyers), flagged=frozenset())
    assert report.linked_wallets == ()


def test_exchange_funder_never_links() -> None:
    buyers = tuple(
        EarlyBuyer(
            wallet=f"b{i}" + str(i) * 42,
            slot_offset=0,
            funder="X" * 44,
            held_units=8 * PCT,
            funded_at=NOW - 60,
            funder_type="exchange",
        )
        for i in (1, 2)
    )
    report = evaluate(evidence(early_buyers=buyers), flagged=frozenset())
    assert report.linked_wallets == ()


def test_buyer_funded_directly_by_dev_links_regardless_of_time() -> None:
    buyer = EarlyBuyer(
        wallet="b" * 44, slot_offset=0, funder=DEV, held_units=PCT, funded_at=NOW - 300 * DAY
    )
    report = evaluate(evidence(early_buyers=(buyer,)), flagged=frozenset())
    assert report.linked_wallets == (buyer.wallet,)


def test_dev_dumping_current_token_is_kill() -> None:
    current = launch(MINT, age_days=0, stake_pct=6, sold_fast_pct_of_stake=60)
    report = evaluate(evidence(current=current), flagged=frozenset())
    assert "DEV_SELLING_NOW" in codes(report)
    assert report.verdict == "KILL"


# # BLIND and score


def test_incomplete_history_without_kill_is_blind() -> None:
    report = evaluate(evidence(history_complete=False), flagged=frozenset())
    assert report.verdict == "BLIND"
    assert report.blind_reasons


def test_kill_beats_blind() -> None:
    report = evaluate(evidence(history_complete=False), flagged=frozenset({DEV}))
    assert report.verdict == "KILL"


def test_fresh_wallet_first_launch_scores_low_trust() -> None:
    chain = (FundingHop(wallet=DEV, funder=FUNDER, funded_at=NOW - 600, complete=True),)
    report = evaluate(evidence(funding_chain=chain), flagged=frozenset())
    assert report.verdict == "LOW_TRUST"
    assert report.components["wallet_age"] == Decimal(0)


def test_unknown_funder_is_neutral_and_reported() -> None:
    chain = (FundingHop(wallet=DEV, funder=None, funded_at=None, complete=False),)
    report = evaluate(evidence(funding_chain=chain), flagged=frozenset())
    assert report.components["wallet_age"] == Decimal("0.5")
    assert "FUNDER_UNKNOWN" in codes(report)


def test_score_is_bounded_and_deterministic() -> None:
    ev = evidence(prior_launches=(launch(graduated=True),))
    a = evaluate(ev, flagged=frozenset())
    b = evaluate(ev, flagged=frozenset())
    assert a == b
    assert a.trust_score is not None
    assert Decimal(0) <= a.trust_score <= Decimal(100)


def test_thresholds_are_configurable() -> None:
    strict = ForensicsThresholds(pass_score=Decimal(99))
    report = evaluate(
        evidence(prior_launches=(launch(graduated=True),)), flagged=frozenset(), thresholds=strict
    )
    assert report.verdict == "LOW_TRUST"


def test_thresholds_reject_weights_not_summing_to_one() -> None:
    with pytest.raises(ValueError, match="weights"):
        ForensicsThresholds(weights={"wallet_age": Decimal("0.5")})


# # Upgrades: linking anchors


def test_grand_funder_does_not_link_buyers() -> None:
    # The funder's funder is often an exchange; it only feeds RUGGER_LINK
    buyer = EarlyBuyer(
        wallet="b" * 44, slot_offset=0, funder=GRAND, held_units=PCT, funded_at=NOW - 60
    )
    report = evaluate(evidence(early_buyers=(buyer,)), flagged=frozenset())
    assert report.linked_wallets == ()


def test_busy_dev_funder_does_not_link_buyers() -> None:
    chain = (
        FundingHop(
            wallet=DEV, funder=FUNDER, funded_at=NOW - 60 * DAY, complete=True, funder_type="busy"
        ),
    )
    buyer = EarlyBuyer(
        wallet="b" * 44, slot_offset=0, funder=FUNDER, held_units=PCT, funded_at=NOW - 60
    )
    report = evaluate(evidence(funding_chain=chain, early_buyers=(buyer,)), flagged=frozenset())
    assert report.linked_wallets == ()


def test_busy_shared_funder_never_links() -> None:
    buyers = tuple(
        EarlyBuyer(
            wallet=f"b{i}" + str(i) * 42,
            slot_offset=0,
            funder="X" * 44,
            held_units=8 * PCT,
            funded_at=NOW - 60,
            funder_type="busy",
        )
        for i in (1, 2)
    )
    report = evaluate(evidence(early_buyers=buyers), flagged=frozenset())
    assert report.linked_wallets == ()


def test_grand_funder_still_feeds_rugger_link() -> None:
    report = evaluate(evidence(), flagged=frozenset({GRAND}))
    assert "RUGGER_LINK" in codes(report)

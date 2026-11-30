"""Hard kills plus a 0-100 trust score over :class:`DevEvidence`.

Any kill finding ends the path (``KILL``). Without a kill, an incomplete
creator history is ``BLIND``: a short window can hide prior rugs. Otherwise
the weighted score decides ``PASS`` or ``LOW_TRUST``.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from decimal import Decimal

from pumpgrok.tools.safety.forensics.model import (
    DevEvidence,
    DevForensicsReport,
    EarlyBuyer,
    Finding,
    Verdict,
)

_DAY = 86_400
_ZERO = Decimal(0)
_ONE = Decimal(1)
_HALF = Decimal("0.5")

COMPONENTS = ("wallet_age", "track_record", "exit_style", "concentration", "launch_frequency")


def _default_weights() -> dict[str, Decimal]:
    return {
        "wallet_age": Decimal("0.15"),
        "track_record": Decimal("0.25"),
        "exit_style": Decimal("0.25"),
        "concentration": Decimal("0.20"),
        "launch_frequency": Decimal("0.15"),
    }


@dataclass(frozen=True, slots=True)
class ForensicsThresholds:
    """Rule knobs. Defaults are conservative starting points, not tuned values."""

    dump_min_stake: Decimal = Decimal("0.02")
    dump_sold_fraction: Decimal = Decimal("0.80")
    dump_window_s: int = 1_800
    serial_window_days: int = 30
    serial_min_launches: int = 3
    serial_dead_fraction: Decimal = Decimal("0.66")
    bundle_share: Decimal = Decimal("0.15")
    bundle_fund_window_s: int = 86_400
    current_sell_fraction: Decimal = Decimal("0.50")
    pass_score: Decimal = Decimal(60)
    weights: dict[str, Decimal] = field(default_factory=_default_weights)

    def __post_init__(self) -> None:
        if set(self.weights) != set(COMPONENTS) or sum(self.weights.values()) != _ONE:
            raise ValueError(f"forensics weights must cover {COMPONENTS} and sum to 1")


# # Linking


# Funder types that fund many unrelated wallets: never a link on their own
NON_LINKING = frozenset({"exchange", "busy"})


def _chain_addresses(ev: DevEvidence) -> set[str]:
    """Creator and every wallet in its funding chain: the RUGGER_LINK scope."""
    found = {ev.creator}
    for hop in ev.funding_chain:
        found.add(hop.wallet)
        if hop.funder:
            found.add(hop.funder)
    return found


def _link_anchors(ev: DevEvidence) -> set[str]:
    """Creator plus its direct funder, unless that funder is busy or an exchange.

    The funder's funder is left out: it is often an exchange and only feeds RUGGER_LINK.
    """
    found = {ev.creator}
    direct = ev.funding_chain[0] if ev.funding_chain else None
    if direct and direct.funder and direct.funder_type not in NON_LINKING:
        found.add(direct.funder)
    return found


def _fresh(buyer: EarlyBuyer, launch_ts: int, window_s: int) -> bool:
    return buyer.funded_at is not None and abs(launch_ts - buyer.funded_at) <= window_s


def _linked_buyers(ev: DevEvidence, t: ForensicsThresholds) -> tuple[str, ...]:
    """Buyers tied to the dev: dev-funded, or freshly funded by the dev chain or a shared funder.

    Busy addresses such as exchange hot wallets fund many unrelated wallets, so a shared
    or chain funder only links when funding landed inside ``bundle_fund_window_s`` of
    launch, and a funder typed ``exchange`` or ``busy`` never links on its own.
    """
    anchors = _link_anchors(ev)
    launch_ts = ev.current.created_at if ev.current else ev.now
    buyers = [b for b in ev.early_buyers if b.wallet != ev.creator]
    fresh = [
        b
        for b in buyers
        if b.funder
        and b.funder_type not in NON_LINKING
        and _fresh(b, launch_ts, t.bundle_fund_window_s)
    ]
    shared = Counter(b.funder for b in fresh)
    linked = {b.wallet for b in buyers if b.wallet in anchors or b.funder == ev.creator}
    linked |= {b.wallet for b in fresh if b.funder in anchors or shared[b.funder] >= 2}
    return tuple(sorted(linked))


def _cluster_share(ev: DevEvidence, linked: tuple[str, ...]) -> Decimal:
    if ev.supply_units <= 0:
        return _ZERO
    wanted = set(linked)
    held = ev.dev_held_units + sum(b.held_units for b in ev.early_buyers if b.wallet in wanted)
    return Decimal(held) / Decimal(ev.supply_units)


# # Kills


def _kills(
    ev: DevEvidence,
    flagged: frozenset[str],
    linked: tuple[str, ...],
    share: Decimal,
    t: ForensicsThresholds,
) -> list[Finding]:
    out: list[Finding] = []
    for rec in ev.prior_launches:
        if rec.stake_share >= t.dump_min_stake and rec.fast_sold_fraction >= t.dump_sold_fraction:
            out.append(
                Finding(
                    "PRIOR_DUMP",
                    "kill",
                    f"{rec.mint}: dev sold {rec.fast_sold_fraction:.0%} of a "
                    f"{rec.stake_share:.1%} stake within {t.dump_window_s // 60} min of launch",
                )
            )

    recent = [r for r in ev.prior_launches if ev.now - r.created_at <= t.serial_window_days * _DAY]
    if len(recent) >= t.serial_min_launches:
        dead = sum(1 for r in recent if r.graduated is False)
        if Decimal(dead) / Decimal(len(recent)) >= t.serial_dead_fraction:
            out.append(
                Finding(
                    "SERIAL_LAUNCHER",
                    "kill",
                    f"{len(recent)} launches in {t.serial_window_days}d, {dead} never graduated",
                )
            )

    chain = _chain_addresses(ev) | {
        b.funder for b in ev.early_buyers if b.wallet in set(linked) and b.funder
    }
    hits = sorted(flagged & (chain | set(linked)))
    if hits:
        out.append(
            Finding("RUGGER_LINK", "kill", f"linked to flagged address(es): {', '.join(hits)}")
        )

    if share >= t.bundle_share:
        out.append(
            Finding(
                "BUNDLED_LAUNCH",
                "kill",
                f"dev plus {len(linked)} linked early buyer(s) hold {share:.1%} of supply",
            )
        )

    cur = ev.current
    if cur is not None and cur.stake_share >= t.dump_min_stake and cur.dev_acquired_units > 0:
        sold = Decimal(cur.dev_sold_total_units) / Decimal(cur.dev_acquired_units)
        if sold >= t.current_sell_fraction:
            out.append(
                Finding(
                    "DEV_SELLING_NOW", "kill", f"dev already sold {sold:.0%} of the current stake"
                )
            )
    return out


# # Score


def _wallet_age(ev: DevEvidence) -> tuple[Decimal, Finding | None]:
    hop = ev.funding_chain[0] if ev.funding_chain else None
    if hop is None or hop.funded_at is None:
        return _HALF, Finding(
            "FUNDER_UNKNOWN", "info", "dev funding source not found in the scanned window"
        )
    age = ev.now - hop.funded_at
    for limit, value in ((3_600, "0"), (_DAY, "0.3"), (7 * _DAY, "0.6"), (30 * _DAY, "0.8")):
        if age < limit:
            return Decimal(value), None
    return _ONE, None


def _components(
    ev: DevEvidence, share: Decimal, t: ForensicsThresholds
) -> tuple[dict[str, Decimal], list[Finding]]:
    notes: list[Finding] = []
    age, note = _wallet_age(ev)
    if note:
        notes.append(note)

    known = [r for r in ev.prior_launches if r.graduated is not None]
    track = Decimal(sum(1 for r in known if r.graduated)) / Decimal(len(known)) if known else _HALF

    priors = ev.prior_launches
    exit_style = (
        _ONE - sum((r.fast_sold_fraction for r in priors), _ZERO) / Decimal(len(priors))
        if priors
        else _HALF
    )

    concentration = max(_ZERO, min(_ONE, _ONE - share / t.bundle_share))

    recent = sum(1 for r in priors if ev.now - r.created_at <= t.serial_window_days * _DAY)
    frequency = {0: _ONE, 1: Decimal("0.8"), 2: _HALF}.get(recent, Decimal("0.2"))
    if recent >= t.serial_min_launches:
        notes.append(
            Finding("FREQUENT_LAUNCHER", "warn", f"{recent} launches in {t.serial_window_days}d")
        )

    comps = {
        "wallet_age": age,
        "track_record": track,
        "exit_style": exit_style,
        "concentration": concentration,
        "launch_frequency": frequency,
    }
    return comps, notes


def evaluate(
    ev: DevEvidence, *, flagged: frozenset[str], thresholds: ForensicsThresholds | None = None
) -> DevForensicsReport:
    """Score one creator. ``flagged`` holds addresses already known to have rugged."""
    t = thresholds or ForensicsThresholds()
    linked = _linked_buyers(ev, t)
    share = _cluster_share(ev, linked)
    kills = _kills(ev, flagged, linked, share, t)
    comps, notes = _components(ev, share, t)
    score = (sum((comps[k] * t.weights[k] for k in COMPONENTS), _ZERO) * 100).quantize(
        Decimal("0.01")
    )

    blind: list[str] = []
    if not ev.history_complete:
        blind.append("creator history exceeds the scan cap; prior launches may be missing")

    verdict: Verdict
    if kills:
        verdict = "KILL"
    elif blind:
        verdict = "BLIND"
    else:
        verdict = "PASS" if score >= t.pass_score else "LOW_TRUST"

    return DevForensicsReport(
        verdict=verdict,
        trust_score=None if verdict == "BLIND" else score,
        findings=tuple(kills + notes),
        components=comps,
        linked_wallets=linked,
        cluster_share=share,
        blind_reasons=tuple(blind),
    )

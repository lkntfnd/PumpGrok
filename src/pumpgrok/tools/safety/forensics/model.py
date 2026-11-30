"""Normalised evidence the forensics rules read. Pure data, no I/O."""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

# Pump.fun mints 1e9 tokens at 6 decimals
PUMP_SUPPLY_UNITS = 1_000_000_000_000_000

Severity = Literal["kill", "warn", "info"]
Verdict = Literal["KILL", "BLIND", "LOW_TRUST", "PASS"]


@dataclass(frozen=True, slots=True)
class LaunchRecord:
    """One token the creator launched, seen through the creator's own trades."""

    mint: str
    created_at: int
    supply_units: int
    dev_acquired_units: int
    dev_sold_fast_units: int
    dev_sold_total_units: int
    graduated: bool | None

    @property
    def stake_share(self) -> Decimal:
        if self.supply_units <= 0:
            return Decimal(0)
        return Decimal(self.dev_acquired_units) / Decimal(self.supply_units)

    @property
    def fast_sold_fraction(self) -> Decimal:
        if self.dev_acquired_units <= 0:
            return Decimal(0)
        return min(Decimal(1), Decimal(self.dev_sold_fast_units) / Decimal(self.dev_acquired_units))


@dataclass(frozen=True, slots=True)
class FundingHop:
    """First incoming SOL transfer to ``wallet``; ``complete``: oldest tx was reached."""

    wallet: str
    funder: str | None
    funded_at: int | None
    complete: bool
    lamports: int | None = None
    funder_label: str | None = None
    funder_type: str | None = None


@dataclass(frozen=True, slots=True)
class EarlyBuyer:
    """A wallet that bought the current mint within the first slots after create."""

    wallet: str
    slot_offset: int
    funder: str | None
    held_units: int
    funded_at: int | None = None
    funder_type: str | None = None


@dataclass(frozen=True, slots=True)
class DevEvidence:
    """Everything the rules need for one (mint, creator) pair."""

    mint: str
    creator: str
    now: int
    current: LaunchRecord | None
    prior_launches: tuple[LaunchRecord, ...]
    history_complete: bool
    funding_chain: tuple[FundingHop, ...]
    early_buyers: tuple[EarlyBuyer, ...]
    dev_held_units: int
    supply_units: int = PUMP_SUPPLY_UNITS
    notes: tuple[str, ...] = field(default=())
    current_curve: str | None = None


@dataclass(frozen=True, slots=True)
class Finding:
    code: str
    severity: Severity
    detail: str


@dataclass(frozen=True, slots=True)
class DevForensicsReport:
    verdict: Verdict
    trust_score: Decimal | None
    findings: tuple[Finding, ...]
    components: dict[str, Decimal]
    linked_wallets: tuple[str, ...]
    cluster_share: Decimal
    blind_reasons: tuple[str, ...]

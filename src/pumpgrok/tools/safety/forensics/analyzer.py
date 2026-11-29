"""Assemble :class:`DevEvidence` for one (mint, creator) from a :class:`HistorySource`."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, replace

from pumpgrok.tools.onchain.pump_events import CreateEvent, TradeEvent
from pumpgrok.tools.safety.forensics.extract import build_launches
from pumpgrok.tools.safety.forensics.model import (
    PUMP_SUPPLY_UNITS,
    DevEvidence,
    EarlyBuyer,
    FundingHop,
    LaunchRecord,
)
from pumpgrok.tools.safety.forensics.source import HistorySource


@dataclass(frozen=True, slots=True)
class ScanLimits:
    """Read budget per report, sized for a free ~10 req/s plan inside the 30 s runner budget.

    A creator past ``creator_signatures`` reads as BLIND rather than half-scanned.
    """

    creator_signatures: int = 300
    prior_launches: int = 15
    funding_hops: int = 2
    curve_signatures: int = 3000
    early_transactions: int = 40
    early_slots: int = 2
    early_buyers: int = 20
    dump_window_s: int = 1800


async def _funding_chain(source: HistorySource, creator: str, hops: int) -> tuple[FundingHop, ...]:
    chain: list[FundingHop] = []
    wallet: str | None = creator
    for _ in range(hops):
        if wallet is None:
            break
        hop = await source.funding(wallet)
        chain.append(hop)
        wallet = hop.funder
    return tuple(chain)


async def _early_buyers(
    source: HistorySource, mint: str, creator: str, curve: str, limits: ScanLimits
) -> tuple[tuple[EarlyBuyer, ...], list[str]]:
    notes: list[str] = []
    sigs, complete = await source.signatures(curve, max_items=limits.curve_signatures)
    if not complete:
        notes.append("curve history exceeds scan cap; early buyers may be missing")
    views = sorted(
        await source.views(list(reversed(sigs))[: limits.early_transactions]), key=lambda v: v.slot
    )
    if not views:
        return (), [*notes, "no curve transactions read"]

    # Anchor on the mint's own create tx; without it the window is not the launch
    create_slot = next(
        (
            v.slot
            for v in views
            if not v.failed and any(isinstance(e, CreateEvent) and e.mint == mint for e in v.events)
        ),
        None,
    )
    if create_slot is None:
        return (), [
            *notes,
            "launch transaction outside the scanned curve window; bundle check skipped",
        ]
    first_slot = create_slot
    offsets: dict[str, int] = {}
    for view in views:
        if view.failed or not 0 <= view.slot - first_slot <= limits.early_slots:
            continue
        for ev in view.events:
            if isinstance(ev, TradeEvent) and ev.is_buy and ev.mint == mint and ev.user != creator:
                offsets.setdefault(ev.user, view.slot - first_slot)
    wallets = list(offsets)[: limits.early_buyers]

    hops = await asyncio.gather(*(source.funding(w) for w in wallets))
    held = await asyncio.gather(*(source.token_balance(w, mint) for w in wallets))
    buyers = tuple(
        EarlyBuyer(
            wallet=w,
            slot_offset=offsets[w],
            funder=hop.funder,
            held_units=h or 0,
            funded_at=hop.funded_at,
            funder_type=hop.funder_type,
        )
        for w, hop, h in zip(wallets, hops, held, strict=True)
    )
    return buyers, notes


async def gather_evidence(
    mint: str,
    creator: str,
    source: HistorySource,
    *,
    now: int,
    limits: ScanLimits | None = None,
) -> DevEvidence:
    """Read the creator's launches, funding chain and the mint's early buyers."""
    lim = limits or ScanLimits()
    notes: list[str] = []

    sigs, complete = await source.signatures(creator, max_items=lim.creator_signatures)
    views = await source.views(sigs)
    if len(views) < len(sigs):
        complete = False
        notes.append(f"{len(sigs) - len(views)} creator transaction(s) unreadable")

    traces = build_launches(creator, views, dump_window_s=lim.dump_window_s)
    current_trace = traces.pop(mint, None)
    priors = sorted(traces.values(), key=lambda t: t.record.created_at, reverse=True)[
        : lim.prior_launches
    ]
    graduated = await asyncio.gather(*(source.curve_complete(t.bonding_curve) for t in priors))
    prior_records: tuple[LaunchRecord, ...] = tuple(
        replace(t.record, graduated=g) for t, g in zip(priors, graduated, strict=True)
    )

    chain = await _funding_chain(source, creator, lim.funding_hops)

    buyers: tuple[EarlyBuyer, ...] = ()
    if current_trace is None:
        notes.append(
            "mint create not found in creator history; bonding curve unknown, bundle check skipped"
        )
    else:
        buyers, extra = await _early_buyers(source, mint, creator, current_trace.bonding_curve, lim)
        notes.extend(extra)

    held = await source.token_balance(creator, mint)
    if held is None:
        notes.append("creator balance unreadable; counted as zero")
    current = current_trace.record if current_trace else None
    return DevEvidence(
        mint=mint,
        creator=creator,
        now=now,
        current=current,
        prior_launches=prior_records,
        history_complete=complete,
        funding_chain=chain,
        early_buyers=buyers,
        dev_held_units=held or 0,
        supply_units=current.supply_units if current else PUMP_SUPPLY_UNITS,
        notes=tuple(notes),
        current_curve=current_trace.bonding_curve if current_trace else None,
    )

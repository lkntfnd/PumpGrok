"""jsonParsed transactions -> SOL transfers, pump events, launches and funders. Pure."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, replace
from typing import Any

from pumpgrok.tools.onchain.pump_events import (
    CreateEvent,
    EventDecodeError,
    PumpEvent,
    TradeEvent,
    decode_program_data,
)
from pumpgrok.tools.safety.forensics.model import PUMP_SUPPLY_UNITS, FundingHop, LaunchRecord

PUMP_PROGRAM_ID = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
_DATA_PREFIX = "Program data: "
_INVOKE = re.compile(r"Program (\S+) invoke \[\d+\]")
_RESULT = re.compile(r"Program (\S+) (?:success|failed.*)")
# 0.01 SOL: dust and address-poisoning sends sit far below any real funding
DUST_LAMPORTS = 10_000_000
_SOL_MOVES = {
    "transfer": "destination",
    "transferWithSeed": "destination",
    "createAccount": "newAccount",
}


@dataclass(frozen=True, slots=True)
class SolTransfer:
    source: str
    destination: str
    lamports: int


@dataclass(frozen=True, slots=True)
class TxView:
    signature: str
    slot: int
    block_time: int | None
    failed: bool
    transfers: tuple[SolTransfer, ...]
    events: tuple[PumpEvent, ...]


@dataclass(frozen=True, slots=True)
class LaunchTrace:
    record: LaunchRecord
    bonding_curve: str


# # Transaction view


def _instructions(tx: dict[str, Any], meta: dict[str, Any]) -> Iterable[object]:
    message = (tx.get("transaction") or {}).get("message") or {}
    yield from message.get("instructions") or []
    for group in meta.get("innerInstructions") or []:
        if isinstance(group, dict):
            yield from group.get("instructions") or []


def _transfer(ix: object) -> SolTransfer | None:
    if not isinstance(ix, dict) or ix.get("program") != "system":
        return None
    parsed = ix.get("parsed")
    if not isinstance(parsed, dict):
        return None
    dest_key = _SOL_MOVES.get(str(parsed.get("type")))
    info = parsed.get("info")
    if dest_key is None or not isinstance(info, dict):
        return None
    source, dest, lamports = info.get("source"), info.get(dest_key), info.get("lamports")
    if not (isinstance(source, str) and isinstance(dest, str) and isinstance(lamports, int)):
        return None
    return SolTransfer(source, dest, lamports)


def _pump_events(logs: Sequence[object]) -> tuple[PumpEvent, ...]:
    stack: list[str] = []
    found: list[PumpEvent] = []
    for line in logs:
        if not isinstance(line, str):
            continue
        if line.startswith(_DATA_PREFIX):
            if stack and stack[-1] == PUMP_PROGRAM_ID:
                try:
                    found.append(decode_program_data(line[len(_DATA_PREFIX) :]))
                except EventDecodeError:
                    continue
        elif (invoked := _INVOKE.fullmatch(line)) is not None:
            stack.append(invoked.group(1))
        elif stack and _RESULT.fullmatch(line) is not None:
            stack.pop()
    return tuple(found)


def view_transaction(signature: str, tx: object) -> TxView | None:
    """Normalise one jsonParsed ``getTransaction`` result; ``None`` when unusable."""
    if not isinstance(tx, dict):
        return None
    meta = tx.get("meta")
    if not isinstance(meta, dict):
        return None
    slot = tx.get("slot")
    block_time = tx.get("blockTime")
    transfers = tuple(t for ix in _instructions(tx, meta) if (t := _transfer(ix)))
    return TxView(
        signature=signature,
        slot=slot if isinstance(slot, int) else 0,
        block_time=block_time if isinstance(block_time, int) else None,
        failed=meta.get("err") is not None,
        transfers=transfers,
        events=_pump_events(meta.get("logMessages") or []),
    )


# # Launches


def build_launches(
    creator: str, views: Iterable[TxView], *, dump_window_s: int
) -> dict[str, LaunchTrace]:
    """Every mint ``creator`` created, with the creator's own buys and sells on it."""
    ok = [v for v in views if not v.failed]
    traces: dict[str, LaunchTrace] = {}
    for view in ok:
        for ev in view.events:
            if (
                isinstance(ev, CreateEvent)
                and creator in (ev.user, ev.creator)
                and ev.mint not in traces
            ):
                supply = ev.token_total_supply or PUMP_SUPPLY_UNITS
                record = LaunchRecord(ev.mint, ev.timestamp, supply, 0, 0, 0, None)
                traces[ev.mint] = LaunchTrace(record, ev.bonding_curve)

    for view in ok:
        for ev in view.events:
            if not isinstance(ev, TradeEvent) or ev.user != creator or ev.mint not in traces:
                continue
            trace = traces[ev.mint]
            rec = trace.record
            if ev.is_buy:
                rec = replace(rec, dev_acquired_units=rec.dev_acquired_units + ev.token_amount)
            else:
                fast = ev.timestamp - rec.created_at <= dump_window_s
                rec = replace(
                    rec,
                    dev_sold_total_units=rec.dev_sold_total_units + ev.token_amount,
                    dev_sold_fast_units=rec.dev_sold_fast_units + (ev.token_amount if fast else 0),
                )
            traces[ev.mint] = LaunchTrace(rec, trace.bonding_curve)
    return traces


# # Funding


def first_funder(
    wallet: str,
    views_oldest_first: Iterable[TxView],
    *,
    complete: bool,
    min_lamports: int = DUST_LAMPORTS,
) -> FundingHop:
    """First successful incoming SOL transfer of at least ``min_lamports`` from another address."""
    for view in views_oldest_first:
        if view.failed:
            continue
        for t in view.transfers:
            if t.destination == wallet and t.source != wallet and t.lamports >= min_lamports:
                return FundingHop(wallet, t.source, view.block_time, complete, lamports=t.lamports)
    return FundingHop(wallet, None, None, complete)

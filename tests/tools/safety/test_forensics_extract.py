"""Forensics extraction: jsonParsed tx -> transfers/events -> launches and funders."""

from __future__ import annotations

from _forensics_fixtures import create_event, key, trade_event, tx

from pumpgrok.tools.onchain.pump_events import CreateEvent, TradeEvent
from pumpgrok.tools.safety.forensics.extract import (
    build_launches,
    first_funder,
    view_transaction,
)
from pumpgrok.tools.safety.forensics.model import PUMP_SUPPLY_UNITS

DEV = key(1)
FUNDER = key(2)
MINT_A = key(10)
CURVE_A = key(11)
MINT_B = key(12)
T0 = 1_780_000_000
PCT = PUMP_SUPPLY_UNITS // 100


# # view_transaction


def test_view_extracts_system_transfers_and_pump_events() -> None:
    raw = tx(
        slot=5,
        ts=T0,
        transfers=[(FUNDER, DEV, 2_000_000_000)],
        events=[
            create_event(mint=MINT_A, curve=CURVE_A, user=DEV, ts=T0),
            trade_event(mint=MINT_A, user=DEV, ts=T0, tokens=5 * PCT, sol=1, buy=True),
        ],
    )
    view = view_transaction("sigA", raw)
    assert view is not None
    assert view.slot == 5 and view.block_time == T0 and not view.failed
    assert [(t.source, t.destination, t.lamports) for t in view.transfers] == [
        (FUNDER, DEV, 2_000_000_000)
    ]
    kinds = [type(e) for e in view.events]
    assert kinds == [CreateEvent, TradeEvent]
    assert view.events[0].mint == MINT_A  # type: ignore[union-attr]


def test_view_reads_inner_instructions_and_create_account() -> None:
    raw = tx(slot=1, ts=T0)
    raw["meta"]["innerInstructions"] = [
        {
            "index": 0,
            "instructions": [
                {
                    "program": "system",
                    "parsed": {
                        "type": "createAccount",
                        "info": {"source": FUNDER, "newAccount": DEV, "lamports": 7},
                    },
                },
            ],
        }
    ]
    view = view_transaction("s", raw)
    assert view is not None
    assert [(t.source, t.destination, t.lamports) for t in view.transfers] == [(FUNDER, DEV, 7)]


def test_view_ignores_data_from_other_programs_and_garbage() -> None:
    raw = tx(slot=1, ts=T0)
    raw["meta"]["logMessages"] = [
        "Program Other111 invoke [1]",
        "Program data: AAAA",
        "Program Other111 success",
        "Program 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P invoke [1]",
        "Program data: not-base64!!",
        "Program 6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P success",
    ]
    view = view_transaction("s", raw)
    assert view is not None and view.events == ()


def test_view_rejects_non_dict_and_flags_failed() -> None:
    assert view_transaction("s", None) is None
    assert view_transaction("s", "x") is None
    failed = view_transaction("s", tx(slot=1, ts=T0, err={"InstructionError": [0, "x"]}))
    assert failed is not None and failed.failed


# # build_launches


def _history() -> list[dict[str, object]]:
    return [
        tx(
            slot=1,
            ts=T0,
            events=[
                create_event(mint=MINT_A, curve=CURVE_A, user=DEV, ts=T0),
                trade_event(mint=MINT_A, user=DEV, ts=T0, tokens=10 * PCT, sol=1, buy=True),
            ],
        ),
        tx(
            slot=2,
            ts=T0 + 600,
            events=[
                trade_event(mint=MINT_A, user=DEV, ts=T0 + 600, tokens=9 * PCT, sol=1, buy=False),
            ],
        ),
        tx(
            slot=3,
            ts=T0 + 7200,
            events=[
                trade_event(mint=MINT_A, user=DEV, ts=T0 + 7200, tokens=1 * PCT, sol=1, buy=False),
            ],
        ),
        # Someone else's trade in a dev tx must not count
        tx(
            slot=4,
            ts=T0 + 10,
            events=[
                trade_event(mint=MINT_A, user=FUNDER, ts=T0 + 10, tokens=50 * PCT, sol=1, buy=True),
            ],
        ),
        # Dev trading a token he did not create is not a launch
        tx(
            slot=5,
            ts=T0,
            events=[
                trade_event(mint=MINT_B, user=DEV, ts=T0, tokens=PCT, sol=1, buy=True),
            ],
        ),
    ]


def test_build_launches_tracks_dev_stake_and_fast_sells() -> None:
    views = [v for i, raw in enumerate(_history()) if (v := view_transaction(f"s{i}", raw))]
    launches = build_launches(DEV, views, dump_window_s=1800)
    assert set(launches) == {MINT_A}
    rec = launches[MINT_A].record
    assert rec.created_at == T0
    assert rec.dev_acquired_units == 10 * PCT
    assert rec.dev_sold_fast_units == 9 * PCT
    assert rec.dev_sold_total_units == 10 * PCT
    assert rec.graduated is None
    assert launches[MINT_A].bonding_curve == CURVE_A


def test_failed_transactions_do_not_count() -> None:
    raw = tx(
        slot=9,
        ts=T0,
        err={"x": 1},
        events=[create_event(mint=MINT_A, curve=CURVE_A, user=DEV, ts=T0)],
    )
    view = view_transaction("s", raw)
    assert view is not None
    assert build_launches(DEV, [view], dump_window_s=1800) == {}


# # first_funder


def test_first_funder_is_first_incoming_sol_transfer() -> None:
    views = [
        view_transaction("a", tx(slot=1, ts=T0, transfers=[(DEV, key(9), 5)])),
        view_transaction("b", tx(slot=2, ts=T0 + 5, transfers=[(FUNDER, DEV, 3_000_000_000)])),
        view_transaction("c", tx(slot=3, ts=T0 + 9, transfers=[(key(7), DEV, 1)])),
    ]
    hop = first_funder(DEV, [v for v in views if v], complete=True)
    assert hop.funder == FUNDER and hop.funded_at == T0 + 5 and hop.lamports == 3_000_000_000
    assert hop.complete


def test_first_funder_unknown_when_no_incoming() -> None:
    view = view_transaction("a", tx(slot=1, ts=T0, transfers=[(DEV, key(9), 5)]))
    assert view is not None
    hop = first_funder(DEV, [view], complete=False)
    assert hop.funder is None and hop.funded_at is None and not hop.complete


def test_dust_transfers_are_not_funding() -> None:
    # Spam wallets dust fresh addresses; a dust sender must never read as the funder
    views = [
        view_transaction("a", tx(slot=1, ts=T0, transfers=[(key(66), DEV, 1_000)])),
        view_transaction("b", tx(slot=2, ts=T0 + 5, transfers=[(FUNDER, DEV, 2_000_000_000)])),
    ]
    hop = first_funder(DEV, [v for v in views if v], complete=True)
    assert hop.funder == FUNDER


def test_dust_threshold_is_configurable() -> None:
    view = view_transaction("a", tx(slot=1, ts=T0, transfers=[(key(66), DEV, 1_000)]))
    assert view is not None
    assert first_funder(DEV, [view], complete=True, min_lamports=1).funder == key(66)

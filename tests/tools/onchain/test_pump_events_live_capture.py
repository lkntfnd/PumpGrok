"""Decoded pump trade events against real mainnet bonding-curve accounts.

The fixture was captured by a read-only mainnet probe on 2026-12-02. For every match sample,
the newest signature on the curve account emitted the trade event, so the account's
first 49 token-first bytes hold exactly the reserves the event reports.
"""

from __future__ import annotations

import base64
import json
import struct
from pathlib import Path
from typing import Any

import pytest

from pumpgrok.tools.onchain.curve_layout import CurveDecodeError, decode_curve_account
from pumpgrok.tools.onchain.pump_events import TradeEvent, decode_program_data

FIXTURE = json.loads(
    (Path(__file__).resolve().parent / "data" / "pump_live_trades.json").read_text("utf-8")
)
_CURVE_HEAD = struct.Struct("<8sQQQQQB")
_CURVE_DISCRIMINATOR = bytes.fromhex("17b7f83760d8ac60")


def _trade(payload: str) -> TradeEvent:
    event = decode_program_data(payload)
    assert isinstance(event, TradeEvent)
    return event


@pytest.mark.parametrize("sample", FIXTURE["matches"], ids=lambda s: s["mint"][:8])
def test_decoded_reserves_equal_the_curve_account(sample: dict[str, Any]) -> None:
    event = _trade(sample["event_payload_b64"])
    raw = base64.b64decode(sample["account_b64"])
    disc, vtok, vsol, rtok, rsol, _supply, complete = _CURVE_HEAD.unpack_from(raw)

    assert event.mint == sample["mint"]
    assert event.mayhem_mode is sample["mayhem_mode"]
    assert disc == _CURVE_DISCRIMINATOR
    assert complete == 0
    assert (
        event.virtual_token_reserves,
        event.virtual_sol_reserves,
        event.real_token_reserves,
        event.real_sol_reserves,
    ) == (vtok, vsol, rtok, rsol)


@pytest.mark.parametrize("sample", FIXTURE["matches"], ids=lambda s: s["mint"][:8])
def test_virtual_offsets_hold_for_every_sample(sample: dict[str, Any]) -> None:
    event = _trade(sample["event_payload_b64"])
    # The token offset is the same for every pump curve; the SOL offset is 30 SOL on a
    # standard curve and per-mint on a mayhem curve, never negative.
    assert event.virtual_token_reserves - event.real_token_reserves == 279_900_000_000_000
    assert event.virtual_sol_reserves > event.real_sol_reserves
    if not event.mayhem_mode:
        assert event.virtual_sol_reserves - event.real_sol_reserves == 30_000_000_000


def test_the_capture_covers_standard_and_mayhem_curves() -> None:
    kinds = {sample["mayhem_mode"] for sample in FIXTURE["matches"]}
    assert kinds == {True, False}
    assert len(FIXTURE["matches"]) >= 5


@pytest.mark.parametrize("sample", FIXTURE["non_sol_quote"], ids=lambda s: s["mint"][:8])
def test_a_curve_quoted_in_another_token_reports_zero_sol_reserves(
    sample: dict[str, Any],
) -> None:
    event = _trade(sample["event_payload_b64"])
    assert event.virtual_sol_reserves == 0
    assert event.real_sol_reserves == 0
    assert event.sol_amount == 0
    assert event.virtual_token_reserves > 0


@pytest.mark.parametrize("sample", FIXTURE["matches"], ids=lambda s: s["mint"][:8])
def test_the_curve_decoder_reads_a_206_byte_sol_account_like_the_event(
    sample: dict[str, Any],
) -> None:
    event = _trade(sample["event_payload_b64"])
    raw = base64.b64decode(sample["account_b64"])
    assert len(raw) == 206
    state = decode_curve_account(raw)
    assert (
        state.virtual_token_reserves_units,
        state.virtual_sol_reserves_lamports,
        state.real_token_reserves_units,
        state.real_sol_reserves_lamports,
    ) == (
        event.virtual_token_reserves,
        event.virtual_sol_reserves,
        event.real_token_reserves,
        event.real_sol_reserves,
    )


@pytest.mark.parametrize("sample", FIXTURE["non_sol_accounts"], ids=lambda s: s["mint"][:8])
def test_the_curve_decoder_refuses_a_curve_quoted_in_another_token(
    sample: dict[str, Any],
) -> None:
    raw = base64.b64decode(sample["account_b64"])
    assert len(raw) == 206
    with pytest.raises(CurveDecodeError, match="other than SOL"):
        decode_curve_account(raw)

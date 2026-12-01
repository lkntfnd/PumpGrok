"""Bonding-curve account decode over Solana RPC (STRUCT-002, B9, T-03-02-01).

Token-first layout: an 8-byte discriminator, five token-first little-endian u64 counters, and a
one-byte completion flag (0/1). The 49-byte token-first layout was approved by human review
(LAYOUT_REVIEWED_BY).
The 166-byte extended layout has no reviewed source and is refused (fail closed).

Current mainnet curve accounts are 206 bytes: the same 49-byte head, then the creator
(32 bytes), the mayhem flag, one more byte, and the quote mint at bytes 83..115. A SOL
curve carries an all-zero quote mint. The head was checked against mainnet trade
events (``tests/tools/onchain/test_pump_events_live_capture.py``). A 206-byte account
quoted in any other token is refused: its reserve fields are in that token's units.
Shared by ``market.price`` and ``onchain.lp_status``.

RPC only: this module performs no HTTP reads outside the injected RPC
client and references no quote endpoint (R44, R46, R47).
"""

from __future__ import annotations

import base64
import struct
from decimal import Decimal
from enum import Enum
from typing import Final

from pydantic import BaseModel, ConfigDict

from pumpgrok.core.units import lamports_to_sol, sol_to_lamports
from pumpgrok.tools._common import UNITS_PER_TOKEN
from pumpgrok.tools.onchain import pump_events

#: Token-first 49-byte layout: disc, virt_token, virt_sol, real_token,
#: real_sol, total_supply, completion flag. Token fields precede SOL fields.
_CURVE_STRUCT = struct.Struct("<8sQQQQQB")
CURVE_ACCOUNT_SIZE = _CURVE_STRUCT.size

#: Token-first 166-byte layout: disc, token_mint, counters (token-first),
#: completion flag, creator, amm_pool, reserved trailer.
_CURVE_STRUCT_166 = struct.Struct("<8s32sQQQQQB32s32s21s")
CURVE_ACCOUNT_SIZE_166 = _CURVE_STRUCT_166.size

#: Current mainnet account size; bytes 83..115 hold the quote mint (all zero for SOL).
CURVE_ACCOUNT_SIZE_206: Final[int] = 206
_QUOTE_MINT = slice(83, 115)

#: Verified bonding-curve discriminator accepted by :func:`decode_curve_account`
#: (the real pump program value); the ASSUMED fixture marker is no longer accepted.
_REAL_DISCRIMINATOR = bytes.fromhex("17b7f83760d8ac60")
_BONDING_CURVE_DISCRIMINATOR = _REAL_DISCRIMINATOR
_EXTENDED_CURVE_ACCOUNT_SIZE = CURVE_ACCOUNT_SIZE_166

#: Bonding-curve layout verification state (R65). VERIFIED for the 49-byte
#: token-first account only, set by the human reviewer named in
#: ``LAYOUT_REVIEWED_BY``. The 166-byte extended layout stays ASSUMED and is
#: refused by :func:`decode_curve_account`. Price admission does not read this
#: status; it is gated by :func:`rpc_curve_price_allowed` provenance.
LAYOUT_STATUS: Final[str] = "VERIFIED"
LAYOUT_REVIEWED_BY: Final[str] = "human:Ove"

#: Lamports of real SOL at which the curve is considered complete (catalog:
#: 85 SOL, the retired oracle ``src/monitor.py:30``). [ASSUMED] threshold.
COMPLETION_SOL_LAMPORTS = sol_to_lamports(Decimal(85))


class CurveDecodeError(ValueError):
    """The account bytes do not match the verified curve layout."""


class CurveState(BaseModel):
    """Decoded bonding-curve counters. Money is int; ratios stay Decimal."""

    model_config = ConfigDict(frozen=True)

    virtual_sol_reserves_lamports: int
    virtual_token_reserves_units: int
    real_sol_reserves_lamports: int
    real_token_reserves_units: int
    total_supply_units: int
    complete: bool


def decode_curve_account(data: bytes) -> CurveState:
    """Decode raw account bytes with the VERIFIED 49-byte token-first head.

    A 206-byte account is decoded from the same head when its quote mint is SOL.
    Raises :class:`CurveDecodeError` for the 166-byte extended layout (ASSUMED,
    refused fail closed), a 206-byte curve quoted in another token, an unsupported
    size, a discriminator, or a completion flag; callers map it to ``DataStale``.
    """
    if len(data) == _EXTENDED_CURVE_ACCOUNT_SIZE:
        raise CurveDecodeError(
            f"{_EXTENDED_CURVE_ACCOUNT_SIZE}-byte extended curve layout is ASSUMED; refused"
        )
    if len(data) == CURVE_ACCOUNT_SIZE_206:
        if any(data[_QUOTE_MINT]):
            raise CurveDecodeError("curve is quoted in a token other than SOL; refused")
    elif len(data) != CURVE_ACCOUNT_SIZE:
        raise CurveDecodeError(f"unsupported curve account size {len(data)}")
    discriminator, vtok, vsol, rtok, rsol, supply, complete = _CURVE_STRUCT.unpack_from(data)
    if discriminator != _BONDING_CURVE_DISCRIMINATOR:
        raise CurveDecodeError("invalid bonding curve discriminator")
    if complete not in (0, 1):
        raise CurveDecodeError(f"curve completion flag not boolean: {complete!r}")
    for name, value in (
        ("virtual_sol", vsol),
        ("virtual_token", vtok),
        ("real_sol", rsol),
        ("real_token", rtok),
        ("supply", supply),
    ):
        if value == 0 and name in ("virtual_sol", "virtual_token", "supply"):
            raise CurveDecodeError(f"curve reserve {name} is zero; price undefined")
    return CurveState(
        virtual_sol_reserves_lamports=vsol,
        virtual_token_reserves_units=vtok,
        real_sol_reserves_lamports=rsol,
        real_token_reserves_units=rtok,
        total_supply_units=supply,
        complete=bool(complete),
    )


def decode_curve_account_base64(data: object) -> CurveState:
    """Decode the ``data`` field of a base64 ``getAccountInfo`` value.

    Accepts only the ``["<base64>", "base64"]`` pair form. The ``jsonParsed``
    object form carries no curve bytes and is rejected as malformed.
    """
    if not isinstance(data, list) or len(data) != 2 or data[1] != "base64":
        raise CurveDecodeError("curve account is not base64-encoded bytes")
    try:
        raw = base64.b64decode(data[0], validate=True)
    except (ValueError, TypeError) as exc:
        raise CurveDecodeError("curve account base64 is malformed") from exc
    return decode_curve_account(raw)


def encode_curve_fixture(
    *,
    virtual_sol_reserves_lamports: int,
    virtual_token_reserves_units: int,
    real_sol_reserves_lamports: int,
    real_token_reserves_units: int,
    total_supply_units: int,
    complete: bool,
    size: int = CURVE_ACCOUNT_SIZE,
    token_mint: bytes = b"",
    quote_mint: bytes = b"",
) -> bytes:
    """Build token-first curve account bytes for tests. Never in production."""
    flag = 1 if complete else 0
    if size == CURVE_ACCOUNT_SIZE_206:
        head = _CURVE_STRUCT.pack(
            _REAL_DISCRIMINATOR,
            virtual_token_reserves_units,
            virtual_sol_reserves_lamports,
            real_token_reserves_units,
            real_sol_reserves_lamports,
            total_supply_units,
            flag,
        )
        body = bytearray(head.ljust(CURVE_ACCOUNT_SIZE_206, b"\x00"))
        body[_QUOTE_MINT] = bytes(quote_mint).ljust(32, b"\x00")[:32]
        return bytes(body)
    if size == CURVE_ACCOUNT_SIZE_166:
        return _CURVE_STRUCT_166.pack(
            _REAL_DISCRIMINATOR,
            bytes(token_mint).ljust(32, b"\x00")[:32],
            virtual_token_reserves_units,
            virtual_sol_reserves_lamports,
            real_token_reserves_units,
            real_sol_reserves_lamports,
            total_supply_units,
            flag,
            b"\x00" * 32,
            b"\x00" * 32,
            b"\x00" * 21,
        )
    return _CURVE_STRUCT.pack(
        _REAL_DISCRIMINATOR,
        virtual_token_reserves_units,
        virtual_sol_reserves_lamports,
        real_token_reserves_units,
        real_sol_reserves_lamports,
        total_supply_units,
        flag,
    )


def curve_price_sol_per_token(state: CurveState) -> Decimal:
    """SOL per token from virtual reserves (vendor ``price_from_reserves`` math).

    The ported float expression ``(vsol / 1e9) / (vtok / 1e6)`` is evaluated
    here in :class:`Decimal` at the wrapper boundary; the vendor module keeps
    its float form untouched (characterization pins).
    """
    return lamports_to_sol(
        Decimal(state.virtual_sol_reserves_lamports)
        / Decimal(state.virtual_token_reserves_units)
        * Decimal(UNITS_PER_TOKEN)
    )


def curve_progress(state: CurveState) -> Decimal:
    """Completion ratio 0..1 from real SOL against the 85 SOL bar."""
    ratio = Decimal(state.real_sol_reserves_lamports) / Decimal(COMPLETION_SOL_LAMPORTS)
    return min(Decimal(1), max(Decimal(0), ratio))


def curve_market_cap_lamports(state: CurveState) -> int:
    """Market cap in lamports: virtual SOL scaled by supply over virtual tokens."""
    return (
        state.virtual_sol_reserves_lamports * state.total_supply_units
    ) // state.virtual_token_reserves_units


class CurveProvenance(Enum):
    """Where a bonding-curve snapshot came from. Only replay provenance may admit entry."""

    VERIFIED_REPLAY = "verified_replay"
    UNVERIFIED_FIXTURE = "unverified_fixture"
    LIVE_RPC = "live_rpc"
    UNKNOWN = "unknown"


#: The curve source label a verified replay read carries (replay/sources.py).
VERIFIED_REPLAY_SOURCE: Final[str] = "fixture"


#: The curve source label every live snapshot carries (``datafeed.price.LIVE_SOURCE``).
LIVE_EVENT_SOURCE: Final[str] = "rpc"


def rpc_curve_price_allowed(*, curve_source: str, provenance: CurveProvenance) -> bool:
    """Admit an entry price from verified replay, or from reviewed live events (fail closed).

    Verified replay is admitted under the ``fixture`` label only. A live snapshot is
    admitted only when the pump event decoder reads VERIFIED with a human reviewer
    named (``pump_events.EVENT_DECODE_REVIEWED_BY``): live snapshots are built only
    from decoded trade events, never from this module's account decode.
    ``LAYOUT_STATUS`` does not widen admission. Every other provenance is refused.
    """
    if provenance is CurveProvenance.VERIFIED_REPLAY:
        return curve_source == VERIFIED_REPLAY_SOURCE
    if provenance is CurveProvenance.LIVE_RPC and curve_source == LIVE_EVENT_SOURCE:
        return pump_events.EVENT_DECODE_STATUS == "VERIFIED" and bool(
            pump_events.EVENT_DECODE_REVIEWED_BY
        )
    return False

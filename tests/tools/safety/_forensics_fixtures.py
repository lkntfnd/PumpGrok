"""Builders for jsonParsed Solana transactions carrying pump.fun events."""

from __future__ import annotations

import base64
import struct
from typing import Any

PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
SYSTEM = "11111111111111111111111111111111"
DISC = {
    "TradeEvent": bytes.fromhex("bddb7fd34ee661ee"),
    "CreateEvent": bytes.fromhex("1b72a94ddeeb6376"),
}
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"


def _b58(raw: bytes) -> str:
    n = int.from_bytes(raw, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + out


def _unb58(text: str) -> bytes:
    n = 0
    for ch in text:
        n = n * 58 + _ALPHABET.index(ch)
    body = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(text) - len(text.lstrip("1"))
    raw = b"\x00" * pad + body
    return raw.rjust(32, b"\x00")


def key(n: int) -> str:
    """Deterministic valid 32-byte base58 pubkey."""
    return _b58(bytes([n % 256]) * 31 + bytes([(n // 256) % 256 + 1]))


def _u64(v: int) -> bytes:
    return struct.pack("<Q", v)


def _i64(v: int) -> bytes:
    return struct.pack("<q", v)


def _s(v: str) -> bytes:
    raw = v.encode()
    return struct.pack("<I", len(raw)) + raw


def create_event(*, mint: str, curve: str, user: str, ts: int) -> str:
    body = (
        _s("Name")
        + _s("SYM")
        + _s("ipfs://x")
        + _unb58(mint)
        + _unb58(curve)
        + _unb58(user)
        + _unb58(user)
        + _i64(ts)
        + _u64(1_073_000_000_000_000)
        + _u64(30_000_000_000)
        + _u64(793_100_000_000_000)
        + _u64(1_000_000_000_000_000)
    )
    return base64.b64encode(DISC["CreateEvent"] + body).decode()


def trade_event(*, mint: str, user: str, ts: int, tokens: int, sol: int, buy: bool) -> str:
    zero = _unb58(key(0))
    body = (
        _unb58(mint)
        + _u64(sol)
        + _u64(tokens)
        + (b"\x01" if buy else b"\x00")
        + _unb58(user)
        + _i64(ts)
        + _u64(0) * 4
        + zero
        + _u64(0)
        + _u64(0)
        + _unb58(user)
        + _u64(0)
        + _u64(0)
        + b"\x00"
        + _u64(0)
        + _u64(0)
        + _u64(0)
        + _i64(ts)
        + _s("buy" if buy else "sell")
        + b"\x00"
    )
    return base64.b64encode(DISC["TradeEvent"] + body).decode()


def tx(
    *,
    slot: int,
    ts: int,
    transfers: list[tuple[str, str, int]] = (),  # type: ignore[assignment]
    events: list[str] = (),  # type: ignore[assignment]
    err: object = None,
) -> dict[str, Any]:
    """jsonParsed getTransaction result with system transfers and pump logs."""
    ixs = [
        {
            "program": "system",
            "programId": SYSTEM,
            "parsed": {
                "type": "transfer",
                "info": {"source": s, "destination": d, "lamports": lam},
            },
        }
        for s, d, lam in transfers
    ]
    logs = [f"Program {PUMP} invoke [1]"] + [f"Program data: {e}" for e in events]
    logs.append(f"Program {PUMP} success")
    return {
        "slot": slot,
        "blockTime": ts,
        "meta": {"err": err, "logMessages": logs, "innerInstructions": []},
        "transaction": {"message": {"instructions": ixs}, "signatures": [f"sig{slot}"]},
    }

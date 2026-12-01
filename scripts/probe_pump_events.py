#!/usr/bin/env python3
"""Read-only pump event probe: decoded trade reserves against the bonding-curve account.

For each mint traded in the newest pump transactions, the probe reads the newest
signature on the mint's bonding-curve account, the account itself, and the newest
signature again. When both signatures agree, nothing traded in between, so the
account must hold the reserves of the last trade event in that transaction. The
probe compares the four reserve fields of the decoded event with the first 49
token-first bytes of the account.

RPC methods used: ``getSignaturesForAddress``, ``getTransaction`` and
``getAccountInfo``. No key is loaded and no transaction is built.

The record (default ``var/probe/pump_events.json``) keeps every compared sample with
its raw event payload and account bytes, so a reviewer can re-check it offline.
``tests/tools/onchain/data/pump_live_trades.json`` holds samples captured with it.
The record never reads VERIFIED: setting ``EVENT_DECODE_REVIEWED_BY`` is a human step.

A trade with zero SOL reserves is a curve quoted in another token; it is counted
as ``non_sol_quote`` and not compared.

Exit codes: 0 when a record was written, 1 when any SOL sample mismatched, 2 when
the endpoint is refused before any RPC call.

Usage:
    uv run python scripts/probe_pump_events.py --mints 25
"""

from __future__ import annotations

import argparse
import base64
import hashlib
import http.client
import json
import os
import struct
import sys
import time
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

from probe_pump_accounts import (
    EXPECTED_PROGRAM_ID,
    _base58_decode,
    _credential_problem,
    redact_endpoint,
)

from pumpgrok.replay.clock import WallClock
from pumpgrok.tools.onchain.pump_events import (
    EVENT_DECODE_STATUS,
    EventDecodeError,
    TradeEvent,
    decode_program_data,
)

REPO_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_ENDPOINT = "https://api.mainnet-beta.solana.com"
DEFAULT_OUT = REPO_ROOT / "var" / "probe" / "pump_events.json"
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_P = 2**255 - 19
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_CURVE_HEAD = struct.Struct("<8sQQQQQB")
_DATA_PREFIX = "Program data: "


def _base58_encode(raw: bytes) -> str:
    number = int.from_bytes(raw, "big")
    out = ""
    while number:
        number, rem = divmod(number, 58)
        out = _ALPHABET[rem] + out
    return "1" * (len(raw) - len(raw.lstrip(b"\x00"))) + out


def _on_curve(point: bytes) -> bool:
    y = int.from_bytes(point, "little") & ((1 << 255) - 1)
    if y >= _P:
        return False
    x2 = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    return x2 == 0 or pow(x2, (_P - 1) // 2, _P) == 1


def bonding_curve_address(mint: str) -> str:
    """The pump PDA for seeds ``["bonding-curve", mint]``."""
    program = _base58_decode(EXPECTED_PROGRAM_ID)
    for bump in range(255, -1, -1):
        digest = hashlib.sha256(
            b"bonding-curve"
            + _base58_decode(mint)
            + bytes([bump])
            + program
            + b"ProgramDerivedAddress"
        ).digest()
        if not _on_curve(digest):
            return _base58_encode(digest)
    raise ValueError(f"no bonding-curve address for {mint}")


class RpcError(RuntimeError):
    """A read failed after every retry. The message never carries the endpoint."""


class Rpc:
    """Keyless JSON-RPC client limited to the three read methods this probe needs."""

    _METHODS = frozenset({"getSignaturesForAddress", "getTransaction", "getAccountInfo"})

    def __init__(self, endpoint: str, timeout: float = 20.0, tries: int = 5) -> None:
        if urlsplit(endpoint).scheme != "https":
            raise ValueError("the probe reads only an https endpoint")
        self._endpoint = endpoint
        self._timeout = timeout
        self._tries = tries

    def __call__(self, method: str, params: list[Any]) -> Any:
        if method not in self._METHODS:
            raise ValueError(f"method {method} is not allowed")
        body = json.dumps({"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
        for attempt in range(self._tries):
            request = urllib.request.Request(  # noqa: S310 - https scheme checked above
                self._endpoint, body.encode(), {"Content-Type": "application/json"}
            )
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as reply:  # noqa: S310
                    out = json.load(reply)
            except (OSError, http.client.HTTPException, ValueError) as exc:
                if attempt == self._tries - 1:
                    raise RpcError(f"{method}: {type(exc).__name__}") from None
                time.sleep(1.5 * (attempt + 1))
                continue
            if "error" in out:
                if attempt == self._tries - 1:
                    raise RpcError(f"{method}: {out['error'].get('message', 'rpc error')}")
                time.sleep(1.5 * (attempt + 1))
                continue
            return out["result"]
        return None


_TX = {"maxSupportedTransactionVersion": 1, "encoding": "json", "commitment": "confirmed"}


def last_trades(tx: dict[str, Any] | None) -> dict[str, tuple[TradeEvent, str]]:
    """The last pump trade event per mint in one transaction, with its base64 payload."""
    if not tx:
        return {}
    stack: list[str] = []
    last: dict[str, tuple[TradeEvent, str]] = {}
    for line in tx["meta"].get("logMessages") or []:
        if " invoke [" in line:
            stack.append(line.split()[1])
        elif line.endswith(" success") or " failed" in line:
            if stack:
                stack.pop()
        elif line.startswith(_DATA_PREFIX) and stack and stack[-1] == EXPECTED_PROGRAM_ID:
            payload = line[len(_DATA_PREFIX) :]
            try:
                event = decode_program_data(payload)
            except EventDecodeError:
                continue
            if isinstance(event, TradeEvent):
                last[event.mint] = (event, payload)
    return last


def sample_mint(rpc: Rpc, mint: str) -> dict[str, Any]:
    curve = bonding_curve_address(mint)
    before = rpc("getSignaturesForAddress", [curve, {"limit": 1, "commitment": "confirmed"}])
    account = rpc("getAccountInfo", [curve, {"encoding": "base64", "commitment": "confirmed"}])
    after = rpc("getSignaturesForAddress", [curve, {"limit": 1, "commitment": "confirmed"}])
    if not before or not after or before[0]["signature"] != after[0]["signature"]:
        return {"mint": mint, "status": "raced"}
    if not account or not account.get("value"):
        return {"mint": mint, "status": "no_account"}
    found = last_trades(rpc("getTransaction", [before[0]["signature"], _TX])).get(mint)
    if found is None:
        return {"mint": mint, "status": "no_trade_in_newest"}
    event, payload = found
    raw = base64.b64decode(account["value"]["data"][0])
    disc, vtok, vsol, rtok, rsol, _supply, _complete = _CURVE_HEAD.unpack_from(raw)
    if event.virtual_sol_reserves == 0:
        return {"mint": mint, "status": "non_sol_quote"}
    on_chain = {"vtok": vtok, "vsol": vsol, "rtok": rtok, "rsol": rsol}
    decoded = {
        "vtok": event.virtual_token_reserves,
        "vsol": event.virtual_sol_reserves,
        "rtok": event.real_token_reserves,
        "rsol": event.real_sol_reserves,
    }
    return {
        "mint": mint,
        "status": "match" if on_chain == decoded else "mismatch",
        "signature": before[0]["signature"],
        "curve_account": curve,
        "account_owner": account["value"]["owner"],
        "account_size": len(raw),
        "account_discriminator": disc.hex(),
        "account_b64": account["value"]["data"][0],
        "event_payload_b64": payload,
        "mayhem_mode": event.mayhem_mode,
        "on_chain": on_chain,
        "decoded": decoded,
    }


def collect_mints(rpc: Rpc, want: int) -> list[str]:
    newest = rpc("getSignaturesForAddress", [EXPECTED_PROGRAM_ID, {"limit": 200}]) or []
    mints: list[str] = []
    for row in newest:
        if len(mints) >= want:
            break
        if row.get("err") is not None:
            continue
        try:
            tx = rpc("getTransaction", [row["signature"], _TX])
        except RpcError:
            continue
        for mint in last_trades(tx):
            if mint not in mints:
                mints.append(mint)
    return mints[:want]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Read-only pump event vs account probe.")
    parser.add_argument("--endpoint", default=os.environ.get("RPC_ENDPOINT", DEFAULT_ENDPOINT))
    parser.add_argument("--mints", type=int, default=25)
    parser.add_argument("--out", type=Path, default=DEFAULT_OUT)
    args = parser.parse_args(argv)
    problem = _credential_problem(args.endpoint)
    if problem is not None:
        print(f"refused: {problem}; URL not echoed", file=sys.stderr)
        return 2
    try:
        rpc = Rpc(args.endpoint)
    except ValueError as exc:
        print(f"refused: {exc}; URL not echoed", file=sys.stderr)
        return 2
    samples: list[dict[str, Any]] = []
    for mint in collect_mints(rpc, args.mints):
        try:
            samples.append(sample_mint(rpc, mint))
        except RpcError as exc:
            samples.append({"mint": mint, "status": "rpc_error", "error": str(exc)})
    counts: dict[str, int] = {}
    for sample in samples:
        counts[sample["status"]] = counts.get(sample["status"], 0) + 1
    record = {
        "probed_at": WallClock().utc_iso(),
        "endpoint": redact_endpoint(args.endpoint),
        "event_decode_status": EVENT_DECODE_STATUS,
        "status": "decoded_pending_review" if counts.get("match") else "ASSUMED",
        "counts": counts,
        "samples": samples,
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    print(f"counts={counts} record={args.out}")
    return 1 if counts.get("mismatch") else 0


if __name__ == "__main__":
    sys.exit(main())

"""Read a pump bonding-curve account over HTTP RPC for a held position's price.

The live desk prices from decoded trade events. A socket reconnect fences every stored
price until that mint trades again, and a dumped token may never trade again, so its
exit rules would go blind. :class:`CurveAccountReader` reads the curve account
directly; :func:`bonding_curve_address` derives the account from the mint when the
desk does not know it (a position reseeded after a restart).
"""

from __future__ import annotations

import hashlib
import logging
from typing import Final

from pumpgrok.core.errors import DataStale
from pumpgrok.datafeed.logs import PUMP_PROGRAM_ID
from pumpgrok.tools.onchain.curve_layout import (
    CurveDecodeError,
    CurveState,
    decode_curve_account_base64,
)
from pumpgrok.tools.onchain.rpc import RpcClient, RpcError

log = logging.getLogger(__name__)

_ALPHABET: Final[str] = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_P: Final[int] = 2**255 - 19
_D: Final[int] = (-121665 * pow(121666, _P - 2, _P)) % _P


def _b58decode(text: str) -> bytes:
    number = 0
    for char in text:
        number = number * 58 + _ALPHABET.index(char)
    body = number.to_bytes((number.bit_length() + 7) // 8, "big") if number else b""
    return b"\x00" * (len(text) - len(text.lstrip("1"))) + body


def _b58encode(raw: bytes) -> str:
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
    """The pump program address for seeds ``["bonding-curve", mint]``."""
    program = _b58decode(PUMP_PROGRAM_ID)
    seed = _b58decode(mint)
    if len(seed) != 32:
        raise ValueError("mint must decode to 32 bytes")
    for bump in range(255, -1, -1):
        digest = hashlib.sha256(
            b"bonding-curve" + seed + bytes([bump]) + program + b"ProgramDerivedAddress"
        ).digest()
        if not _on_curve(digest):
            return _b58encode(digest)
    raise ValueError(f"no bonding-curve address for {mint}")


class CurveAccountReader:
    """``getAccountInfo`` on one curve account; any failure reads as ``None``."""

    def __init__(self, rpc: RpcClient) -> None:
        self._rpc = rpc

    async def read(self, curve_account: str) -> CurveState | None:
        try:
            result = await self._rpc.call(
                "getAccountInfo", [curve_account, {"encoding": "base64", "commitment": "confirmed"}]
            )
        except (RpcError, DataStale) as exc:
            log.warning("curve account read failed for %s: %s", curve_account[:8], exc)
            return None
        if not isinstance(result, dict) or not isinstance(result.get("value"), dict):
            return None
        try:
            return decode_curve_account_base64(result["value"].get("data"))
        except CurveDecodeError as exc:
            log.warning("curve account %s not decoded: %s", curve_account[:8], exc)
            return None


__all__ = ["CurveAccountReader", "bonding_curve_address"]

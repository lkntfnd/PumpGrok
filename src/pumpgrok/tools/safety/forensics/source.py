"""Chain reads for forensics. Standard Solana RPC only, so it works on any free endpoint.

Every read degrades to ``None`` or an incomplete marker instead of raising: a missing
read becomes BLIND evidence, never a silent pass.
"""

from __future__ import annotations

import asyncio
from collections.abc import Sequence
from typing import Protocol

from pumpgrok.core.errors import DataStale
from pumpgrok.tools.onchain.curve_layout import CurveDecodeError, decode_curve_account_base64
from pumpgrok.tools.onchain.rpc import RpcClient, RpcError
from pumpgrok.tools.safety.forensics.extract import TxView, first_funder, view_transaction
from pumpgrok.tools.safety.forensics.model import FundingHop

_READ_ERRORS = (RpcError, DataStale)
_TX_CONFIG = {
    "encoding": "jsonParsed",
    "maxSupportedTransactionVersion": 0,
    "commitment": "confirmed",
}


class HistorySource(Protocol):
    async def signatures(self, address: str, *, max_items: int) -> tuple[list[str], bool]: ...
    async def views(self, signatures: Sequence[str]) -> list[TxView]: ...
    async def funding(self, wallet: str) -> FundingHop: ...
    async def curve_complete(self, curve: str) -> bool | None: ...
    async def token_balance(self, owner: str, mint: str) -> int | None: ...


class StandardRpcSource:
    """``getSignaturesForAddress`` + ``getTransaction`` + account reads over one RpcClient."""

    def __init__(
        self,
        rpc: RpcClient,
        *,
        page_size: int = 1000,
        funding_scan: int = 3000,
        funding_take: int = 3,
        concurrency: int = 4,
    ) -> None:
        self._rpc = rpc
        self._page = max(1, min(page_size, 1000))
        self._funding_scan = funding_scan
        self._funding_take = funding_take
        self._gate = asyncio.Semaphore(max(1, concurrency))
        self._funding_cache: dict[str, FundingHop] = {}

    # # History

    async def signatures(self, address: str, *, max_items: int) -> tuple[list[str], bool]:
        """Newest-first signatures; ``complete`` when the oldest one was reached."""
        found: list[str] = []
        before: str | None = None
        while len(found) < max_items:
            cfg: dict[str, object] = {"limit": self._page}
            if before:
                cfg["before"] = before
            try:
                page = await self._rpc.call("getSignaturesForAddress", [address, cfg])
            except _READ_ERRORS:
                return found, False
            sigs = [
                e["signature"]
                for e in page or []
                if isinstance(e, dict) and isinstance(e.get("signature"), str)
            ]
            found.extend(sigs)
            if len(sigs) < self._page:
                return found[:max_items], len(found) <= max_items
            before = sigs[-1]
        return found[:max_items], False

    async def _view(self, signature: str) -> TxView | None:
        async with self._gate:
            try:
                raw = await self._rpc.call("getTransaction", [signature, _TX_CONFIG])
            except _READ_ERRORS:
                return None
        return view_transaction(signature, raw)

    async def views(self, signatures: Sequence[str]) -> list[TxView]:
        got = await asyncio.gather(*(self._view(s) for s in signatures))
        return [v for v in got if v is not None]

    # # Funding

    async def funding(self, wallet: str) -> FundingHop:
        if wallet in self._funding_cache:
            return self._funding_cache[wallet]
        sigs, complete = await self.signatures(wallet, max_items=self._funding_scan)
        if not complete or not sigs:
            hop = FundingHop(wallet, None, None, complete=False)
        else:
            oldest = list(reversed(sigs))[: self._funding_take]
            views = sorted(
                await self.views(oldest), key=lambda v: (v.slot, oldest.index(v.signature))
            )
            hop = first_funder(wallet, views, complete=True)
        self._funding_cache[wallet] = hop
        return hop

    # # Accounts

    async def curve_complete(self, curve: str) -> bool | None:
        try:
            res = await self._rpc.call("getAccountInfo", [curve, {"encoding": "base64"}])
        except _READ_ERRORS:
            return None
        value = res.get("value") if isinstance(res, dict) else None
        if not isinstance(value, dict):
            return None
        try:
            return decode_curve_account_base64(value.get("data")).complete
        except CurveDecodeError:
            return None

    async def token_balance(self, owner: str, mint: str) -> int | None:
        try:
            res = await self._rpc.call(
                "getTokenAccountsByOwner", [owner, {"mint": mint}, {"encoding": "jsonParsed"}]
            )
        except _READ_ERRORS:
            return None
        accounts = res.get("value") if isinstance(res, dict) else None
        if not isinstance(accounts, list):
            return None
        total = 0
        for acc in accounts:
            try:
                total += int(acc["account"]["data"]["parsed"]["info"]["tokenAmount"]["amount"])
            except (KeyError, TypeError, ValueError):
                return None
        return total

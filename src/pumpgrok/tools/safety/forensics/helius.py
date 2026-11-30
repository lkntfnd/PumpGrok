"""Helius wiring. Free plan: standard RPC on the Helius URL. Paid plan: Wallet API funded-by.

Funded-by needs a paid Helius plan (free keys get 403). It returns the funder's name and
type, so exchange hot wallets are labelled instead of guessed. Any non-200 other than 404
falls back to the standard RPC scan. Errors never carry the URL, headers or key.
"""

from __future__ import annotations

import random
from collections.abc import Sequence
from pathlib import Path

import httpx
from pydantic import SecretStr

from pumpgrok.replay.clock import Clock
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.analytics import SnapshotLog
from pumpgrok.tools.safety.forensics.book import FlaggedBook
from pumpgrok.tools.safety.forensics.model import FundingHop
from pumpgrok.tools.safety.forensics.options import ForensicsOptions
from pumpgrok.tools.safety.forensics.rules import ForensicsThresholds
from pumpgrok.tools.safety.forensics.runner import ForensicsRunner
from pumpgrok.tools.safety.forensics.source import LruCache, StandardRpcSource


def helius_rpc_endpoint(settings: ForensicsOptions) -> str | None:
    """Keyed Helius RPC URL, built in memory; ``None`` without a key."""
    key = settings.helius_api_key.get_secret_value()
    if not key:
        return None
    return f"{settings.helius_rpc_url.rstrip('/')}/?api-key={key}"


class HeliusPaidSource(StandardRpcSource):
    """Standard RPC reads plus the Wallet API funding lookup."""

    def __init__(
        self,
        rpc: RpcClient,
        client: httpx.AsyncClient,
        *,
        api_url: str,
        api_key: SecretStr,
        timeout_s: float = 15.0,
    ) -> None:
        super().__init__(rpc)
        self._client = client
        self._api_url = api_url.rstrip("/")
        self._api_key = api_key
        self._timeout_s = timeout_s
        self._paid_cache: LruCache[FundingHop] = LruCache(5000)

    async def funding(self, wallet: str) -> FundingHop:
        if wallet in self._paid_cache:
            return self._paid_cache[wallet]
        hop = await self._funded_by(wallet)
        if hop is None:
            hop = await super().funding(wallet)
        if hop.complete:
            self._paid_cache.put(wallet, hop)
        return hop

    async def _funded_by(self, wallet: str) -> FundingHop | None:
        try:
            resp = await self._client.get(
                f"{self._api_url}/v1/wallet/{wallet}/funded-by",
                headers={"X-Api-Key": self._api_key.get_secret_value()},
                timeout=self._timeout_s,
            )
        except httpx.HTTPError:
            return None
        if resp.status_code == 404:
            return FundingHop(wallet, None, None, complete=True)
        if resp.status_code != 200:
            return None
        try:
            body = resp.json()
            return FundingHop(
                wallet=wallet,
                funder=str(body["funder"]),
                funded_at=int(body["timestamp"]),
                complete=True,
                lamports=int(body["amountRaw"]),
                funder_label=body.get("funderName"),
                funder_type=body.get("funderType"),
            )
        except (ValueError, KeyError, TypeError):
            return None


def build_source(
    settings: ForensicsOptions, rpc: RpcClient, client: httpx.AsyncClient
) -> StandardRpcSource:
    """Paid source only when a key is set and the plan says paid."""
    if settings.helius_plan == "paid" and settings.helius_api_key.get_secret_value():
        return HeliusPaidSource(
            rpc, client, api_url=settings.helius_api_url, api_key=settings.helius_api_key
        )
    return StandardRpcSource(rpc)


def build_forensics_runner(
    settings: ForensicsOptions,
    *,
    fallback_endpoints: Sequence[str],
    fallback_key: SecretStr | None,
    client: httpx.AsyncClient,
    clock: Clock,
    rng: random.Random,
) -> ForensicsRunner | None:
    """Runner on Helius when keyed, else on the desk RPC list; ``None`` when disabled."""
    if not settings.enabled:
        return None
    helius = helius_rpc_endpoint(settings)
    rpc = (
        RpcClient([helius], client, clock, rng)
        if helius
        else RpcClient(list(fallback_endpoints), client, clock, rng, api_key=fallback_key)
    )
    thresholds = ForensicsThresholds(
        pass_score=settings.pass_score, bundle_share=settings.bundle_share
    )
    return ForensicsRunner(
        source=build_source(settings, rpc, client),
        clock=clock,
        book=FlaggedBook(Path(settings.flagged_path)),
        snapshots=SnapshotLog(Path(settings.snapshot_path)),
        thresholds=thresholds,
        timeout_s=settings.timeout_s,
    )

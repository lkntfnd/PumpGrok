"""Helius wiring: settings, key redaction, paid funded-by source (MockTransport only)."""

from __future__ import annotations

import json
import random

import httpx
import pytest
from _forensics_fixtures import key, tx
from pydantic import SecretStr, ValidationError

from pumpgrok.config.sections.core import ConfigError
from pumpgrok.config.sections.forensics import ForensicsSettings
from pumpgrok.config.settings import Settings
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.helius import (
    HeliusPaidSource,
    build_forensics_runner,
    build_source,
    helius_rpc_endpoint,
)
from pumpgrok.tools.safety.forensics.source import StandardRpcSource

T0 = 1_780_000_000
KEY = "hk-SECRET-123"
WALLET, FUNDER = key(1), key(2)


# # Settings


def test_settings_defaults_are_free_and_keyless() -> None:
    s = ForensicsSettings()
    assert s.enabled is False
    assert s.helius_plan == "free"
    assert s.helius_api_key.get_secret_value() == ""
    assert KEY not in repr(ForensicsSettings(helius_api_key=SecretStr(KEY)))


def test_settings_refuse_plain_http() -> None:
    with pytest.raises(ValidationError):
        ForensicsSettings(helius_rpc_url="http://mainnet.helius-rpc.com")


def test_settings_refuse_key_bearing_url_without_echoing_it() -> None:
    with pytest.raises(ConfigError) as caught:
        ForensicsSettings(helius_api_url="https://api.helius.xyz/?api-key=abc123")
    assert "abc123" not in str(caught.value)


def test_settings_load_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Test placeholder key, not a credential
    env_name = "PUMPGROK_FORENSICS__HELIUS_API_KEY"  # pragma: allowlist secret
    monkeypatch.setenv(env_name, KEY)  # pragma: allowlist secret
    monkeypatch.setenv("PUMPGROK_FORENSICS__HELIUS_PLAN", "paid")
    s = Settings()
    assert s.forensics.helius_api_key.get_secret_value() == KEY
    assert s.forensics.helius_plan == "paid"


def test_rpc_endpoint_composed_in_memory_only() -> None:
    assert helius_rpc_endpoint(ForensicsSettings()) is None
    url = helius_rpc_endpoint(ForensicsSettings(helius_api_key=SecretStr(KEY)))
    assert url == f"https://mainnet.helius-rpc.com/?api-key={KEY}"


# # Paid source


def _client(handler: object) -> httpx.AsyncClient:
    return httpx.AsyncClient(transport=httpx.MockTransport(handler))  # type: ignore[arg-type]


def _rpc(handler: object) -> RpcClient:
    return RpcClient(
        ["https://rpc.example.invalid"],
        _client(handler),
        FixtureClock(start=T0),
        rng=random.Random(1),
    )


def _no_rpc(_r: httpx.Request) -> httpx.Response:
    raise AssertionError("standard RPC must not be called")


async def test_paid_funding_uses_wallet_api_with_header_and_labels() -> None:
    seen: list[httpx.Request] = []

    def api(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "funder": FUNDER,
                "funderName": "Binance 8",
                "funderType": "exchange",
                "mint": "So11111111111111111111111111111111111111112",
                "symbol": "SOL",
                "amount": 2.5,
                "amountRaw": "2500000000",
                "decimals": 9,
                "signature": "s",
                "timestamp": T0 - 100,
                "date": "2026-01-01T00:00:00Z",
                "slot": 1,
                "explorerUrl": "https://orbmarkets.io/tx/s",
            },
        )

    src = HeliusPaidSource(
        _rpc(_no_rpc), _client(api), api_url="https://api.helius.xyz", api_key=SecretStr(KEY)
    )
    hop = await src.funding(WALLET)
    assert (hop.funder, hop.funder_type, hop.funder_label) == (FUNDER, "exchange", "Binance 8")
    assert hop.funded_at == T0 - 100 and hop.lamports == 2_500_000_000 and hop.complete
    assert seen[0].headers["X-Api-Key"] == KEY
    assert KEY not in str(seen[0].url)
    assert str(seen[0].url) == f"https://api.helius.xyz/v1/wallet/{WALLET}/funded-by"
    await src.funding(WALLET)
    assert len(seen) == 1  # funding never changes: cached


async def test_paid_funding_404_means_never_funded() -> None:
    src = HeliusPaidSource(
        _rpc(_no_rpc),
        _client(lambda _r: httpx.Response(404, json={"error": "x"})),
        api_url="https://api.helius.xyz",
        api_key=SecretStr(KEY),
    )
    hop = await src.funding(WALLET)
    assert hop.funder is None and hop.complete


async def test_paid_funding_403_falls_back_to_rpc_scan() -> None:
    def rpc(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "getSignaturesForAddress":
            result: object = [{"signature": "s1", "slot": 1, "blockTime": T0}]
        else:
            result = tx(slot=1, ts=T0, transfers=[(FUNDER, WALLET, 9)])
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": result})

    src = HeliusPaidSource(
        _rpc(rpc),
        _client(lambda _r: httpx.Response(403)),
        api_url="https://api.helius.xyz",
        api_key=SecretStr(KEY),
    )
    hop = await src.funding(WALLET)
    assert hop.funder == FUNDER and hop.funder_type is None


async def test_paid_funding_transport_error_never_leaks_key() -> None:
    def boom(_r: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError(f"failed https://api.helius.xyz?api-key={KEY}")

    def rpc(_r: httpx.Request) -> httpx.Response:
        return httpx.Response(400)

    src = HeliusPaidSource(
        _rpc(rpc), _client(boom), api_url="https://api.helius.xyz", api_key=SecretStr(KEY)
    )
    hop = await src.funding(WALLET)
    assert hop.funder is None and not hop.complete


# # Factory


def test_build_source_picks_plan() -> None:
    client = _client(_no_rpc)
    rpc = _rpc(_no_rpc)
    free = build_source(ForensicsSettings(helius_api_key=SecretStr(KEY)), rpc, client)
    paid = build_source(
        ForensicsSettings(helius_api_key=SecretStr(KEY), helius_plan="paid"), rpc, client
    )
    no_key = build_source(ForensicsSettings(helius_plan="paid"), rpc, client)
    assert type(free) is StandardRpcSource
    assert isinstance(paid, HeliusPaidSource)
    assert type(no_key) is StandardRpcSource


# # Composition


def _build(settings: ForensicsSettings, client: httpx.AsyncClient) -> object:
    return build_forensics_runner(
        settings,
        fallback_endpoints=["https://rpc.example.invalid"],
        fallback_key=None,
        client=client,
        clock=FixtureClock(start=T0),
        rng=random.Random(1),
    )


def test_runner_disabled_by_default() -> None:
    assert _build(ForensicsSettings(), _client(_no_rpc)) is None


async def test_runner_uses_helius_endpoint_when_keyed(tmp_path: object) -> None:
    hosts: list[str] = []

    def capture(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": []})

    flagged = f"{tmp_path}/f.json"
    keyed = ForensicsSettings(enabled=True, helius_api_key=SecretStr(KEY), flagged_path=flagged)
    runner = _build(keyed, _client(capture))
    assert runner is not None
    await runner.run(key(5), key(6))  # type: ignore[attr-defined]
    assert hosts and set(hosts) == {"mainnet.helius-rpc.com"}

    hosts.clear()
    runner = _build(ForensicsSettings(enabled=True, flagged_path=flagged), _client(capture))
    assert runner is not None
    await runner.run(key(5), key(6))  # type: ignore[attr-defined]
    assert set(hosts) == {"rpc.example.invalid"}

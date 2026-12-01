"""Curve account reads for held positions: address derivation, decode, failure, URL."""

from __future__ import annotations

import asyncio
import json
import random
from pathlib import Path
from typing import Any

import httpx
import pytest

from pumpgrok.datafeed.curve_account import CurveAccountReader, bonding_curve_address
from pumpgrok.datafeed.live_serve import http_url
from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.onchain.rpc import RpcClient

CAPTURE = json.loads(
    (
        Path(__file__).resolve().parents[1] / "tools" / "onchain" / "data" / "pump_live_trades.json"
    ).read_text("utf-8")
)


def _reader(reply: Any, status: int = 200) -> CurveAccountReader:
    def handle(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        assert body["method"] == "getAccountInfo"
        return httpx.Response(status, json={"jsonrpc": "2.0", "id": body["id"], "result": reply})

    client = httpx.AsyncClient(transport=httpx.MockTransport(handle))
    rpc = RpcClient(
        ["https://rpc.example.invalid"],
        client,
        FixtureClock(start=1_000.0),
        rng=random.Random(1),
        max_attempts_per_endpoint=1,
    )
    return CurveAccountReader(rpc)


def _account(b64: str) -> dict[str, Any]:
    return {
        "value": {"data": [b64, "base64"], "owner": "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"}
    }


@pytest.mark.parametrize("sample", CAPTURE["matches"], ids=lambda s: s["mint"][:8])
def test_the_curve_address_derives_from_the_mint(sample: dict[str, Any]) -> None:
    assert bonding_curve_address(sample["mint"]) == sample["curve_account"]


def test_a_sol_curve_account_reads_its_reserves() -> None:
    sample = CAPTURE["matches"][0]
    state = asyncio.run(_reader(_account(sample["account_b64"])).read(sample["curve_account"]))
    assert state is not None
    assert state.virtual_sol_reserves_lamports > state.real_sol_reserves_lamports


def test_a_curve_quoted_in_another_token_reads_as_none() -> None:
    sample = CAPTURE["non_sol_accounts"][0]
    reader = _reader(_account(sample["account_b64"]))
    assert asyncio.run(reader.read(sample["curve_account"])) is None


@pytest.mark.parametrize("reply", [{"value": None}, None, {"value": {"data": "x"}}])
def test_a_missing_or_malformed_account_reads_as_none(reply: Any) -> None:
    assert asyncio.run(_reader(reply).read("acct")) is None


def test_an_rpc_failure_reads_as_none() -> None:
    assert asyncio.run(_reader(None, status=500).read("acct")) is None


def test_http_url_maps_websocket_schemes() -> None:
    assert http_url("wss://api.mainnet-beta.solana.com") == "https://api.mainnet-beta.solana.com"
    assert http_url("ws://127.0.0.1:8900/") == "http://127.0.0.1:8900/"
    with pytest.raises(ValueError):
        http_url("https://api.mainnet-beta.solana.com")

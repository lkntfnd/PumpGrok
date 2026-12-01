"""StandardRpcSource + gather_evidence over a fake chain (MockTransport only)."""

from __future__ import annotations

import base64
import json
import random
from typing import Any

import httpx
from _forensics_fixtures import create_event, key, trade_event, tx

from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.onchain.curve_layout import encode_curve_fixture
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.analyzer import ScanLimits, gather_evidence
from pumpgrok.tools.safety.forensics.model import PUMP_SUPPLY_UNITS
from pumpgrok.tools.safety.forensics.rules import evaluate
from pumpgrok.tools.safety.forensics.source import StandardRpcSource

T0 = 1_780_000_000
PCT = PUMP_SUPPLY_UNITS // 100
DEV, FUNDER, GRAND = key(1), key(2), key(3)
MINT, CURVE = key(10), key(11)
OLD_MINT, OLD_CURVE = key(12), key(13)
BUNDLER, B1, B2, ORGANIC, ORGANIC_FUNDER = key(20), key(21), key(22), key(23), key(24)


class Chain:
    """Address -> newest-first signatures; signature -> jsonParsed tx; plus accounts."""

    def __init__(self) -> None:
        self.sigs: dict[str, list[str]] = {}
        self.txs: dict[str, dict[str, Any]] = {}
        self.curves: dict[str, bool] = {}
        self.balances: dict[tuple[str, str], int] = {}
        self.calls: list[str] = []

    def add(self, addresses: list[str], raw: dict[str, Any]) -> None:
        sig = f"sig-{len(self.txs)}"
        self.txs[sig] = raw
        for a in addresses:
            self.sigs.setdefault(a, []).insert(0, sig)

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        method, params = body["method"], body["params"]
        self.calls.append(method)
        result: Any
        if method == "getSignaturesForAddress":
            all_sigs = self.sigs.get(params[0], [])
            cfg = params[1]
            start = all_sigs.index(cfg["before"]) + 1 if cfg.get("before") else 0
            page = all_sigs[start : start + cfg["limit"]]
            result = [
                {"signature": s, "slot": self.txs[s]["slot"], "blockTime": self.txs[s]["blockTime"]}
                for s in page
            ]
        elif method == "getTransaction":
            result = self.txs.get(params[0])
        elif method == "getAccountInfo":
            done = self.curves.get(params[0])
            if done is None:
                result = {"value": None}
            else:
                raw = encode_curve_fixture(
                    virtual_sol_reserves_lamports=1,
                    virtual_token_reserves_units=1,
                    real_sol_reserves_lamports=1,
                    real_token_reserves_units=1,
                    total_supply_units=PUMP_SUPPLY_UNITS,
                    complete=done,
                )
                result = {"value": {"data": [base64.b64encode(raw).decode(), "base64"]}}
        elif method == "getTokenAccountsByOwner":
            amount = self.balances.get((params[0], params[1]["mint"]), 0)
            result = {
                "value": [
                    {
                        "account": {
                            "data": {"parsed": {"info": {"tokenAmount": {"amount": str(amount)}}}}
                        }
                    }
                ]
            }
        else:
            return httpx.Response(400)
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": body["id"], "result": result})


def _rpc(chain: Chain) -> RpcClient:
    client = httpx.AsyncClient(transport=httpx.MockTransport(chain.handle))
    return RpcClient(
        ["https://rpc.example.invalid"], client, FixtureClock(start=T0), rng=random.Random(1)
    )


def _rug_world() -> Chain:
    c = Chain()
    # Funding chain: GRAND -> FUNDER -> DEV
    c.add([GRAND, FUNDER], tx(slot=1, ts=T0 - 500 * 86_400, transfers=[(GRAND, FUNDER, 10**10)]))
    c.add([FUNDER, DEV], tx(slot=2, ts=T0 - 90 * 86_400, transfers=[(FUNDER, DEV, 5 * 10**9)]))
    # Old launch: dev bought 10% and dumped 95% within 10 minutes
    t_old = T0 - 20 * 86_400
    c.add(
        [DEV, OLD_CURVE],
        tx(
            slot=10,
            ts=t_old,
            events=[
                create_event(mint=OLD_MINT, curve=OLD_CURVE, user=DEV, ts=t_old),
                trade_event(mint=OLD_MINT, user=DEV, ts=t_old, tokens=10 * PCT, sol=1, buy=True),
            ],
        ),
    )
    c.add(
        [DEV, OLD_CURVE],
        tx(
            slot=11,
            ts=t_old + 600,
            events=[
                trade_event(
                    mint=OLD_MINT, user=DEV, ts=t_old + 600, tokens=95 * PCT // 10, sol=1, buy=False
                ),
            ],
        ),
    )
    c.curves[OLD_CURVE] = False
    # Current launch with a bundle: BUNDLER funds B1, B2 minutes before
    c.add([BUNDLER, B1], tx(slot=99, ts=T0 - 300, transfers=[(BUNDLER, B1, 10**9)]))
    c.add([BUNDLER, B2], tx(slot=99, ts=T0 - 300, transfers=[(BUNDLER, B2, 10**9)]))
    c.add(
        [ORGANIC_FUNDER, ORGANIC],
        tx(slot=5, ts=T0 - 200 * 86_400, transfers=[(ORGANIC_FUNDER, ORGANIC, 10**9)]),
    )
    c.add(
        [DEV, CURVE],
        tx(
            slot=100,
            ts=T0,
            events=[
                create_event(mint=MINT, curve=CURVE, user=DEV, ts=T0),
                trade_event(mint=MINT, user=DEV, ts=T0, tokens=3 * PCT, sol=1, buy=True),
            ],
        ),
    )
    for buyer, slot in ((B1, 100), (B2, 101), (ORGANIC, 101)):
        c.add(
            [buyer, CURVE],
            tx(
                slot=slot,
                ts=T0 + 1,
                events=[
                    trade_event(mint=MINT, user=buyer, ts=T0 + 1, tokens=6 * PCT, sol=1, buy=True),
                ],
            ),
        )
    c.balances.update(
        {(DEV, MINT): 3 * PCT, (B1, MINT): 6 * PCT, (B2, MINT): 6 * PCT, (ORGANIC, MINT): 6 * PCT}
    )
    return c


async def test_gather_evidence_rebuilds_history_funding_and_bundle() -> None:
    chain = _rug_world()
    ev = await gather_evidence(MINT, DEV, StandardRpcSource(_rpc(chain)), now=T0 + 60)

    assert ev.history_complete
    assert ev.current is not None and ev.current.dev_acquired_units == 3 * PCT
    assert [r.mint for r in ev.prior_launches] == [OLD_MINT]
    assert ev.prior_launches[0].graduated is False
    assert ev.prior_launches[0].dev_sold_fast_units == 95 * PCT // 10
    assert [(h.wallet, h.funder) for h in ev.funding_chain] == [(DEV, FUNDER), (FUNDER, GRAND)]
    assert {b.wallet: b.funder for b in ev.early_buyers} == {
        B1: BUNDLER,
        B2: BUNDLER,
        ORGANIC: ORGANIC_FUNDER,
    }
    assert ev.dev_held_units == 3 * PCT

    report = evaluate(ev, flagged=frozenset())
    codes = {f.code for f in report.findings}
    assert report.verdict == "KILL"
    assert {"PRIOR_DUMP", "BUNDLED_LAUNCH"} <= codes
    assert set(report.linked_wallets) == {B1, B2}


async def test_scan_cap_marks_history_incomplete() -> None:
    chain = _rug_world()
    for i in range(30):
        chain.add([DEV], tx(slot=200 + i, ts=T0 + i, transfers=[(DEV, key(90), 1)]))
    ev = await gather_evidence(
        MINT,
        DEV,
        StandardRpcSource(_rpc(chain), page_size=10),
        now=T0 + 60,
        limits=ScanLimits(creator_signatures=20),
    )
    assert not ev.history_complete
    assert evaluate(ev, flagged=frozenset()).verdict in {"BLIND", "KILL"}


async def test_unknown_mint_creator_mismatch_yields_no_current() -> None:
    chain = _rug_world()
    ev = await gather_evidence(MINT, ORGANIC, StandardRpcSource(_rpc(chain)), now=T0 + 60)
    assert ev.current is None
    assert ev.early_buyers == ()
    assert any("bonding curve" in n for n in ev.notes)


async def test_funding_scan_cap_returns_incomplete_hop() -> None:
    chain = _rug_world()
    for i in range(25):
        chain.add([FUNDER], tx(slot=300 + i, ts=T0 + i, transfers=[(FUNDER, key(91), 1)]))
    source = StandardRpcSource(_rpc(chain), page_size=10, funding_scan=20)
    hop = await source.funding(FUNDER)
    assert hop.funder is None and not hop.complete


async def test_rpc_failure_degrades_to_none_not_crash() -> None:
    def broken(_request: httpx.Request) -> httpx.Response:
        return httpx.Response(400)

    client = httpx.AsyncClient(transport=httpx.MockTransport(broken))
    rpc = RpcClient(
        ["https://rpc.example.invalid"], client, FixtureClock(start=T0), rng=random.Random(1)
    )
    source = StandardRpcSource(rpc)
    assert await source.curve_complete(CURVE) is None
    assert await source.token_balance(DEV, MINT) is None


# # Upgrades: error caching, busy funders, bounded caches


async def test_failed_funding_read_is_not_cached() -> None:
    chain = _rug_world()
    calls = {"n": 0}
    good = chain.handle

    def flaky(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(400) if calls["n"] == 1 else good(request)

    client = httpx.AsyncClient(transport=httpx.MockTransport(flaky))
    rpc = RpcClient(
        ["https://rpc.example.invalid"], client, FixtureClock(start=T0), rng=random.Random(1)
    )
    source = StandardRpcSource(rpc)
    first = await source.funding(DEV)
    assert first.funder is None and not first.complete
    second = await source.funding(DEV)
    assert second.funder == FUNDER


async def test_busy_funder_is_typed_busy() -> None:
    chain = _rug_world()
    for i in range(12):
        chain.add([FUNDER], tx(slot=400 + i, ts=T0 + i, transfers=[(FUNDER, key(100 + i), 10**9)]))
    source = StandardRpcSource(_rpc(chain), busy_signatures=10)
    hop = await source.funding(DEV)
    assert hop.funder == FUNDER and hop.funder_type == "busy"


async def test_quiet_funder_stays_untyped() -> None:
    source = StandardRpcSource(_rpc(_rug_world()), busy_signatures=10)
    hop = await source.funding(DEV)
    assert hop.funder == FUNDER and hop.funder_type is None


async def test_funding_cache_is_bounded() -> None:
    chain = _rug_world()
    source = StandardRpcSource(_rpc(chain), cache_size=2)
    for w in (DEV, FUNDER, B1):
        await source.funding(w)
    assert len(source._funding_cache) == 2


async def test_early_buyers_skipped_when_launch_is_outside_the_window() -> None:
    # Curve history past the cap: the oldest tx read is not the launch
    chain = _rug_world()
    for i in range(30):
        chain.add(
            [CURVE],
            tx(
                slot=500 + i,
                ts=T0 + 999 + i,
                events=[
                    trade_event(
                        mint=MINT, user=key(150 + i), ts=T0 + 999 + i, tokens=PCT, sol=1, buy=True
                    ),
                ],
            ),
        )
    ev = await gather_evidence(
        MINT,
        DEV,
        StandardRpcSource(_rpc(chain), page_size=10),
        now=T0 + 2000,
        limits=ScanLimits(curve_signatures=20),
    )
    assert ev.early_buyers == ()
    assert any("launch" in n for n in ev.notes)
    report = evaluate(ev, flagged=frozenset())
    assert "BUNDLED_LAUNCH" not in {f.code for f in report.findings}


class _VersionedChain(Chain):
    """Mainnet behaviour: a version 1 transaction errors unless the request allows version 1."""

    def __init__(self, v1: set[str]) -> None:
        super().__init__()
        self.v1 = v1

    def handle(self, request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        if body["method"] == "getTransaction" and body["params"][0] in self.v1:
            allowed = body["params"][1].get("maxSupportedTransactionVersion")
            if allowed is None or allowed < 1:
                error = {
                    "code": -32015,
                    "message": "Transaction version (1) is not supported by the requesting client",
                }
                return httpx.Response(
                    200, json={"jsonrpc": "2.0", "id": body["id"], "error": error}
                )
        return super().handle(request)


async def test_version_1_transactions_are_read() -> None:
    world = _rug_world()
    chain = _VersionedChain(v1=set(world.txs))
    chain.sigs, chain.txs, chain.curves, chain.balances = (
        world.sigs,
        world.txs,
        world.curves,
        world.balances,
    )
    ev = await gather_evidence(MINT, DEV, StandardRpcSource(_rpc(chain)), now=T0 + 60)
    assert ev.history_complete
    assert [r.mint for r in ev.prior_launches] == [OLD_MINT]

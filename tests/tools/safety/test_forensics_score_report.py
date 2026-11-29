"""safety.score_report with forensics wired into SAFE-8 and bundler_cluster."""

from __future__ import annotations

import random
from decimal import Decimal

import httpx
from test_score_report import CREATOR, CURVE, MINT, START, _handler

from pumpgrok.replay.clock import FixtureClock
from pumpgrok.tools.onchain.rpc import RpcClient
from pumpgrok.tools.safety.forensics.model import DevForensicsReport, Finding
from pumpgrok.tools.safety.score_report import ScoreReportIn, ScoreReportOut, run_score_report


def _report(
    verdict: str, *findings: Finding, score: str | None = "80", share: str = "0.03"
) -> DevForensicsReport:
    return DevForensicsReport(
        verdict=verdict,  # type: ignore[arg-type]
        trust_score=Decimal(score) if score else None,
        findings=findings,
        components={},
        linked_wallets=("L" * 44,) if any(f.code == "BUNDLED_LAUNCH" for f in findings) else (),
        cluster_share=Decimal(share),
        blind_reasons=("history capped",) if verdict == "BLIND" else (),
    )


class _Fake:
    def __init__(self, report: DevForensicsReport | None) -> None:
        self.report = report
        self.calls: list[tuple[str, str]] = []

    async def run(self, mint: str, creator: str) -> DevForensicsReport | None:
        self.calls.append((mint, creator))
        return self.report


async def _score(fake: _Fake | None, *, creator: str | None = CREATOR) -> ScoreReportOut:
    client = httpx.AsyncClient(
        transport=httpx.MockTransport(
            _handler(freeze_live=False, supply="1000000000000", holders_ok=True)
        )
    )
    rpc = RpcClient(
        ["https://rpc.invalid"], client, FixtureClock(start=START), rng=random.Random(9)
    )
    inp = ScoreReportIn(mint=MINT, curve_account=CURVE, creator=creator)
    return ScoreReportOut.model_validate(await run_score_report(inp, rpc, forensics=fake))


def _row(out: ScoreReportOut, check: str) -> object:
    return next(c for c in out.checks if c.id == check)


async def test_without_forensics_behaviour_is_unchanged() -> None:
    out = await _score(None)
    assert out.verdict_recommendation == "CLEAR"
    assert out.blind_checks == ["transfer_tax", "honeypot", "bundler_cluster"]


async def test_forensics_pass_keeps_clear_and_wires_bundler_cluster() -> None:
    fake = _Fake(_report("PASS"))
    out = await _score(fake)
    assert fake.calls == [(MINT, CREATOR)]
    assert out.verdict_recommendation == "CLEAR"
    dep = _row(out, "deployer_history")
    assert dep.status == "pass" and dep.value == 80.0  # type: ignore[attr-defined]
    assert _row(out, "bundler_cluster").status == "pass"  # type: ignore[attr-defined]
    assert out.blind_checks == ["transfer_tax", "honeypot"]
    assert any(e.check == "deployer_history" and e.source == "dev_forensics" for e in out.evidence)


async def test_forensics_kill_forces_kill_verdict() -> None:
    fake = _Fake(
        _report("KILL", Finding("PRIOR_DUMP", "kill", "dev sold 90% in 10 min"), score="70")
    )
    out = await _score(fake)
    assert out.verdict_recommendation == "KILL"
    assert out.hard_veto is True
    dep = _row(out, "deployer_history")
    assert dep.status == "fail" and "PRIOR_DUMP" in dep.reason  # type: ignore[attr-defined]


async def test_bundle_kill_fails_bundler_cluster_row() -> None:
    fake = _Fake(
        _report("KILL", Finding("BUNDLED_LAUNCH", "kill", "16% held by cluster"), share="0.16")
    )
    out = await _score(fake)
    row = _row(out, "bundler_cluster")
    assert row.status == "fail" and row.value == 0.16  # type: ignore[attr-defined]
    assert out.verdict_recommendation == "KILL"


async def test_low_trust_warns() -> None:
    out = await _score(
        _Fake(_report("LOW_TRUST", Finding("FUNDER_UNKNOWN", "info", "x"), score="45"))
    )
    assert _row(out, "deployer_history").status == "warn"  # type: ignore[attr-defined]


async def test_blind_or_unavailable_forensics_is_blind() -> None:
    for fake in (_Fake(_report("BLIND", score=None)), _Fake(None)):
        out = await _score(fake)
        assert _row(out, "deployer_history").status == "blind"  # type: ignore[attr-defined]
        assert "deployer_history" in out.blind_checks
        assert _row(out, "bundler_cluster").status == "blind"  # type: ignore[attr-defined]


async def test_no_creator_skips_forensics() -> None:
    fake = _Fake(_report("PASS"))
    out = await _score(fake, creator=None)
    assert fake.calls == []
    assert _row(out, "deployer_history").status == "blind"  # type: ignore[attr-defined]

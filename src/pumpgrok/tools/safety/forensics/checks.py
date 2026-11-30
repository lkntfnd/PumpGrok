"""Map a :class:`DevForensicsReport` onto score_report rows (SAFE-8, bundler_cluster)."""

from __future__ import annotations

from typing import Literal, Protocol

from pumpgrok.tools.safety.checks import CheckResult
from pumpgrok.tools.safety.forensics.model import DevForensicsReport

FORENSICS_SOURCE = "dev_forensics"
_MAX_REASON = 480


class ForensicsProvider(Protocol):
    async def run(self, mint: str, creator: str) -> DevForensicsReport | None: ...


def _clip(text: str) -> str:
    return text if len(text) <= _MAX_REASON else text[: _MAX_REASON - 3] + "..."


def deployer_row(report: DevForensicsReport | None) -> CheckResult:
    if report is None:
        return CheckResult(
            id="deployer_history",
            status="blind",
            reason="dev forensics unavailable (timeout or read error)",
        )
    if report.verdict == "BLIND":
        return CheckResult(
            id="deployer_history", status="blind", reason=_clip("; ".join(report.blind_reasons))
        )
    score = float(report.trust_score) if report.trust_score is not None else None
    if report.verdict == "KILL":
        kills = [f"{f.code}: {f.detail}" for f in report.findings if f.severity == "kill"]
        return CheckResult(
            id="deployer_history",
            status="fail",
            value=score,
            threshold="no hard kills",
            reason=_clip("; ".join(kills)),
        )
    notes = ", ".join(f.code for f in report.findings) or "no findings"
    status: Literal["pass", "warn"] = "pass" if report.verdict == "PASS" else "warn"
    return CheckResult(
        id="deployer_history",
        status=status,
        value=score,
        threshold="trust score pass line",
        reason=_clip(f"dev trust {score:.0f}/100 ({notes})" if score is not None else notes),
    )


def bundle_row(report: DevForensicsReport | None) -> CheckResult | None:
    """Real bundler row, or ``None`` to keep the advisory blind row."""
    if report is None or report.verdict == "BLIND":
        return None
    share = float(report.cluster_share)
    bundled = any(f.code == "BUNDLED_LAUNCH" for f in report.findings)
    return CheckResult(
        id="bundler_cluster",
        status="fail" if bundled else "pass",
        value=share,
        threshold="cluster share below bundle line",
        reason=(
            f"dev plus {len(report.linked_wallets)} linked early buyer(s) "
            f"hold {share:.1%} of supply"
        ),
    )

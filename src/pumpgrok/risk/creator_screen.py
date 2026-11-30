"""Creator screen: a BUY needs a fresh PASS from dev-wallet forensics.

The forensics pass is async and reads the chain; ``RiskEngine.check`` is synchronous.
The screen joins them: every forensics run records its verdict for the mint here, and
the risk engine reads the book before a BUY. While the screen is attached, a mint with
no verdict, a stale verdict, or any verdict other than PASS is refused (fail closed).
Sells never consult it, so exits stay available.
"""

from __future__ import annotations

from collections import OrderedDict
from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    # Type-only: pumpgrok.tools imports the risk engine, so a runtime import would cycle
    from pumpgrok.replay.clock import Clock
    from pumpgrok.tools.safety.forensics.checks import ForensicsProvider
    from pumpgrok.tools.safety.forensics.model import DevForensicsReport, Verdict

__all__ = [
    "SCREEN_CAPACITY",
    "SCREEN_TTL_S",
    "VERDICTS",
    "CreatorScreen",
    "ScreenEntry",
    "ScreeningProvider",
]

#: The forensics ``Verdict`` literal; a test pins the two together.
VERDICTS: frozenset[str] = frozenset({"PASS", "LOW_TRUST", "BLIND", "KILL"})

#: Matches the forensics runner's report reuse window: a dev can start selling after it.
SCREEN_TTL_S = 120.0
SCREEN_CAPACITY = 4096


@dataclass(frozen=True, slots=True)
class ScreenEntry:
    verdict: Verdict
    codes: tuple[str, ...]
    at: float


class CreatorScreen:
    """Latest forensics verdict per mint, bounded, read by the risk engine."""

    def __init__(self, *, ttl_s: float = SCREEN_TTL_S, capacity: int = SCREEN_CAPACITY) -> None:
        if ttl_s <= 0 or capacity <= 0:
            raise ValueError("creator screen needs a positive ttl and capacity")
        self._ttl_s = ttl_s
        self._capacity = capacity
        self._entries: OrderedDict[str, ScreenEntry] = OrderedDict()

    def record(self, mint: str, entry: ScreenEntry) -> None:
        if entry.verdict not in VERDICTS:
            raise ValueError(f"unknown screen verdict {entry.verdict!r}")
        self._entries[mint] = entry
        self._entries.move_to_end(mint)
        while len(self._entries) > self._capacity:
            self._entries.popitem(last=False)

    def record_report(self, mint: str, report: DevForensicsReport | None, *, at: float) -> None:
        """An unavailable pass (``None``) records BLIND, never PASS."""
        if report is None:
            self.record(mint, ScreenEntry("BLIND", (), at))
            return
        codes = tuple(f.code for f in report.findings if f.severity == "kill")
        self.record(mint, ScreenEntry(report.verdict, codes, at))

    def refusal(self, mint: str, now: float) -> str | None:
        """Why a BUY of ``mint`` is refused at ``now``; None admits it."""
        entry = self._entries.get(mint)
        if entry is None:
            return f"no forensics verdict for mint={mint}"
        if now - entry.at > self._ttl_s:
            return f"forensics verdict for mint={mint} is older than {self._ttl_s:.0f}s"
        if entry.verdict != "PASS":
            codes = f" {','.join(entry.codes)}" if entry.codes else ""
            return f"forensics {entry.verdict}{codes} mint={mint}"
        return None


class ScreeningProvider:
    """A forensics provider that records every verdict it returns into the screen."""

    def __init__(self, inner: ForensicsProvider, screen: CreatorScreen, clock: Clock) -> None:
        self._inner = inner
        self._screen = screen
        self._clock = clock

    async def run(self, mint: str, creator: str) -> DevForensicsReport | None:
        report = await self._inner.run(mint, creator)
        self._screen.record_report(mint, report, at=self._clock.now())
        return report

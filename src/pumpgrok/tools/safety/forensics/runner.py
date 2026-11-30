"""One forensics pass under a time budget: gather, evaluate, remember dumpers."""

from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable

from pumpgrok.core.errors import DataStale
from pumpgrok.replay.clock import Clock
from pumpgrok.tools.onchain.rpc import RpcError
from pumpgrok.tools.safety.forensics.analytics import Snapshot, SnapshotLog
from pumpgrok.tools.safety.forensics.analyzer import ScanLimits, gather_evidence
from pumpgrok.tools.safety.forensics.book import FlaggedBook
from pumpgrok.tools.safety.forensics.model import DevEvidence, DevForensicsReport
from pumpgrok.tools.safety.forensics.rules import ForensicsThresholds, evaluate
from pumpgrok.tools.safety.forensics.source import HistorySource, LruCache

# Kills that prove the creator itself dumped
FLAG_CODES = frozenset({"PRIOR_DUMP", "DEV_SELLING_NOW"})

Gather = Callable[..., Awaitable[DevEvidence]]


class ForensicsRunner:
    def __init__(
        self,
        *,
        source: HistorySource,
        clock: Clock,
        book: FlaggedBook | None = None,
        snapshots: SnapshotLog | None = None,
        thresholds: ForensicsThresholds | None = None,
        limits: ScanLimits | None = None,
        timeout_s: float = 30.0,
        cache_ttl_s: float = 120.0,
        gather: Gather = gather_evidence,
    ) -> None:
        self._source = source
        self._clock = clock
        self._book = book
        self._snapshots = snapshots
        self._thresholds = thresholds or ForensicsThresholds()
        self._limits = limits or ScanLimits(dump_window_s=self._thresholds.dump_window_s)
        self._timeout_s = timeout_s
        self._gather = gather
        # Several seats score the same token within seconds; reuse one fresh pass
        self._cache_ttl_s = cache_ttl_s
        self._recent: LruCache[tuple[float, DevForensicsReport]] = LruCache(512)

    async def run(self, mint: str, creator: str) -> DevForensicsReport | None:
        """Report for ``creator``; ``None`` means unavailable and must read as BLIND.

        A report younger than ``cache_ttl_s`` is reused for the same (mint, creator);
        an unavailable pass is never cached.
        """
        key = f"{mint}:{creator}"
        cached = self._recent.get(key)
        if cached is not None and self._clock.now() - cached[0] < self._cache_ttl_s:
            return cached[1]
        now = int(self._clock.now())
        try:
            flagged = self._book.addresses() if self._book else frozenset()
            async with self._clock.timeout(self._timeout_s):
                ev = await self._gather(mint, creator, self._source, now=now, limits=self._limits)
        except (TimeoutError, DataStale, RpcError, ValueError):
            return None
        report = evaluate(ev, flagged=flagged, thresholds=self._thresholds)
        if self._snapshots:
            # Analytics are best effort: a full disk never changes a safety verdict
            with contextlib.suppress(OSError):
                self._snapshots.append(Snapshot.of(ev, report))
        if self._book:
            for finding in report.findings:
                if finding.code in FLAG_CODES:
                    self._book.flag(creator, code=finding.code, mint=mint, at=now)
        self._recent.put(key, (self._clock.now(), report))
        return report

"""Launch book for the live-data paper desk: one record per new pump.fun mint.

A mint enters on its create event and moves forward only: ``watching`` until the
candidate filter admits it, ``screening`` while safety and dev-wallet forensics run,
``ready`` once screening passed, ``bought`` once the sniper placed its BUY. A screening
failure or an idle mint leaves the book; a bought mint leaves when its position closes.
The book is pure state: it reads no clock and does no I/O.
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Iterator
from dataclasses import dataclass, field
from enum import StrEnum

from pumpgrok.replay.clock import format_ts_utc

__all__ = ["Launch", "LaunchBook", "Stage"]


class Stage(StrEnum):
    WATCHING = "watching"
    SCREENING = "screening"
    READY = "ready"
    BOUGHT = "bought"


_NEXT: dict[Stage, Stage] = {
    Stage.WATCHING: Stage.SCREENING,
    Stage.SCREENING: Stage.READY,
    Stage.READY: Stage.BOUGHT,
}


@dataclass(slots=True)
class Launch:
    mint: str
    creator: str
    curve_account: str
    name: str
    uri: str
    created_at: float
    last_trade_at: float
    s_lamports: int
    t_units: int
    real_sol_lamports: int = 0
    complete: bool = False
    buyers: set[str] = field(default_factory=set)
    stage: Stage = Stage.WATCHING
    screens: int = 0

    def row(self, now: float) -> dict[str, object]:
        """The replay tick row ``tick_to_candidate`` judges, as of ``now``.

        ``S`` is the real SOL in the curve: the filter reads curve progress from it against
        the 85 SOL completion. Virtual reserves price fills and never reach the filter.
        """
        return {
            "kind": "tick",
            "mint": self.mint,
            "ts_utc": format_ts_utc(now),
            "name": self.name,
            "image_uri": self.uri,
            "created_ts_utc": format_ts_utc(self.created_at),
            "unique_buyers": len(self.buyers),
            "S": self.real_sol_lamports,
            "complete": self.complete,
        }


class LaunchBook:
    """Bounded launches by mint, oldest first. A full book evicts its oldest unbought mint."""

    def __init__(self, *, capacity: int, idle_ttl_s: float) -> None:
        if capacity <= 0 or idle_ttl_s <= 0:
            raise ValueError("launch book needs a positive capacity and idle ttl")
        self._capacity = capacity
        self._idle_ttl_s = idle_ttl_s
        self._launches: OrderedDict[str, Launch] = OrderedDict()
        self.overflow = 0

    def __len__(self) -> int:
        return len(self._launches)

    def __contains__(self, mint: object) -> bool:
        return mint in self._launches

    def __iter__(self) -> Iterator[Launch]:
        return iter(list(self._launches.values()))

    def get(self, mint: str) -> Launch | None:
        return self._launches.get(mint)

    def at(self, stage: Stage) -> list[Launch]:
        return [launch for launch in self._launches.values() if launch.stage is stage]

    def create(self, launch: Launch) -> bool:
        """Admit a new mint. A repeat keeps the first record; a full book of held mints refuses."""
        if launch.mint in self._launches:
            return False
        if len(self._launches) >= self._capacity:
            victim = next(
                (m for m, held in self._launches.items() if held.stage is not Stage.BOUGHT), None
            )
            if victim is None:
                self.overflow += 1
                return False
            del self._launches[victim]
        self._launches[launch.mint] = launch
        return True

    def trade(
        self,
        mint: str,
        *,
        user: str,
        is_buy: bool,
        s_lamports: int,
        t_units: int,
        real_sol_lamports: int,
        at: float,
    ) -> Launch | None:
        """Fold one trade into its launch: reserves, non-creator buyers, last activity."""
        launch = self._launches.get(mint)
        if launch is None:
            return None
        if s_lamports > 0 and t_units > 0:
            launch.s_lamports = s_lamports
            launch.t_units = t_units
            launch.real_sol_lamports = real_sol_lamports
        if is_buy and user != launch.creator:
            launch.buyers.add(user)
        launch.last_trade_at = max(launch.last_trade_at, at)
        return launch

    def complete(self, mint: str) -> Launch | None:
        launch = self._launches.get(mint)
        if launch is not None:
            launch.complete = True
        return launch

    def advance(self, mint: str, stage: Stage) -> bool:
        """Move a launch one stage forward. Any other move is refused, never applied."""
        launch = self._launches.get(mint)
        if launch is None or _NEXT.get(launch.stage) is not stage:
            return False
        launch.stage = stage
        return True

    def rescreen(self, mint: str) -> bool:
        """Send a ready launch back to screening, its forensics verdict having expired."""
        launch = self._launches.get(mint)
        if launch is None or launch.stage is not Stage.READY:
            return False
        launch.stage = Stage.SCREENING
        return True

    def drop(self, mint: str) -> Launch | None:
        return self._launches.pop(mint, None)

    def expire(self, now: float) -> list[str]:
        """Drop unbought launches with no trade for the idle ttl. Returns the dropped mints."""
        idle = [
            mint
            for mint, launch in self._launches.items()
            if launch.stage is not Stage.BOUGHT and now - launch.last_trade_at > self._idle_ttl_s
        ]
        for mint in idle:
            del self._launches[mint]
        return idle

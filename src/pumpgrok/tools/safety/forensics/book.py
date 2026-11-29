"""Flagged-address book: creators the desk has seen dump, plus operator seed entries.

Only creators are auto-flagged. Funders are never auto-flagged: on the free plan an
exchange hot wallet looks like any other funder, and flagging one would kill every
wallet it ever funded. Operators may add funders by hand (``code`` MANUAL).
A corrupt file raises instead of reading as empty, so a lost book fails closed.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from pumpgrok.core.atomic_write import atomic_write_json

_VERSION = 1


class FlaggedBook:
    def __init__(self, path: Path) -> None:
        self._path = path

    def _load(self) -> dict[str, dict[str, Any]]:
        try:
            raw = json.loads(self._path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as exc:
            raise ValueError(f"flagged book unreadable: {self._path.name}") from exc
        flagged = raw.get("flagged") if isinstance(raw, dict) else None
        if not isinstance(flagged, dict):
            raise ValueError(f"flagged book malformed: {self._path.name}")
        return flagged

    def addresses(self) -> frozenset[str]:
        return frozenset(self._load())

    def flag(self, address: str, *, code: str, mint: str | None, at: int) -> None:
        flagged = self._load()
        entry = flagged.setdefault(address, {"codes": [], "mints": [], "first_flagged_at": at})
        if code not in entry["codes"]:
            entry["codes"].append(code)
        if mint and mint not in entry["mints"]:
            entry["mints"].append(mint)
        entry["last_flagged_at"] = at
        atomic_write_json(self._path, {"version": _VERSION, "flagged": flagged})

"""Forensics options as a structural protocol, so this package never imports config.

``pumpgrok.config`` (bot-02-risk) owns the ``forensics`` settings section; any object with
these read-only attributes works here, including that pydantic model.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from decimal import Decimal
from typing import Protocol

from pydantic import SecretStr


class ForensicsOptions(Protocol):
    @property
    def enabled(self) -> bool: ...
    @property
    def helius_plan(self) -> str: ...
    @property
    def helius_api_key(self) -> SecretStr: ...
    @property
    def helius_rpc_url(self) -> str: ...
    @property
    def helius_api_url(self) -> str: ...
    @property
    def flagged_path(self) -> str: ...
    @property
    def snapshot_path(self) -> str: ...
    @property
    def outcome_path(self) -> str: ...
    @property
    def outcome_horizon_s(self) -> int: ...
    @property
    def pass_score(self) -> Decimal: ...
    @property
    def bundle_share(self) -> Decimal: ...
    @property
    def timeout_s(self) -> float: ...


@dataclass(frozen=True, slots=True)
class ForensicsConfig:
    """Plain options with the same defaults as the settings section (off, free plan)."""

    enabled: bool = False
    helius_plan: str = "free"
    helius_api_key: SecretStr = field(default_factory=lambda: SecretStr(""))
    helius_rpc_url: str = "https://mainnet.helius-rpc.com"
    helius_api_url: str = "https://api.helius.xyz"
    flagged_path: str = "var/forensics/flagged.json"
    snapshot_path: str = "var/forensics/snapshots.jsonl"
    outcome_path: str = "var/forensics/outcomes.jsonl"
    outcome_horizon_s: int = 86_400
    pass_score: Decimal = Decimal(60)
    bundle_share: Decimal = Decimal("0.15")
    timeout_s: float = 30.0

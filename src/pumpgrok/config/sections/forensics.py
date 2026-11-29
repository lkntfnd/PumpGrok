"""Dev-wallet forensics section: Helius plan, key and rule thresholds.

The key arrives via ``PUMPGROK_FORENSICS__HELIUS_API_KEY`` only. URLs stay keyless and are
refused when they carry a credential; the key is joined to the RPC URL in memory at
composition time and never written to config, logs or errors.
"""

from __future__ import annotations

from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

from pumpgrok.config.sections.core import _require_scheme

HeliusPlan = Literal["free", "paid"]


class ForensicsSettings(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    helius_plan: HeliusPlan = "free"
    helius_api_key: SecretStr = SecretStr("")
    helius_rpc_url: str = "https://mainnet.helius-rpc.com"
    helius_api_url: str = "https://api.helius.xyz"
    flagged_path: str = "var/forensics/flagged.json"
    snapshot_path: str = "var/forensics/snapshots.jsonl"
    outcome_path: str = "var/forensics/outcomes.jsonl"
    outcome_horizon_s: int = Field(default=86_400, ge=3_600, le=30 * 86_400)
    pass_score: Decimal = Field(default=Decimal(60), ge=0, le=100)
    bundle_share: Decimal = Field(default=Decimal("0.15"), gt=0, le=1)
    timeout_s: float = Field(default=30.0, gt=0, le=40)

    @field_validator("helius_rpc_url", "helius_api_url")
    @classmethod
    def _tls_keyless(cls, v: str) -> str:
        return _require_scheme(v, ("https",), "forensics.helius_url")

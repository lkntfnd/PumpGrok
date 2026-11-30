"""`forensics` settings section: off by default, keyless https URLs, env-only key."""

from __future__ import annotations

import pytest
from pydantic import SecretStr, ValidationError

from pumpgrok.config.sections.core import ConfigError
from pumpgrok.config.sections.forensics import ForensicsSettings
from pumpgrok.config.settings import Settings
from pumpgrok.tools.safety.forensics.helius import helius_rpc_endpoint
from pumpgrok.tools.safety.forensics.options import ForensicsConfig, ForensicsOptions

KEY = "hk-SECRET-123"


def test_defaults_are_off_free_and_keyless() -> None:
    s = ForensicsSettings()
    assert s.enabled is False and s.helius_plan == "free"
    assert s.helius_api_key.get_secret_value() == ""
    assert KEY not in repr(ForensicsSettings(helius_api_key=SecretStr(KEY)))


def test_defaults_match_the_rug_seat_plain_options() -> None:
    plain = ForensicsConfig()
    s = ForensicsSettings()
    for name in (
        "enabled",
        "helius_plan",
        "helius_rpc_url",
        "helius_api_url",
        "flagged_path",
        "snapshot_path",
        "outcome_path",
        "outcome_horizon_s",
        "pass_score",
        "bundle_share",
        "timeout_s",
    ):
        assert getattr(s, name) == getattr(plain, name), name


def test_settings_satisfy_the_options_protocol() -> None:
    opts: ForensicsOptions = ForensicsSettings(helius_api_key=SecretStr(KEY))
    assert helius_rpc_endpoint(opts) == f"https://mainnet.helius-rpc.com/?api-key={KEY}"


def test_refuses_plain_http() -> None:
    with pytest.raises(ValidationError):
        ForensicsSettings(helius_rpc_url="http://mainnet.helius-rpc.com")


def test_refuses_key_bearing_url_without_echoing_it() -> None:
    with pytest.raises(ConfigError) as caught:
        ForensicsSettings(helius_api_url="https://api.helius.xyz/?api-key=abc123")
    assert "abc123" not in str(caught.value)


def test_loads_from_env(monkeypatch: pytest.MonkeyPatch) -> None:
    # Test placeholder key, not a credential
    env_name = "PUMPGROK_FORENSICS__HELIUS_API_KEY"  # pragma: allowlist secret
    monkeypatch.setenv(env_name, KEY)  # pragma: allowlist secret
    monkeypatch.setenv("PUMPGROK_FORENSICS__HELIUS_PLAN", "paid")
    s = Settings()
    assert s.forensics.helius_api_key.get_secret_value() == KEY
    assert s.forensics.helius_plan == "paid"

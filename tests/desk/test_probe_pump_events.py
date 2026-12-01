"""``scripts/probe_pump_events.py``: curve addresses, endpoint refusal, method allowlist."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from types import ModuleType

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = REPO_ROOT / "scripts"
SAMPLES = json.loads(
    (REPO_ROOT / "tests" / "tools" / "onchain" / "data" / "pump_live_trades.json").read_text(
        "utf-8"
    )
)["matches"]


def _probe() -> ModuleType:
    sys.path.insert(0, str(SCRIPTS))
    try:
        spec = importlib.util.spec_from_file_location(
            "probe_pump_events", SCRIPTS / "probe_pump_events.py"
        )
        assert spec is not None and spec.loader is not None
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        return module
    finally:
        sys.path.remove(str(SCRIPTS))


def test_each_curve_address_derives_from_its_mint() -> None:
    probe = _probe()
    for sample in SAMPLES:
        assert probe.bonding_curve_address(sample["mint"]) == sample["curve_account"]


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://api.mainnet-beta.solana.com",
        "https://rpc.example.com/?api-key=abc",
        "https://user:pass@rpc.example.com",
    ],
)
def test_an_unsafe_endpoint_is_refused_before_any_read(
    endpoint: str, capsys: pytest.CaptureFixture[str]
) -> None:
    assert _probe().main(["--endpoint", endpoint, "--mints", "1"]) == 2
    err = capsys.readouterr().err
    assert err.startswith("refused:")
    assert "abc" not in err and "pass" not in err


def test_the_client_reads_only_three_methods() -> None:
    rpc = _probe().Rpc("https://api.mainnet-beta.solana.com")
    with pytest.raises(ValueError, match="not allowed"):
        rpc("sendTransaction", [])

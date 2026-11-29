"""`pumpgrok dashboard` and `pumpgrok forensics label` verbs."""

from __future__ import annotations

from pathlib import Path

import pytest

from pumpgrok.cli import main
from pumpgrok.cli.codes import EXIT_CONFIG, EXIT_OK


def test_dashboard_writes_self_contained_page(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    out = tmp_path / "out" / "desk.html"
    assert main(["dashboard", "--out", str(out)]) == EXIT_OK
    html = out.read_text(encoding="utf-8")
    assert html.startswith("<!DOCTYPE html>") and "desk-data" in html
    assert str(out) in capsys.readouterr().out
    assert not (tmp_path / "var" / "ledger.sqlite").exists()  # read-only: no ledger created


def test_dashboard_default_path(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["dashboard"]) == EXIT_OK
    assert (tmp_path / "var" / "dashboard.html").exists()


def test_forensics_label_refuses_when_disabled(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    assert main(["forensics", "label"]) == EXIT_CONFIG
    assert "PUMPGROK_FORENSICS__ENABLED" in capsys.readouterr().err


def test_forensics_label_with_no_snapshots_is_a_noop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("PUMPGROK_FORENSICS__ENABLED", "true")
    assert main(["forensics", "label"]) == EXIT_OK
    assert "labelled 0" in capsys.readouterr().out

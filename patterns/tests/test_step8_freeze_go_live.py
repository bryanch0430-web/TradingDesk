"""Step 8 (PATTERNS_SPEC.md v1.0 sections 9.1, 10, 11 and 14): definition freeze and the go-live file."""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import shutil

import pytest

from helpers import REPO
from patterns_core import daily, definitions, jsonio, paths

NOW = dt.datetime(2026, 11, 29, 16, 0, tzinfo=dt.UTC)


# ---------------------------------------------------------------- the real repository (section 11 「凍結」)


def test_frozen_hash_matches_the_definition_file_in_the_repository():
    """Section 11: the frozen hash and the preset file must agree. Read directly from the repository."""
    freeze_file = REPO / "logs" / "patterns" / "definition_freeze.jsonl"
    if not freeze_file.exists():
        pytest.skip("definitions not frozen yet (before step 8)")
    records = [
        json.loads(line) for line in freeze_file.read_text(encoding="utf-8").splitlines() if line.strip()
    ]
    assert records, "definition_freeze.jsonl is empty"
    for r in records:
        target = REPO / "patterns" / "config" / "definitions" / f"{r['definition_version']}.yaml"
        assert hashlib.sha256(target.read_bytes()).hexdigest() == r["sha256"], r["definition_version"]
    assert len({r["definition_version"] for r in records}) == len(records)  # one record per version


def test_go_live_file_in_the_repository_points_to_a_frozen_version():
    go_live = REPO / "logs" / "patterns" / "go_live.json"
    if not go_live.exists():
        pytest.skip("no go-live file yet")
    data = json.loads(go_live.read_text(encoding="utf-8"))
    freeze_file = REPO / "logs" / "patterns" / "definition_freeze.jsonl"
    records = {
        json.loads(line)["definition_version"]: json.loads(line)
        for line in freeze_file.read_text(encoding="utf-8").splitlines()
        if line.strip()
    }
    assert records[data["definition_version"]]["sha256"] == data["definition_sha256"]


# ---------------------------------------------------------------- functions, in the sandbox


@pytest.fixture
def config(_sandbox_root):
    shutil.copytree(REPO / "patterns" / "config", _sandbox_root / "patterns" / "config")
    return _sandbox_root


def test_freeze_writes_one_record_and_is_idempotent(config):
    rec = definitions.freeze("v1", NOW, "v1.0")
    expected = hashlib.sha256(
        (config / "patterns" / "config" / "definitions" / "v1.yaml").read_bytes()
    ).hexdigest()
    assert rec["sha256"] == expected and rec["definition_version"] == "v1" and rec["spec_version"] == "v1.0"
    assert definitions.freeze("v1", NOW + dt.timedelta(days=1), "v1.0") == rec
    assert len(jsonio.read_lines(definitions.freeze_path())) == 1


def test_freeze_refuses_a_changed_file(config):
    definitions.freeze("v1", NOW, "v1.0")
    target = config / "patterns" / "config" / "definitions" / "v1.yaml"
    target.write_text(target.read_text(encoding="utf-8").replace("base_min_bars: 25", "base_min_bars: 26"))
    with pytest.raises(definitions.FreezeMismatch):
        definitions.freeze("v1", NOW, "v1.0")


def test_go_live_needs_frozen_definitions_and_a_trading_day_and_is_written_once(config):
    with pytest.raises(daily.Refused, match="not frozen"):
        daily.create_go_live(dt.date(2026, 11, 30), NOW)
    definitions.freeze("v1", NOW, "v1.0")
    with pytest.raises(daily.Refused, match="not an XNYS trading day"):
        daily.create_go_live(dt.date(2026, 11, 29), NOW)  # Sunday
    payload = daily.create_go_live(dt.date(2026, 11, 30), NOW)
    assert payload["go_live"] == "2026-11-30" and payload["definition_version"] == "v1"
    assert daily.load_go_live() == dt.date(2026, 11, 30)
    with pytest.raises(daily.Refused, match="already exists"):
        daily.create_go_live(dt.date(2026, 11, 30), NOW)


def test_go_live_refuses_definitions_changed_after_the_freeze(config):
    definitions.freeze("v1", NOW, "v1.0")
    target = config / "patterns" / "config" / "definitions" / "v1.yaml"
    target.write_text(target.read_text(encoding="utf-8") + "\n")
    with pytest.raises(daily.Refused, match="no longer matches"):
        daily.create_go_live(dt.date(2026, 11, 30), NOW)
    assert not paths.check(daily.go_live_path()).exists()

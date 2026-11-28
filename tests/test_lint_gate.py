"""Stage 13 of CODEBASE_AUDIT.md: the project-owned lint policy (ruff.toml) stays at zero, and a developer's personal ruff settings cannot change what it checks."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def ruff(*args):
    return subprocess.run([sys.executable, "-m", "ruff", *args], cwd=ROOT, capture_output=True, text=True, timeout=240)


pytestmark = pytest.mark.skipif(ruff("--version").returncode != 0, reason="ruff is not installed")


def test_the_project_lint_policy_passes_with_no_exceptions_outside_ruff_toml():
    result = ruff("check", "app", "ingestion", "tests", "--no-cache", "--output-format", "concise")
    assert result.returncode == 0, result.stdout[-3000:]


def test_the_config_is_the_projects_own_and_selects_correctness_rules_only():
    import tomllib

    settings = ruff("check", "app", "--show-settings", "--no-cache").stdout
    assert "ruff.toml" in settings                                                     # resolved from the repository, not from a user-level file
    config = tomllib.loads((ROOT / "ruff.toml").read_text(encoding="utf-8"))["lint"]
    assert config["select"] == ["E4", "E7", "E9", "F"]
    ignored = set(config["ignore"]) | {r for rules in config.get("per-file-ignores", {}).values() for r in rules}
    assert not any(rule.startswith("F") for rule in ignored)                           # no pyflakes rule (undefined names, unused imports) is ever ignored


def test_no_undefined_names_anywhere_in_supported_code():
    result = ruff("check", "app", "ingestion", "tests", "--isolated", "--select", "F821", "--no-cache", "--output-format", "json")
    assert json.loads(result.stdout or "[]") == []

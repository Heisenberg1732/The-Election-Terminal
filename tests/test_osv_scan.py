"""scripts/osv_scan.py: pin parsing, exception handling and the pass/fail decision (the network call itself is not exercised in tests)."""
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location("osv_scan", Path(__file__).resolve().parents[1] / "scripts" / "osv_scan.py")
osv = importlib.util.module_from_spec(spec)
spec.loader.exec_module(osv)


def test_pins_are_read_from_the_lock_and_comments_are_ignored(tmp_path):
    f = tmp_path / "c.txt"
    f.write_text("# header\nfastapi==0.139.2\nPillow==13.0.0  # note\n\n-r other.txt\n", encoding="utf-8")
    assert osv.read_pins(f) == [("fastapi", "0.139.2"), ("Pillow", "13.0.0")]


def test_the_committed_lock_has_pins_and_the_exception_file_needs_reasons(tmp_path):
    assert len(osv.read_pins(Path(osv.ROOT / "constraints.txt"))) > 50
    assert osv.read_exceptions() == {}
    bad = tmp_path / "e.txt"
    bad.write_text("GHSA-xxxx-yyyy-zzzz\n", encoding="utf-8")
    with pytest.raises(ValueError, match="written reason"):
        osv.read_exceptions(bad)
    good = tmp_path / "g.txt"
    good.write_text("# c\nGHSA-aaaa-bbbb-cccc not reachable: feature unused\n", encoding="utf-8")
    assert osv.read_exceptions(good) == {"GHSA-aaaa-bbbb-cccc": "not reachable: feature unused"}


def test_only_unexcepted_advisories_fail_the_scan():
    findings = {"a==1": ["GHSA-1", "GHSA-2"], "b==2": [], "c==3": ["GHSA-3"]}
    assert osv.unresolved(findings, {}) == {"a==1": ["GHSA-1", "GHSA-2"], "c==3": ["GHSA-3"]}
    assert osv.unresolved(findings, {"GHSA-1": "x", "GHSA-2": "y"}) == {"c==3": ["GHSA-3"]}
    assert osv.unresolved(findings, {"GHSA-1": "x", "GHSA-2": "y", "GHSA-3": "z"}) == {}

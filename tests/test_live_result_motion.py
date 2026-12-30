"""The pure comparison rules of live_result_motion.js (percentage-point deltas, context/baseline handling, fingerprints), run under Node. No DOM, no network, no election data."""
import json
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
MODULE = ROOT / "app" / "static" / "js" / "live_result_motion.js"

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")


def node(expression: str):
    script = f"const m = require({json.dumps(str(MODULE))}); console.log(JSON.stringify({expression}));"
    out = subprocess.run(["node", "-e", script], capture_output=True, text=True, timeout=30, check=True).stdout
    return json.loads(out)


SNAP = "m.snapshot('ctx', 'precincts', {pct_reporting: %s, candidates: [%s]})"


def cand(name, party, votes, pct):
    return f"{{name:'{name}', party:'{party}', votes:{votes}, vote_pct:{pct}}}"


def snap(reporting, *cands, ctx="ctx", basis="precincts"):
    return f"m.snapshot('{ctx}', '{basis}', {{pct_reporting: {reporting}, candidates: [{', '.join(cands)}]}})"


def test_worked_example_both_candidates_gain_votes_yet_b_share_falls():
    before = snap(0.5, cand("A", "D", 60000, 0.6), cand("B", "R", 40000, 0.4))
    after = snap(0.55, cand("A", "D", 63105, 0.601), cand("B", "R", 41895, 0.399))
    deltas = node(f"m.compare({before}, {after}).deltas")
    assert node("m.formatDeltaPp(%s)" % deltas["A|D"]["pp"]) == "+0.10 pp"
    assert node("m.formatDeltaPp(%s)" % deltas["B|R"]["pp"]) == "-0.10 pp"
    assert deltas["A|D"]["votes"] == 3105 and deltas["B|R"]["votes"] == 1895


@pytest.mark.parametrize("delta,text", [(0, None), (0.004, None), (-0.004, None), (0.006, "+0.01 pp"), (-0.06, "-0.06 pp"), (12.34, "+12.34 pp")])
def test_format_rounds_to_two_decimals_and_labels_only_a_real_change(delta, text):
    assert node(f"m.formatDeltaPp({delta})") == text


def test_missing_shares_never_become_numbers():
    assert node("m.shareDeltaPp(null, 0.5)") is None
    assert node("m.shareDeltaPp(0.5, undefined)") is None
    assert node("m.formatDeltaPp(null)") is None


def test_unchanged_update_and_other_contexts_give_no_comparison():
    a = snap(0.5, cand("A", "D", 10, 1.0))
    assert node(f"m.compare({a}, {a})") is None                                          # a heartbeat with identical results shows nothing
    other_race = snap(0.5, cand("A", "D", 11, 1.0), ctx="other")
    other_basis = snap(0.5, cand("A", "D", 11, 1.0), basis="votes")
    assert node(f"m.compare({a}, {other_race})") is None
    assert node(f"m.compare({a}, {other_basis})") is None                                # a changed basis is a new comparison, not a swing
    assert node(f"m.compare(null, {a})") is None                                         # first load is a baseline


def test_new_candidate_has_no_delta_and_correction_can_lower_a_total():
    before = snap(0.5, cand("A", "D", 100, 0.5), cand("B", "R", 100, 0.5))
    after = snap(0.5, cand("A", "D", 90, 0.45), cand("B", "R", 110, 0.55), cand("C", "I", 0, 0))
    deltas = node(f"m.compare({before}, {after}).deltas")
    assert "C|I" not in deltas
    assert deltas["A|D"]["votes"] == -10 and deltas["A|D"]["pp"] < 0


def test_fingerprint_ignores_everything_but_results():
    one = node("m.fingerprint(m.snapshot('c','b',{pct_reporting:0.5, timestamp:'a', candidates:[{name:'A',party:'D',votes:1,vote_pct:1}]}))")
    two = node("m.fingerprint(m.snapshot('c','b',{pct_reporting:0.5, timestamp:'later', candidates:[{name:'A',party:'D',votes:1,vote_pct:1}]}))")
    assert one == two

"""The polling trend line (race_polling.js's local linear fit) must stay inside the polls it is fitted to and move continuously, however few polls there are."""
import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")

HARNESS = r"""
const fs = require("fs");
const src = fs.readFileSync(process.argv[1], "utf8");
const a = src.indexOf("const REGRESSION_MIN_BANDWIDTH_DAYS"), b = src.indexOf("// Generic date/value line chart");
eval(src.slice(a, b).replace(/const /g, "var ").replace("function localLinearFit", "globalThis.localLinearFit = function localLinearFit"));
let seed = 12345;
const rnd = () => (seed = (seed * 1664525 + 1013904223) % 4294967296) / 4294967296;
let overshoot = 0, jumps = 0, cases = 0;
const run = (xs, ys) => {
  const lo = Math.min(...ys), hi = Math.max(...ys);
  let prev = null, worst = 0, over = false;
  for (let d = Math.min(...xs); d <= Math.max(...xs); d += 0.5) {
    const v = localLinearFit(xs, ys, d).value;
    if (v > hi + 1e-9 || v < lo - 1e-9) over = true;
    if (prev !== null) worst = Math.max(worst, Math.abs(v - prev));
    prev = v;
  }
  cases++; if (over) overshoot++; if (worst > 0.06) jumps++;
};
run([0, 50, 50, 66, 105], [0.44, 0.53, 0.46, 0.46, 0.48]);                  // the reported Arizona district: two polls on one day, then a gap
for (let t = 0; t < 2000; t++) {
  const n = 2 + Math.floor(rnd() * 8), xs = [], ys = [];
  for (let i = 0; i < n; i++) { xs.push(Math.floor(rnd() * 120)); ys.push(rnd() * 0.6); }
  run(xs, ys);
}
console.log(JSON.stringify({ cases, overshoot, jumps }));
"""


def test_trend_never_leaves_the_polls_and_never_jumps():
    out = subprocess.run(["node", "-e", HARNESS, str(ROOT / "app" / "static" / "js" / "race_polling.js")], capture_output=True, text=True, check=True).stdout
    assert out.strip() == '{"cases":2001,"overshoot":0,"jumps":0}'

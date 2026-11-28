"""Dependency advisory scan (CODEBASE_AUDIT.md Stage 13): asks the OSV database (https://api.osv.dev) about every `name==version` pin in constraints.txt and fails if any
package has an advisory that is not listed, with a reason, in scripts/osv_exceptions.txt. No credentials, no telemetry; the only data sent is package names and versions.

    python scripts/osv_scan.py [constraints.txt]
"""
from __future__ import annotations

import json
import sys
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXCEPTIONS = ROOT / "scripts" / "osv_exceptions.txt"


def read_pins(path: Path) -> list[tuple[str, str]]:
    pins = []
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if "==" in line:
            name, version = line.split("==", 1)
            pins.append((name.strip(), version.strip()))
    return pins


def read_exceptions(path: Path = EXCEPTIONS) -> dict[str, str]:
    """{advisory id: reason}. Every exception needs a reason after the id."""
    out = {}
    if path.exists():
        for line in path.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#"):
                advisory, _, reason = line.partition(" ")
                if not reason.strip():
                    raise ValueError(f"exception {advisory} needs a written reason")
                out[advisory] = reason.strip()
    return out


def query_osv(pins: list[tuple[str, str]]) -> dict[str, list[str]]:
    body = json.dumps({"queries": [{"package": {"name": n, "ecosystem": "PyPI"}, "version": v} for n, v in pins]}).encode("utf-8")
    request = urllib.request.Request("https://api.osv.dev/v1/querybatch", data=body, headers={"Content-Type": "application/json"})
    results = json.load(urllib.request.urlopen(request, timeout=60))["results"]
    return {f"{n}=={v}": [vuln["id"] for vuln in r.get("vulns", [])] for (n, v), r in zip(pins, results)}


def unresolved(findings: dict[str, list[str]], exceptions: dict[str, str]) -> dict[str, list[str]]:
    return {pkg: [i for i in ids if i not in exceptions] for pkg, ids in findings.items() if any(i not in exceptions for i in ids)}


def main(argv: list[str]) -> int:
    pins = read_pins(Path(argv[0]) if argv else ROOT / "constraints.txt")
    problems = unresolved(query_osv(pins), read_exceptions())
    for package, ids in sorted(problems.items()):
        print(f"ADVISORY {package}: {', '.join(ids)}")
    print(f"{len(pins)} pinned packages checked; {len(problems)} with unresolved advisories")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))

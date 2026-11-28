"""The Early Voting Map's coverage matrix: one human-readable line per U.S. jurisdiction (50 states + D.C.) saying what the stored files hold, how fresh each part is and what is missing
(improvements.txt, U.S. early voting expansion, stage A). It reads the already-published files only -- no network -- and is rewritten after each collector run to data/early_vote_coverage.txt.

A jurisdiction absent from a stored file is a COVERAGE OBSERVATION about that file, not proof the jurisdiction publishes nothing; a missing metric is a documented gap, never zero or an estimate.
"""
from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path

from app.services import early_vote_service as svc

JURISDICTIONS = (
    "AL AK AZ AR CA CO CT DE DC FL GA HI ID IL IN IA KS KY LA ME MD MA MI MN MS MO MT NE NV NH NJ NM NY NC ND OH OK OR PA RI SC SD TN TX UT VT VA WA WV WI WY".split()
)
OUT = Path(__file__).resolve().parent.parent.parent / "data" / "early_vote_coverage.txt"


def matrix(static: Path | None = None) -> list[dict]:
    """One dict per jurisdiction: civicAPI categories (with county count, party, snapshot date, status, stale), NBC (cast, party origin, status) and the 2022 baseline."""
    original = svc.STATIC
    if static is not None:
        svc.STATIC = static
        svc._cache.clear()
    try:
        civ = svc.early_vote_data()
        nbc = svc.nbc_data().get("states", {})
        base = svc.base_2022().get("states", {})
        official = svc.official_data().get("states", {}) if hasattr(svc, "official_data") else {}
        newest = civ.get("snapshotDate")
        rows = []
        for abbr in JURISDICTIONS:
            state_data = svc.state_data_for(abbr)
            categories = {}
            if state_data:
                fresh = svc.category_freshness(state_data, newest)
                for category, block in state_data["categories"].items():
                    bucket = svc.bucket(block.get("statewide") or {})
                    categories[category] = {"total": bucket["total"], "party_reported": bucket["party_reported"], "counties": len(block.get("counties") or {}), **fresh[category]}
            entry = nbc.get(abbr)
            profile = svc.county_party_profiles(abbr)
            off = official.get(abbr)
            official_note = None
            if off:
                used = svc.official_wins((civ.get("states") or {}).get(abbr), off)
                lag = [f"{c} {off['categories'][c]['snapshotDate']} vs civicAPI {((civ.get('states') or {}).get(abbr, {}).get('categories', {}).get(c) or {}).get('snapshotDate')}" for c in ("returned", "inperson") if c in off["categories"]]
                totals = {c: sum(b["statewide"].values()) for c, b in off["categories"].items()}
                official_note = {"used": used, "totals": totals, "dates": lag}
            rows.append({
                "state": abbr, "civicapi": categories or None,
                "nbc": {"cast": entry.get("cast"), "party_source": entry.get("party_source"), "status": entry.get("status", "ok"), "checkedAt": entry.get("checkedAt")} if entry else None,
                "official": official_note and {"asOf": off.get("asOf"), **official_note},
                "county_party_profile": {"counties": len(profile.get("counties") or {}), "asOfDate": profile.get("asOfDate"),
                                         "basis": profile.get("basis"), "scope": profile.get("scope"), "status": profile.get("status", "ok")} if profile else None,
                "baseline_2022": bool(svc._base_for(base.get(abbr), None, statewide=True)),
            })
        return rows
    finally:
        svc.STATIC = original
        svc._cache.clear()


def render(rows: list[dict], *, now: datetime | None = None) -> str:
    stamp = (now or datetime.now(timezone.utc)).strftime("%Y-%m-%d %H:%M UTC")
    lines = [f"Early Voting Map coverage -- {stamp}", "A '-' means the stored file has nothing for that item (a coverage observation, not proof the state publishes nothing).", ""]
    gaps = []
    for row in rows:
        civ, nbc, official = row["civicapi"], row["nbc"], row["official"]
        parts = []
        if civ:
            for category in ("requested", "returned", "inperson"):
                block = civ.get(category)
                if not block:
                    parts.append(f"{category}:-")
                    continue
                flags = ("party" if block["party_reported"] else "no-party") + (f"/{block['counties']}reg" if block["counties"] else "/statewide") + (f"/{block['status']}" if block["status"] != "ok" else "") + ("/official" if block.get("source") == "official" else "") + ("/STALE" if block["stale"] else "")
                parts.append(f"{category}:{block['total']:,}[{block['snapshotDate']}|{flags}]")
        else:
            parts.append("civicAPI:-")
            gaps.append(f"{row['state']}: not in civicAPI")
        parts.append(f"NBC:{nbc['cast']:,}[{nbc['party_source'] or 'no party'}{'|' + nbc['status'] if nbc['status'] != 'ok' else ''}]" if nbc and nbc.get("cast") is not None else "NBC:-")
        if official:
            totals = ", ".join(f"{c} {n:,}" for c, n in official["totals"].items())
            parts.append(f"official[{official['asOf'][:16]}]:{totals} -> " + ("USED" if official["used"] else "cross-check only (older than civicAPI: " + "; ".join(official["dates"]) + ")"))
        if row.get("county_party_profile"):
            profile = row["county_party_profile"]
            parts.append(f"county-party:{profile['counties']}[{profile['asOfDate']}|{profile['basis']}|{profile['scope']}|{profile['status']}]")
        parts.append("2022base:" + ("yes" if row["baseline_2022"] else "-"))
        if not civ and not nbc and not official:
            gaps.append(f"{row['state']}: no early-vote data in any stored source")
        lines.append(f"{row['state']}  " + "  ".join(parts))
    if gaps:
        lines += ["", "Gaps:"] + [f"  {gap}" for gap in gaps]
    return "\n".join(lines) + "\n"


def write(path: Path = OUT, static: Path | None = None) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(render(matrix(static)), encoding="utf-8")
    return path


if __name__ == "__main__":
    print(write())

"""The guard on published results files (owner, 2026-12-30): every list of vote shares adds up to 100, checked as the file is written.

`tidy` walks a results file and finds each list of shares. Where the figures miss 100 only by rounding, it restates them by largest remainder (from the
votes beside them when they have votes). Where they miss by more, or disagree with their own votes, rounding is not the cause -- a row is missing, or the
source divides by something else -- so nothing is changed and the list is reported: it is fixed in its builder (app/services/vote_shares.py has the rules).
`guard` is what ingestion/atomic_write.py calls; it never stops a file being published, it records what it could not put right in data/share_check.json.
"""
from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import NamedTuple

from app.services import vote_shares

log = logging.getLogger(__name__)

SHARE_KEYS = {"pct": "votes", "votePct": "votes", "vote_pct": "votes", "regionalPct": "regionalVotes"}
# (file name, start of the path inside it): lists whose shares are not meant to add to 100. Each one says why.
EXEMPT = {
    ("spain_election_results.json", "senate."): "a Spanish Senate voter marks several candidates: each share is of the voters, not of the other candidates",
}
REPORT = Path(__file__).resolve().parents[2] / "data" / "share_check.json"
TOLERANCE_UNITS = 1.01          # a stated share may differ from the one its votes give by one unit of its last decimal


def _is_number(value) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _places(values: list[float], scale: int) -> int:
    most = 4 if scale == 1 else 2
    for places in range(most + 1):
        if all(abs(value - round(value, places)) < 1e-9 for value in values):
            return places
    return most + 1          # unrounded figures: they add up as they are, and the page rounds them


def _check_rows(rows: list[dict], key: str) -> str | None:
    """Puts one list right where only rounding is wrong. Returns why it is still wrong, or None."""
    values = [row.get(key) for row in rows]
    if any(value is None for value in values):
        return None          # a share the source did not give: nothing to add up
    total = sum(values)
    if total <= 0:
        return None
    scale = 1 if max(values) <= 1.0001 and total <= 1.5 else 100
    percent = total * 100 / scale
    places = _places(values, scale)
    if places > (4 if scale == 1 else 2):
        return None if abs(percent - 100) < 0.01 else f"adds to {percent:.2f}"
    votes = [row.get(SHARE_KEYS[key]) for row in rows]
    target = scale * 10 ** places
    shown = [round(value * 10 ** places) for value in values]
    off = sum(shown) - target
    counted = all(_is_number(v) and v >= 0 for v in votes) and sum(votes) > 0
    if counted:
        exact = [v * scale / sum(votes) for v in votes]
        if any(abs(value - want) > TOLERANCE_UNITS * (10 ** -places) for value, want in zip(values, exact)):
            return f"disagrees with its own votes (adds to {percent:.2f})"
    elif abs(off) > math.ceil(len(rows) / 2):
        return f"adds to {percent:.2f}"
    if not off:
        return None
    if abs(off) > math.ceil(len(rows) / 2):
        return f"adds to {percent:.2f}"
    weights = {index: int(v) for index, v in enumerate(votes)} if counted else {index: n for index, n in enumerate(shown)}
    stated = vote_shares.shares(weights, places if scale == 100 else places - 2) if (scale == 100 or places >= 2) else None
    if stated is None:
        return f"adds to {percent:.2f}"
    for index, row in enumerate(rows):
        row[key] = stated[index] if scale == 100 else round(stated[index] / 100, places)
    return None


def _blocks(node, path: str):
    """(path, share key, rows) for every list of shares inside `node`. A row is a dict holding the share."""
    if isinstance(node, dict):
        for key in SHARE_KEYS:
            mapping = node.get(key)
            if isinstance(mapping, dict) and len(mapping) > 1 and all(_is_number(v) for v in mapping.values()):
                yield f"{path}{key}", key, (mapping, node.get("lists"))
        if len(node) > 1 and all(isinstance(v, dict) for v in node.values()):
            for key in SHARE_KEYS:
                if all(key in v and (v[key] is None or _is_number(v[key])) for v in node.values()):
                    yield path, key, list(node.values())
        for name, value in node.items():
            if name == "geometry" or not isinstance(value, (dict, list)):
                continue
            if isinstance(value, dict):
                yield from _blocks(value, f"{path}{name}.")
                continue
            total = _larger_total(node, value)
            if total:
                for key in SHARE_KEYS:
                    if all(isinstance(v, dict) and key in v for v in value):
                        yield f"{path}{name}.", key, OfTotal(value, total)
            else:
                yield from _list_blocks(value, f"{path}{name}.", node.get("none") if name == "candidates" else None)
    elif isinstance(node, list):
        yield from _list_blocks(node, path, None)


class OfTotal(NamedTuple):
    """A list that shows only some of the votes: its shares are of `total`, and the page adds the row for the rest."""

    rows: list
    total: float


def _larger_total(node: dict, value: list) -> float | None:
    """The total a list's shares are of, where the object holding it counts votes that have no row in it: `others_votes` / `blank_votes` beside the candidates, or a
    `valid_votes` / `totalValidVotes` above what the rows hold. None where the list is all there is."""
    if len(value) < 2 or not all(isinstance(v, dict) and _is_number(v.get("votes")) for v in value) or any(v.get("other") for v in value):
        return None
    listed = sum(v["votes"] for v in value)
    beside = sum(node[k] for k in ("others_votes", "blank_votes") if _is_number(node.get(k)))
    if beside:
        return listed + beside
    for key in ("valid_votes", "totalValidVotes"):
        valid = node.get(key)
        if _is_number(valid) and valid > listed:
            return valid
    return None


def _check_of_total(rows: list, key: str, total: float) -> str | None:
    values = [row.get(key) for row in rows]
    if any(value is None for value in values):
        return None
    scale = 1 if max(values) <= 1.0001 and sum(values) <= 1.5 else 100
    unit = 10 ** -min(_places(values, scale), 4 if scale == 1 else 2)
    if any(abs(row[key] - row["votes"] * scale / total) > TOLERANCE_UNITS * unit for row in rows):
        return f"disagrees with its votes out of {total:.0f}"
    return None


def _list_blocks(node: list, path: str, extra):
    """`extra`: a "none of the above" row kept beside the candidates, which is part of the same 100."""
    if len(node) > 1 and all(isinstance(v, dict) for v in node):
        for key in SHARE_KEYS:
            if all(key in v and (v[key] is None or _is_number(v[key])) for v in node):
                rows = node + ([extra] if isinstance(extra, dict) and key in extra else [])
                yield path, key, rows
    for index, value in enumerate(node):
        if isinstance(value, (dict, list)):
            yield from _blocks(value, f"{path}{index}.")


def tidy(data, name: str = "") -> list[str]:
    """Restates rounding-only misses in place; returns "path: why" for every list that is still not 100."""
    wrong = []
    for path, key, rows in _blocks(data, ""):
        if any(name == file and path.startswith(start) for file, start in EXEMPT):
            continue
        if isinstance(rows, OfTotal):
            why = _check_of_total(rows.rows, key, rows.total)
        elif isinstance(rows, tuple):          # {"pct": {key: share}} beside {"lists": {key: votes}}
            mapping, lists = rows
            votes = lists if isinstance(lists, dict) else {}
            as_rows = [{key: value, SHARE_KEYS[key]: v.get("votes") if isinstance(v := votes.get(entry), dict) else v} for entry, value in mapping.items()]
            why = _check_rows(as_rows, key)
            if why is None:
                for entry, row in zip(list(mapping), as_rows):
                    mapping[entry] = row[key]
        else:
            why = _check_rows(rows, key)
        if why:
            wrong.append(f"{path.rstrip('.') or key}: {why}")
    return wrong


def guard(data, name: str, report: Path | None = None) -> None:
    """tidy, then note (log and data/share_check.json) whatever is still wrong with this file. Never raises."""
    try:
        if "poll" in name:          # poll averages are published as the pollsters state them
            return
        wrong = tidy(data, name)
        report = report or REPORT
        try:
            known = json.loads(report.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            known = {}
        if not wrong and name not in known:
            return
        if wrong:
            log.warning("Shares that do not add to 100 in %s: %d list(s), first %s", name, len(wrong), wrong[0])
            known[name] = {"checked": datetime.now(timezone.utc).isoformat(timespec="seconds"), "lists": len(wrong), "first": wrong[:10]}
        else:
            known.pop(name, None)
        report.parent.mkdir(parents=True, exist_ok=True)
        report.write_text(json.dumps(known, indent=1), encoding="utf-8")
    except Exception:          # noqa: BLE001 -- a check never stops results being published
        log.exception("Share check failed for %s", name)

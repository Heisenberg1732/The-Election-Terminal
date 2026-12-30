"""Vote shares that add up to 100 (owner, 2026-12-30: a list whose percentages miss 100 is a bug, and it was to be the last time).

THE RULE. A share shown beside a candidate or party is that row's part of the votes for ALL the rows of the same list, worked out from the votes (`shares`), never
copied from a source that divides by something else (voters who turned out, so spoilt ballots are inside the total) or that rounds each figure on its own.
Where votes exist for somebody who has no row, the list is incomplete: add the row ("Others", "None of the above"), never scale the rest up to fill the gap.
A legal threshold that counts spoilt ballots (Serbia's majority of those who voted) keeps its own base in the code that calls the winner; only the display uses this.
"""
from __future__ import annotations

import re
import unicodedata

OTHER_VOTES = "Other votes"          # votes a source counted for somebody who has no row of their own (write-ins, a candidate not listed)
NEVADA_OPTION = "None of these candidates"      # a real choice on Nevada's statewide ballot, inside its percentages
# States whose own percentages divide by every ballot, blank ones included (and report blanks with the write-ins, so the two cannot be told apart):
# Hawaii, Maine, Massachusetts, New York, Vermont. There the shares are of the votes for the candidates listed; no "Other votes" row is made out of blanks
# unless the list gives the blank votes itself, so they can be told apart.
BLANKS_IN_SOURCE_TOTAL = {"15", "23", "25", "36", "50"}
NOT_VOTES_FOR_ANYONE = re.compile(r"^(blank|over|under|spoiled|void)[ -]?votes?$", re.I)      # a tally line a source lists beside the candidates
NOT_A_PERSON = re.compile(r"^eliminated (at|in|by) .*$", re.I)                              # a heading a scraped table left among the names
SUFFIXES = {"jr", "sr", "ii", "iii", "iv"}


def shares(votes: dict, places: int = 2) -> dict:
    """{key: percent of the votes listed}, to `places` decimals, adding to exactly 100 (largest remainder: the figures with the biggest cut-off part get the last
    hundredths). None for every key when nobody has a vote."""
    counts = {key: int(value or 0) for key, value in votes.items()}
    total = sum(counts.values())
    if total <= 0:
        return {key: None for key in counts}
    unit = 10 ** places
    target = 100 * unit
    whole = {key: value * target // total for key, value in counts.items()}
    order = sorted(counts, key=lambda key: (counts[key] * target % total, counts[key]), reverse=True)
    for key in order[: target - sum(whole.values())]:
        whole[key] += 1
    return {key: value / unit for key, value in whole.items()}


def restate(node):
    """Every count block inside `node` gets its percentages worked out again from its votes, in place: {"lists": {key: votes}} gets a matching "pct", and
    {"lists": {key: {"votes": ...}}} gets each entry's "pct". For figures carried over from an earlier run, which may have been stated on another base."""
    if isinstance(node, dict):
        lists = node.get("lists")
        if isinstance(lists, dict) and lists:
            values = list(lists.values())
            if all(isinstance(v, int) for v in values):
                node["pct"] = shares(lists)
            elif all(isinstance(v, dict) and isinstance(v.get("votes"), int) for v in values):
                stated = shares({key: entry["votes"] for key, entry in lists.items()})
                for key, entry in lists.items():
                    entry["pct"] = stated[key]
        for value in node.values():
            restate(value)
    elif isinstance(node, list):
        for value in node:
            restate(value)
    return node


def restate_rows(rows: list[dict], *, votes_key: str = "votes", pct_key: str = "pct", scale: float = 100) -> list[dict]:
    """Every row of one list gets its share of the votes in the list, on `scale` (100: percent, 1: a fraction), adding to exactly 100. Rows without vote counts keep
    their own shares, only rounded so that they add up: the caller says, by calling this, that these rows ARE the whole list."""
    if not rows:
        return rows
    if all(row.get(votes_key) is not None for row in rows):
        stated = shares({index: row[votes_key] for index, row in enumerate(rows)})
    elif all(row.get(pct_key) is not None for row in rows):
        stated = shares({index: round(row[pct_key] / scale * 10_000_000) for index, row in enumerate(rows)})
    else:
        return rows
    for index, row in enumerate(rows):
        if stated[index] is not None:
            row[pct_key] = round(stated[index] / 100 * scale, 4)
    return rows


def add_others(rows: list[dict], total: int, *, row: dict, votes_key: str = "votes", pct_key: str = "pct") -> list[dict]:
    """The list with the votes the official total holds beyond its rows as one more row (`row`, plus the figures), and every share restated. Run again, it
    replaces its own row, so the total is never counted twice."""
    rows = [r for r in rows if r.get("code", r.get("letter")) != row.get("code", row.get("letter"))]
    rest = total - sum(r.get(votes_key) or 0 for r in rows)
    if rest < 0:
        raise ValueError(f"the rows hold {-rest} votes more than the official total")
    if rest:
        rows.append({**row, votes_key: rest, pct_key: None})
    return restate_rows(rows, votes_key=votes_key, pct_key=pct_key)


# ---------- one list of candidates, as served ----------

def _name_parts(name: str) -> tuple[str, set[str]]:
    """(last name, every first name the row goes by): "Chi \"Charlie\" Nguyen" -> ("nguyen", {"chi", "charlie"})."""
    plain = "".join(c for c in unicodedata.normalize("NFKD", name) if not unicodedata.combining(c)).casefold()
    nicknames = set(re.findall(r'["\u201c(]([^"\u201d)]+)["\u201d)]', plain))
    words = [w for w in re.sub(r'["\u201c][^"\u201d]*["\u201d]|\([^)]*\)|[.,]', " ", plain).split() if w not in SUFFIXES]
    if not words:
        return plain, set()
    return words[-1], {words[0], *nicknames}


def _party(row: dict) -> str:
    return str(row.get("party") or "").casefold()[:3]          # "DEM" and "Democratic", "REP" and "Republican"


def _same_person(a: dict, b: dict) -> bool:
    last_a, first_a = _name_parts(a["name"])
    last_b, first_b = _name_parts(b["name"])
    if last_a != last_b or _party(a) != _party(b):
        return False
    return any(x == y or (min(len(x), len(y)) >= 3 and (x.startswith(y) or y.startswith(x))) for x in first_a for y in first_b)


def _merge_twice_listed(rows: list[dict]) -> list[dict]:
    """A person two feeds spelt two ways, counted twice: one row (the larger count), keeping whatever either row was marked. Two rows are taken for one person only
    when the names and party agree AND either their votes are identical or the list's shares add to more than the whole."""
    over = sum(row.get("vote_pct") or 0 for row in rows) > 1.005          # past what rounding can do
    kept: list[dict] = []
    for row in sorted(rows, key=lambda r: -(r.get("votes") or 0)):
        twin = next((k for k in kept if (over or (row.get("votes") and row.get("votes") == k.get("votes"))) and _same_person(k, row)), None)
        if twin is None:
            kept.append(row)
            continue
        for mark in ("winner", "advanced", "projected_winner", "projected_runoff", "incumbent", "math_clinched"):
            if row.get(mark):
                twin[mark] = row[mark]
        twin["photo_url"] = twin.get("photo_url") or row.get("photo_url")
    return [r for r in rows if any(r is k for k in kept)]


def _half_step(rows: list[dict]) -> float:
    """Half of the last digit the source writes its percentages to (at least one decimal of a percent), as a 0-1 share."""
    places = 1
    for row in rows:
        while places < 4 and row.get("vote_pct") and abs(row["vote_pct"] * 100 - round(row["vote_pct"] * 100, places)) > 1e-7:
            places += 1
    return 0.5 * 10 ** -places / 100


def _votes_without_a_row(rows: list[dict], tallies: int = 0) -> int | None:
    """How many votes the source's own total holds beyond the rows. The total is read from its shares (votes / share): each row allows a range for it, given the
    rounding, and the ranges must meet. None when they do not (or no shares are given), so nothing can be said; 0 when nobody is missing.
    `tallies` are the blank / over votes already dropped from the list: a total that counts them is not missing anybody for that."""
    half = _half_step(rows)
    counted = [(row["votes"], row["vote_pct"]) for row in rows if row.get("votes") and row.get("vote_pct")]
    if not counted:
        return None
    low = max(votes / (share + half) for votes, share in counted)
    high = min((votes / (share - half) for votes, share in counted if share > half), default=float("inf"))
    if low > high * 1.002:                                # a little slack: rows of one live count can be a moment apart
        return None
    votes, share = max(counted)
    total = min(max(votes / share, low), max(high, low))
    listed = sum(row.get("votes") or 0 for row in rows) + tallies
    allowed = 0.10 if len(rows) == 1 else 0.0005          # a lone name's stray write-ins leave it uncontested
    gap = round(total) - listed
    return gap if gap > total * allowed and low - listed > 0.5 else 0


def candidate_list(rows: list[dict], *, other: bool = True, state_fips: str | None = None) -> list[dict]:
    """The rows of one race in one place, each {"name", "party", "votes", "vote_pct" (0-1), ...}, so that the shares shown add to exactly 100 and nobody is counted twice:
    tally lines go, a person listed twice is one row, votes with no row of their own get one ("Other votes", last), and every share is worked out from the votes
    (never copied from the source: the votes are the fact shown beside the share).
    A list with no counts is left as it is."""
    dropped = [row for row in rows if NOT_VOTES_FOR_ANYONE.match(str(row.get("name") or "").strip())]
    rows = _merge_twice_listed([row for row in rows if not NOT_VOTES_FOR_ANYONE.match(str(row.get("name") or "").strip())
                                and not (NOT_A_PERSON.match(str(row.get("name") or "").strip()) and not row.get("votes"))])
    if not sum(row.get("votes") or 0 for row in rows):
        return rows
    if {str(row.get("name") or "").casefold() for row in rows} <= {"yes", "no"}:
        other = False                       # a ballot measure is Yes against No: blanks in a source's total are not a third side
    other = other and (state_fips not in BLANKS_IN_SOURCE_TOTAL or bool(dropped))      # with the blanks listed, what is still missing is votes
    unlisted = _votes_without_a_row(rows, sum(row.get("votes") or 0 for row in dropped)) if other else 0
    if unlisted:
        rows = [*rows, {"name": NEVADA_OPTION if state_fips == "32" else OTHER_VOTES, "party": None, "incumbent": False, "photo_url": None, "votes": unlisted, "vote_pct": None,
                        "is_final": all(row.get("is_final") for row in rows), "winner": False, "advanced": False, "withdrawn": False,
                        "projected_winner": False, "projected_runoff": False, "math_clinched": False, "other": True}]
    elif any(row.get("votes") is None for row in rows):
        return rows                             # a listed person's count is unknown and no total says what it is: the source's own shares stand
    stated = shares({index: row.get("votes") for index, row in enumerate(rows)})
    for index, row in enumerate(rows):
        row["vote_pct"] = None if row.get("votes") is None else stated[index] / 100
    return rows


def restate_leader(props: dict) -> None:
    """A map area's leader and margin, taken from the same list its card shows (`props["candidates"]` is a candidate_list)."""
    named = sorted((row for row in props.get("candidates") or [] if not row.get("other") and row.get("votes") and row.get("vote_pct") is not None),
                   key=lambda row: -row["votes"])
    if not named:
        return
    props["leading_vote_pct"] = named[0]["vote_pct"]
    if props.get("margin") is not None:
        props["margin"] = named[0]["vote_pct"] - named[1]["vote_pct"] if len(named) > 1 else None
    if props.get("leading_candidate") and props["leading_candidate"] not in {row["name"] for row in named}:      # the leader was one of a person's two rows
        props["leading_candidate"], props["leading_party"] = named[0]["name"], named[0].get("party")

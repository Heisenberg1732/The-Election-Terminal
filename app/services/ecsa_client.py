"""Client and pure parser for the Electoral Commission of South Australia's (ECSA)
results service, used for the South Australian House of Assembly election of
March 21, 2026 (final).

Source: https://result.ecsa.sa.gov.au/ -- an Angular page over a public JSON API
at https://apim-ecsa-production.azure-api.net/results-display/ (endpoints read from
the page's own script, then called directly, no key needed):

  GET ElectionDates                  -> every election with its date and status
  GET HAStatic/<date>                -> House of Assembly districts: enrolment,
                                        polling places, candidates with party and colour
  GET HAChange/<date>/<version>      -> results (version 0 = latest): per district
                                        polling-place, postal/early-vote and absent
                                        counts and the "finalDistribution" -- the
                                        preference distribution, round by round, whose
                                        round 0 is the district's first-preference total
                                        and whose last round shows who was elected

A district's first-preference votes are taken from round 0 of its distribution
(the complete count: ordinary + declaration + absent votes); the elected
candidate is the one the last round marks elected. Only the House of Assembly is
parsed; the Legislative Council (one statewide count) is not.
"""
from __future__ import annotations

import re
from collections import Counter

import requests

BASE = "https://apim-ecsa-production.azure-api.net/results-display"
HEADERS = {"User-Agent": "TheElectionTerminal/1.0 (election results map)"}


def _get(path: str):
    response = requests.get(f"{BASE}/{path}", headers=HEADERS, timeout=90)
    response.raise_for_status()
    return response.json()


def fetch_election_dates() -> list[dict]:
    return _get("ElectionDates")["elections"]


def fetch_static(date: str) -> dict:
    return _get(f"HAStatic/{date}")


def fetch_change(date: str, version: int = 0) -> dict:
    return _get(f"HAChange/{date}/{version}")


def person_name(raw: str) -> str:
    """'CASEY, Dan' / 'Dan CASEY' -> 'Dan Casey' (the AEC-style capitals become a name)."""
    raw = raw.strip()
    if "," in raw:
        surname, given = [p.strip() for p in raw.split(",", 1)]
    else:
        parts = raw.split()
        caps = [i for i, p in enumerate(parts) if p.isupper() and len(p) > 1]
        if caps:
            surname = " ".join(parts[caps[0]:])
            given = " ".join(parts[:caps[0]])
        else:
            surname, given = raw, ""
    def fix(token: str) -> str:
        if token.isupper():
            return token.title()
        if re.fullmatch(r"Mc[A-Z]+", token):
            return "Mc" + token[2:].title()
        return token
    surname = " ".join(fix(t) for t in surname.split())
    return f"{given} {surname}".strip()


def name_key(raw: str) -> str:
    return re.sub(r"[^a-z]+", " ", person_name(raw).casefold()).strip()


def parse_house_of_assembly(static: dict, change: dict) -> dict:
    """Normalised results: {"districts": {name: {...}}, "parties": {...}, "meta": {...}}."""
    parties: dict[str, dict] = {}
    districts: dict[str, dict] = {}
    results = {d["districtId"]: d for d in change["districts"]}
    for sd in static["districts"]:
        name = sd["districtName"]
        res = results.get(name)
        if res is None:
            raise ValueError(f"no results for district {name}")
        by_key = {}
        for c in sd["candidates"]:
            parties.setdefault(c["partyId"], {"name": c["partyName"], "color": c["colourCode"]})
            by_key[name_key(c["candidateName"])] = c
        rounds = res["finalDistribution"]
        first = {name_key(c["candidateName"]): c["progressiveTotal"] or 0 for c in rounds[0]["candidateResults"]}
        last = rounds[-1]
        formal = sum(first.values())
        candidates = []
        for key, votes in first.items():
            c = by_key.get(key)
            if c is None:
                raise ValueError(f"{name}: candidate {key!r} not in the static candidate list")
            elected = any(name_key(x["candidateName"]) == key and x["isElected"] for x in last["candidateResults"])
            candidates.append({
                "name": person_name(c["candidateName"]), "partyId": c["partyId"], "party": c["partyName"],
                "votes": votes, "pct": round(votes / formal * 100, 2) if formal else None, "elected": elected,
            })
        candidates.sort(key=lambda c: -c["votes"])
        elected = [c for c in candidates if c["elected"]]
        if len(elected) != 1:
            raise ValueError(f"{name}: {len(elected)} elected candidates")
        final = [
            {"name": person_name(x["candidateName"]), "partyId": by_key[name_key(x["candidateName"])]["partyId"],
             "votes": x["progressiveTotal"], "elected": x["isElected"]}
            for x in last["candidateResults"] if not x["isExcluded"] and x["progressiveTotal"] is not None
        ]
        final.sort(key=lambda x: -x["votes"])
        final_total = sum(x["votes"] for x in final)
        for x in final:
            x["pct"] = round(x["votes"] / final_total * 100, 2) if final_total else None
        districts[name] = {
            "name": name, "enrolment": sd["districtEnrolled"], "formal": formal,
            "informalDeclaration": res.get("informalDeclarationVotes"),
            "candidates": candidates, "winner": {"name": elected[0]["name"], "partyId": elected[0]["partyId"], "party": elected[0]["party"]},
            "finalCount": {"total": final_total, "rounds": len(rounds), "candidates": final},
            "decidedOn": "first preferences" if len(rounds) == 1 else "preferences",
        }
    seats = Counter(d["winner"]["partyId"] for d in districts.values())
    first_prefs: Counter = Counter()
    for d in districts.values():
        for c in d["candidates"]:
            first_prefs[c["partyId"]] += c["votes"]
    total = sum(first_prefs.values())
    return {
        "districts": districts,
        "parties": parties,
        "seats": dict(seats.most_common()),
        "firstPrefs": [{"partyId": p, "votes": v, "pct": round(v / total * 100, 2)} for p, v in first_prefs.most_common()],
        "formal": total,
        "meta": {
            "status": change.get("electionStatus"), "lastUpdated": change.get("lastUpdated"), "dataVersion": change.get("dataVersion"),
            "electionDate": change.get("electionDate"),
        },
    }

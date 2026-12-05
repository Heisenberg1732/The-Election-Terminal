"""Adds live results to app/static/data/alberta_referendum.json for Alberta's
October 19, 2026 referendum (ten questions) from Elections Alberta's results
pages -- see app/services/alberta_referendum_results_client.py for the source
and for what could not be verified before the vote.

For each question that has a results table, the question's `results` is set to
  {"yesVotes", "noVotes", "official", "divisions": {<normalized name>: {...}}}
which is the shape the map's Alberta panel already reads (it uses yesVotes and
noVotes). A question with no results page yet keeps `results: null` (the
panel then says results are not published); a question whose fetch fails keeps
whatever result it had.

The file's question wording is never touched (that is build_alberta_
referendum.py's job and is quoted verbatim from the orders in council).

A finalized file (`"finalized": true`, written by --finalize) is never refreshed again: the recurring updater leaves it exactly as it was.

Usage:
  python -m ingestion.build_alberta_referendum_results             # refresh unless finalized
  python -m ingestion.build_alberta_referendum_results --certified # replace a frozen file with the official results
  python -m ingestion.build_alberta_referendum_results --finalize  # one last fetch, then freeze the file as the final result
"""
from __future__ import annotations

import json
import re
from datetime import datetime, timezone
from pathlib import Path

import requests

from app.services import alberta_referendum_results_client as client
from ingestion.atomic_write import atomic_write_json

PATH = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "alberta_referendum.json"


# Divisions the results feed names differently from the 2017-boundary map file (Calgary-McCall was renamed Calgary-Bhullar-McCall).
DIVISION_ALIASES = {"calgarybhullarmccall": "calgarymccall"}


def normalize_division(name: str) -> str:
    key = re.sub(r"[^a-z0-9]+", "", name.lower())
    return DIVISION_ALIASES.get(key, key)


def result_json(result: client.QuestionResult) -> dict:
    return {
        "yesVotes": result.yes,
        "noVotes": result.no,
        "official": result.is_official,
        # voting areas reporting, summed over the divisions (a voting area counts once any of its questions has come in)
        "pollsReporting": sum(d.polls_reporting for d in result.divisions) if result.divisions and all(d.polls_reporting is not None for d in result.divisions) else None,
        "totalPolls": sum(d.total_polls for d in result.divisions) if result.divisions and all(d.total_polls is not None for d in result.divisions) else None,
        "divisions": {
            normalize_division(d.name): {"name": d.name, "yes": d.yes, "no": d.no, "pollsReporting": d.polls_reporting, "totalPolls": d.total_polls}
            for d in result.divisions
        },
    }


def apply_results(data: dict, results_by_question: dict[int, client.QuestionResult | None]) -> dict:
    """Return data with each question's results set from `results_by_question`
    (questions missing from it are left as they were)."""
    for q in data["questions"]:
        if q["number"] in results_by_question:
            r = results_by_question[q["number"]]
            if r is not None:
                q["results"] = result_json(r)
    have = [q for q in data["questions"] if q.get("results")]
    if have:
        data["status"] = "COMPLETE" if len(have) == len(data["questions"]) and all(q["results"]["official"] for q in have) else "COUNTING"
        data["resultsAsOf"] = datetime.now(timezone.utc).isoformat(timespec="seconds")
    return data


def apply_unofficial(data: dict, results: dict[int, client.QuestionResult], summary: client.UnofficialSummary) -> dict:
    """Set each question's unofficial result plus the feed's own reporting summary (voting areas/locations reporting across all questions).
    Question 10 is a choice between "Remain" and "Referendum", not Yes/No: its yes/no fields hold Option 1 and Option 2, and `options` says so."""
    apply_results(data, results)
    for q in data["questions"]:
        if q["category"] == "INDEPENDENCE" and q.get("results"):
            q["results"]["options"] = {"yes": "Remain in Canada", "no": "Begin the process toward a separation referendum"}
    data["status"] = "COUNTING"
    data["note"] = ("Held October 19, 2026. The results shown are unofficial, from Elections Alberta's results site, and the count is still in progress; "
                    "official results are due October 29, 2026. The 5 non-constitutional questions are non-binding on the government. Question 10 asks "
                    "Albertans to choose between remaining a province of Canada and having the government begin the legal process toward a binding "
                    "separation referendum; its results are listed as Remain and Referendum, not Yes and No.")
    data["resultsAsOf"] = summary.last_updated or datetime.now(timezone.utc).isoformat(timespec="seconds")
    data["pollsReporting"] = summary.polls_reporting
    data["totalPolls"] = summary.total_polls
    data["resultsSourceUrl"] = f"{client.UNOFFICIAL_BASE}/{client.UNOFFICIAL_EVENT}"
    return data


FINAL_NOTE = ("Held October 19, 2026. These are the final results as recorded by this app: Elections Alberta's unofficial count at {reporting} of {total} voting areas, "
              "frozen as of {as_of}; the official results Elections Alberta publishes later are not applied. The 5 non-constitutional questions are non-binding on the government. "
              "Question 10 asks Albertans to choose between remaining a province of Canada and having the government begin the legal process toward a binding separation referendum; "
              "its results are listed as Remain and Referendum, not Yes and No.")


def finalize(data: dict) -> dict:
    """Mark the file final and frozen: status COMPLETE, `finalized` true, and a note that says exactly what the numbers are (an unofficial count, with the voting areas reporting)."""
    data["status"] = "COMPLETE"
    data["finalized"] = True
    data["note"] = FINAL_NOTE.format(reporting=f"{data.get('pollsReporting'):,}" if data.get("pollsReporting") is not None else "all reporting", total=f"{data.get('totalPolls'):,}" if data.get("totalPolls") is not None else "all",
                                     as_of=data.get("resultsAsOf", "the last update"))
    return data


CERTIFIED_NOTE = ("Held October 19, 2026. Official results published by Elections Alberta (29 October, updated 6 November). The 5 non-constitutional questions are non-binding on "
                  "the government. Question 10 asks Albertans to choose between remaining a province of Canada and having the government begin the legal process toward a binding "
                  "separation referendum; its results are listed as Remain and Referendum, not Yes and No.")


def apply_certified(data: dict, official: dict[int, client.QuestionResult | None]) -> dict:
    """Every question replaced by Elections Alberta's official result (officialresults.elections.ab.ca). All ten questions must be there, each with all 87 electoral
    divisions adding up to the page's own total: anything less leaves nothing changed."""
    for q in data["questions"]:
        result = official.get(q["number"])
        if result is None or len(result.divisions) != 87 or (sum(d.yes for d in result.divisions), sum(d.no for d in result.divisions)) != (result.yes, result.no):
            raise RuntimeError(f"Question {q['number']}: no complete official result")
    for q in data["questions"]:
        before = q.get("results") or {}
        fresh = result_json(official[q["number"]])
        fresh["official"] = True      # the official results site; its pages do not repeat the word
        # every voting area is in the official count; the number of areas is the one the unofficial feed listed
        for key, division in fresh["divisions"].items():
            total = ((before.get("divisions") or {}).get(key) or {}).get("totalPolls")
            division["pollsReporting"] = division["totalPolls"] = total
        fresh["pollsReporting"] = fresh["totalPolls"] = before.get("totalPolls")
        if before.get("options"):
            fresh["options"] = before["options"]
        q["results"] = fresh
    data.update(status="COMPLETE", finalized=True, note=CERTIFIED_NOTE, pollsReporting=data.get("totalPolls"), resultsSourceUrl=client.BASE_URL,
                resultsAsOf=datetime.now(timezone.utc).isoformat(timespec="seconds"))
    return data


def certify() -> bool:
    with open(PATH, encoding="utf-8") as f:
        data = json.load(f)
    session = requests.Session()
    atomic_write_json(PATH, apply_certified(data, {q["number"]: client.fetch_question(q["number"], session) for q in data["questions"]}))
    print("Wrote Elections Alberta's official referendum results")
    return True


def main(finalize_now: bool = False) -> bool:
    """Write the file with whatever results exist: the official pages first (once published, October 29), otherwise Elections Alberta's
    unofficial results site. Returns whether any question had results. With finalize_now, freezes the file afterwards (see finalize)."""
    with open(PATH, encoding="utf-8") as f:
        data = json.load(f)
    if data.get("finalized"):
        print("Alberta referendum results are finalized; leaving the file as it is")
        return False
    session = requests.Session()
    found: dict[int, client.QuestionResult | None] = {}
    for q in data["questions"]:
        try:
            found[q["number"]] = client.fetch_question(q["number"], session)
        except requests.RequestException as exc:
            print(f"Question {q['number']}: official page fetch failed ({exc})")
    if any(found.values()):
        apply_results(data, found)
        if finalize_now:
            finalize(data)
        atomic_write_json(PATH, data)
        print(f"Wrote official Alberta referendum results for questions {[n for n, r in found.items() if r]}")
        return True
    try:
        unofficial = client.fetch_unofficial(session)
    except (requests.RequestException, ValueError) as exc:
        print(f"Unofficial results fetch failed ({exc}); keeping the previous file")
        return False
    if unofficial is None:
        print("No Alberta referendum results published yet")
        return False
    results, summary = unofficial
    apply_unofficial(data, results, summary)
    if finalize_now:
        finalize(data)
    atomic_write_json(PATH, data)
    print(f"Wrote unofficial Alberta referendum results for questions {sorted(results)} ({summary.polls_reporting}/{summary.total_polls} voting areas reporting)")
    return True


if __name__ == "__main__":
    import sys

    certify() if "--certified" in sys.argv else main(finalize_now="--finalize" in sys.argv)

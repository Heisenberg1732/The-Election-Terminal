"""Builds app/static/data/presidential_manifest.json: the source-backed manifest of the upcoming presidential elections added from the 2027 presidential plan
(Burundi, Kyrgyzstan, Timor-Leste, South Sudan).

Each event records country, event id, year, per-ROUND schedule with its date STATUS (a date is never invented; a runoff is only "if required"), poll hours where a
source gives them, the verified-or-not election rules (threshold / denominator / authority), the timeline, geography (what the map's units really are and what they
are not), the result-source discovery notes (including sources that must be REJECTED) and the sources themselves. `rulesVerified` marks whether the rules come
from the electoral authority's own text; the rest is taken from the named secondary sources and says so.

Hand-curated from the sources named in each event, retrieved 2026-10-20. Burundi's calendar was read from CENI's own 4-page PDF.

Usage: python -m ingestion.build_presidential_manifest
"""
from __future__ import annotations

from pathlib import Path

from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "presidential_manifest.json"
RETRIEVED = "2026-10-20"


def event(**kw) -> dict:
    kw.setdefault("worldYear", 2027)
    kw.setdefault("retrieved", RETRIEVED)
    kw.setdefault("rulesVerified", False)
    kw.setdefault("cities", True)
    return kw


def build() -> dict:
    events = [
        event(
            key="burundi", iso3="BDI", country="Burundi", flag="burundi.svg", title="Presidential Election", eventId="bi-2027-president",
            office="President", termYears=7, timezone="Africa/Bujumbura", clock="Gitega",
            rounds=[
                dict(id="ROUND1", label="First Round", date="2027-05-03", dateStatus="confirmed", dateNote="scheduled May 3, 2027",
                     note="CENI calendar: campaign April 10–30, 2027; results transmitted May 10; Constitutional Court proclamation May 18, 2027"),
                dict(id="RUNOFF", label="Runoff", date="2027-06-01", dateStatus="if required", dateNote="June 1, 2027, only if no candidate wins a majority",
                     note="CENI calendar: runoff campaign May 18–29; proclamation June 16; oath of office June 18, 2027"),
            ],
            pollHours=None, pollHoursNote="Polling hours are not stated in CENI's calendar.",
            rules=dict(threshold="two-round system: a second round is held if no candidate receives a majority in the first round",
                       denominator="valid votes (blank and invalid ballots are not candidate votes; their treatment is not verified from the Electoral Code text)",
                       authority="CENI conducts the vote; the Constitutional Court proclaims the results"),
            timeline=["Decree convening voters: by November 4, 2026", "Filing and approval of candidacies: after the decree (CENI calendar)",
                      "Campaign: April 10–30, 2027", "Election day: May 3, 2027", "Proclamation: May 18, 2027", "Runoff (if required): June 1, 2027"],
            geography=dict(label="Provinces", kind="Province", electoral=False, source="OpenStreetMap administrative boundaries (ODbL), clipped to the land outline",
                           note="Burundi reorganised its provinces in 2023; the units shown are whatever OpenStreetMap currently carries, not a verified CENI reporting roster. "
                                "Communes are not mapped and no result geography has been published."),
            resultSources=["CENI publishes results at https://www.ceniburundi.bi/; no machine-readable feed was found", "Constitutional Court proclamation"],
            status="schedule announced; candidacies not yet filed",
            sources=["https://www.ceniburundi.bi/calendrier-electoral-de-2027",
                     "https://www.ceniburundi.bi/wp-content/uploads/2026/05/CALENDRIER-ELECTORAL-2027-1.pdf",
                     "https://www.enca.com/news/burundi-president-named-ruling-party-candidate-2027-election"]),
        event(
            key="kyrgyzstan", iso3="KGZ", country="Kyrgyzstan", flag="kyrgyzstan.svg", title="Presidential Election", eventId="kg-2027-president",
            office="President", termYears=5, timezone="Asia/Bishkek", clock="Bishkek",
            rounds=[
                dict(id="ROUND1", label="First Round", date="2027-01-27", dateStatus="confirmed", dateNote="scheduled January 27, 2027",
                     note="Set by the constitutional-law amendment signed in 2026 (a Wednesday, a paid day off)"),
                dict(id="RUNOFF", label="Runoff", date=None, dateStatus="if required", dateNote="date set only if no candidate wins a majority",
                     note="The Constitution provides a second round between the top two candidates; its date is not published"),
            ],
            pollHours=None, pollHoursNote="Polling hours were not verified from the CEC's own timetable.",
            rules=dict(threshold="two-round system: a runoff between the two leading candidates if no candidate obtains a majority in the first round",
                       denominator="votes as the CEC counts them; against-all and invalid ballots are not verified for this election",
                       authority="Central Commission for Elections and Referenda (CEC)"),
            timeline=["Election day: January 27, 2027", "Runoff, if required: date not published"],
            geography=dict(label="Oblasts and cities", kind="Oblast", electoral=False, source="OpenStreetMap administrative boundaries (ODbL), clipped to the land outline",
                           note="Bishkek and Osh report separately from the oblasts and are separate units here; district and polling-station geography is not mapped."),
            resultSources=["CEC https://shailoo.gov.kg/", "ESS https://ess.shailoo.gov.kg/ru/ele — contains an entry labelled 'Test presidential election 2027': "
                           "its counts, candidates and percentages must NEVER be ingested"],
            status="schedule set; no candidate registered",
            sources=["https://en.wikipedia.org/wiki/2027_Kyrgyz_presidential_election", "https://shailoo.gov.kg/", "https://timesca.com/kyrgyzstan-moves-2027-presidential-election-to-january-27/"]),
        event(
            key="timor", iso3="TLS", country="Timor-Leste", flag="timor-leste.svg", title="Presidential Election", eventId="tl-2027-president",
            office="President", termYears=5, timezone="Asia/Dili", clock="Dili",
            rounds=[
                dict(id="ROUND1", label="First Round", date=None, dateStatus="expected", dateNote="date not yet set — expected in March 2027",
                     note="No STAE/CNE calendar was found; the March 2027 expectation comes from press reports"),
                dict(id="RUNOFF", label="Runoff", date=None, dateStatus="if required", dateNote="30 days after the first round, only if no candidate wins an absolute majority",
                     note="Per the amended presidential election law (2021), as cited by Wikipedia"),
            ],
            pollHours="7:00 a.m.–3:00 p.m.", pollHoursNote="By law (2021 amended presidential election law, as cited); everyone in the queue at 3 p.m. may vote.",
            rules=dict(threshold="absolute majority (50% + 1) wins; otherwise a runoff between the top two candidates 30 days later",
                       denominator="valid votes (blank and invalid ballots handling not verified)",
                       authority="STAE administers; the CNE supervises"),
            timeline=["First round: expected March 2027 (date not set)", "Runoff (if required): 30 days after the first round"],
            geography=dict(label="Municipalities", kind="Municipality", electoral=False, source="OpenStreetMap administrative boundaries (ODbL), clipped to the land outline",
                           note="Oecusse is a detached exclave. Administrative posts, sucos and polling centres are not mapped; overseas voting would be a separate bucket."),
            resultSources=["Confirm the current STAE/CNE election domain from government publications before building an adapter: the cne.tl homepage showed "
                           "old 2022 content and unrelated links on review and is NOT treated as an authoritative 2027 portal"],
            status="schedule expected; candidates announced, none approved",
            sources=["https://en.wikipedia.org/wiki/2027_East_Timorese_presidential_election", "https://timor-leste.gov.tl/?lang=en&p=52291&print=1"]),
        event(
            key="southsudan", iso3="SSD", country="South Sudan", flag="south-sudan.svg", title="Presidential Election", eventId="ss-2027-president", retrieved="2026-12-07",
            office="President", termYears=5, timezone="Africa/Juba", clock="Juba",
            rounds=[
                dict(id="ROUND1", label="First Round", date="2027-02-11", dateStatus="confirmed", dateNote="scheduled February 11, 2027",
                     note="Moved from December 22, 2026 by the National Elections Commission's revised timetable of November 14, 2026"),
                dict(id="RUNOFF", label="Runoff", date=None, dateStatus="if required", dateNote="within 60 days, only if no candidate wins over half of valid votes",
                     note="Between the two candidates with the most votes (National Elections Act, as cited)"),
            ],
            pollHours=None, pollHoursNote="Polling hours have not been published.",
            rules=dict(threshold="a candidate needs over half of the valid votes cast; otherwise a second round within 60 days between the top two",
                       denominator="valid votes cast",
                       authority="National Elections Commission (NEC)"),
            timeline=["Candidate nominations: December 14–20, 2026", "Final candidate list: January 18–21, 2027", "Election day: February 11, 2027"],
            geography=dict(label="States", kind="State", electoral=False, source="geoBoundaries gbOpen SSD ADM1 (reference geometry)",
                           note="The 10 states are navigation units; the administrative areas of Abyei, Ruweng and Greater Pibor are not drawn separately, and no result geography is published."),
            resultSources=["NEC https://www.nec.gov.ss/ (results portal not verified)"],
            status="scheduled; the NEC has not published a candidate list",
            sources=["https://www.aa.com.tr/en/africa/south-sudan-s-long-awaited-elections-delayed-again-as-nec-sets-feb-11-2027-poll-date/4125040",
                     "https://africa.dailynewsegypt.com/south-sudan-postpones-1st-general-election-to-february-2027/",
                     "https://en.wikipedia.org/wiki/2027_South_Sudanese_general_election"]),
    ]
    return {"generated": RETRIEVED, "events": events}


def main() -> None:
    manifest = build()
    atomic_write_json(OUT, manifest)
    print(f"Wrote {len(manifest['events'])} presidential events")


if __name__ == "__main__":
    main()

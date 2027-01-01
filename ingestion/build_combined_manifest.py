"""Builds app/static/data/combined_manifest.json: the source-backed manifest of the COMBINED presidential + national-legislative countries of the 2027 plan
(Libya, Kenya, Argentina, Guatemala, Palestine). One country UI with separate election contexts (El Salvador's President/Legislative pattern): each event lists its
OFFICES -- a presidential one (with rounds, rules, candidates file) and a legislative one (one or more chambers, each with its seat TIERS and parties file) -- and each
office has its OWN schedule and date STATUS: the two ballots are never assumed to share a day, boundaries or result.

A date is never invented: `confirmed` (fixed by law or an official decree), `announced`, `expected`, `unconfirmed`. A seat count the sources do not give is null.
Overseas voting is recorded per office as the source states it -- an overseas ballot is not an overseas territory, and it is never added a second time to
the domestic districts it may already be assigned to. Hand-curated from the sources named in each event, retrieved 2026-10-20.

Usage: python -m ingestion.build_combined_manifest
"""
from __future__ import annotations

from pathlib import Path

from ingestion.atomic_write import atomic_write_json

OUT = Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "combined_manifest.json"
RETRIEVED = "2026-10-20"


def office_president(**kw) -> dict:
    kw.setdefault("id", "PRESIDENT")
    kw.setdefault("kind", "presidential")
    kw.setdefault("label", "Presidential Election")
    return kw


def office_legislative(chambers: list[dict], **kw) -> dict:
    kw.setdefault("id", "LEGISLATIVE")
    kw.setdefault("kind", "legislative")
    kw.setdefault("label", "Legislative Election")
    return dict(chambers=chambers, **kw)


# Argentina's seats up on 24 October 2027, by province (ISO 3166-2). Deputies: half the Chamber, the class elected in 2023; checked 1 January 2027 against the
# seat table in the election article and against the 2025 results (2025's seats + these = each province's total). Senate: the eight provinces whose three
# senators' terms end on 9 December 2027, per the Senate's own member list (senado.gob.ar, open data).
ARGENTINA_DEPUTIES = {"AR-A": 4, "AR-B": 35, "AR-C": 12, "AR-D": 2, "AR-E": 4, "AR-F": 3, "AR-G": 4, "AR-H": 3, "AR-J": 3, "AR-K": 2, "AR-L": 2, "AR-M": 5, "AR-N": 4, "AR-P": 3, "AR-Q": 2, "AR-R": 3, "AR-S": 10, "AR-T": 5, "AR-U": 3, "AR-V": 3, "AR-W": 4, "AR-X": 9, "AR-Y": 3, "AR-Z": 2}
ARGENTINA_SENATE = {"AR-K": 3, "AR-U": 3, "AR-X": 3, "AR-W": 3, "AR-L": 3, "AR-M": 3, "AR-S": 3, "AR-T": 3}


def office_chamber(chamber: str, label: str, seats: dict, total: int, **kw) -> dict:
    return dict(id=chamber, kind="legislative", label=label, title=f"{label} Election", unitSeats=seats, seatsContested=sum(seats.values()), totalMembership=total,
                parties=f"com_argentina_{chamber.lower()}_parties.json", **kw)


def rounds(first: dict, runoff: dict) -> list[dict]:
    return [dict(id="ROUND1", label="First Round", **first), dict(id="RUNOFF", label="Runoff", **runoff)]


def build() -> dict:
    events = [
        dict(
            key="libya", iso3="LBY", country="Libya", flag="libya.svg", timezone="Africa/Tripoli", clock="Tripoli", worldYear=2027, yearStatus="unconfirmed",
            geography=dict(label="Districts", kind="District", electoral=False, source="OpenStreetMap admin_level 4 relations with ISO 3166-2 codes (ODbL)",
                           note="OpenStreetMap shows 23 district-level units; the roster HNEC would report by is not verified. Not electoral constituencies."),
            offices=[
                office_president(
                    title="Presidential Election", dateStatus="unconfirmed", date=None, dateNote="date not confirmed — no 2027 national decree verified",
                    rounds=rounds(dict(date=None, dateStatus="unconfirmed", dateNote="date not confirmed"),
                                  dict(date=None, dateStatus="if required", dateNote="only if the applicable law requires a runoff — not verified")),
                    candidates=True, overseas="Overseas and displaced voting: not verified; none assumed"),
            ],
            sources=["https://hnec.ly/", "https://en.wikipedia.org/wiki/Next_Libyan_parliamentary_election", "https://en.wikipedia.org/wiki/Next_Libyan_presidential_election"],
            note="Historical 2021 candidate lists and results belong to a cancelled event and are not used."),
        dict(
            key="kenya", polls=True, iso3="KEN", country="Kenya", flag="kenya.svg", timezone="Africa/Nairobi", clock="Nairobi", worldYear=2027,
            geography=dict(label="Counties", kind="County", electoral=False, source="OpenStreetMap admin_level 4 relations with ISO 3166-2 codes (ODbL)",
                           note="The 47 counties serve the presidential county-spread condition, county women representatives and Senate seats; National Assembly constituencies are not mapped."),
            offices=[
                office_president(
                    title="Presidential Election", dateStatus="confirmed", date="2027-08-10", dateNote="scheduled August 10, 2027",
                    rounds=rounds(dict(date="2027-08-10", dateStatus="confirmed", dateNote="scheduled August 10, 2027"),
                                  dict(date=None, dateStatus="if required", dateNote="only if no candidate wins over 50% nationally and 25% in 24 of 47 counties")),
                    candidates=True,
                    rules="to win in the first round: over 50% nationally AND at least 25% in more than half (24) of the 47 counties",
                    overseas="Kenyans abroad vote for President only (historical IEBC guidance; revalidate for 2027)"),
            ],
            sources=["https://www.iebc.or.ke/", "https://en.wikipedia.org/wiki/2027_Kenyan_general_election"],
            note="County governors and county assemblies are outside this task."),
        dict(
            key="argentina", polls=True, iso3="ARG", country="Argentina", flag="argentina.svg", timezone="America/Argentina/Buenos_Aires", clock="Buenos Aires", worldYear=2027,
            geography=dict(label="Provinces", kind="Province", electoral=True, source="OpenStreetMap admin_level 4 relations with ISO 3166-2 codes (ODbL)",
                           note="The 23 provinces and the Autonomous City of Buenos Aires are the national electoral districts."),
            offices=[
                office_president(
                    title="Presidential Election", dateStatus="confirmed", date="2027-10-24", dateNote="scheduled October 24, 2027",
                    rounds=rounds(dict(date="2027-10-24", dateStatus="confirmed", dateNote="scheduled October 24, 2027"),
                                  dict(date=None, dateStatus="if required", dateNote="only unless a ticket wins over 45%, or 40% with a 10-point lead (affirmative valid votes)")),
                    candidates=True, rules="more than 45% of affirmative valid votes, or at least 40% with a lead of more than ten points; a ticket is one contest",
                    overseas="Residents abroad vote for President in their consulate; ballots are not a separate constituency"),
                office_chamber("DEPUTIES", "Chamber of Deputies", ARGENTINA_DEPUTIES, 257, dateStatus="confirmed", date="2027-10-24", dateNote="scheduled October 24, 2027",
                               mechanism="D'Hondt proportional by province, 3% threshold of the province's registered voters"),
                office_chamber("SENATE", "Senate", ARGENTINA_SENATE, 72, dateStatus="confirmed", date="2027-10-24", dateNote="scheduled October 24, 2027",
                               mechanism="in each province voting: two seats to the first list, one to the second"),
            ],
            sources=["https://www.argentina.gob.ar/dine", "https://en.wikipedia.org/wiki/2027_Argentine_general_election",
                     "https://en.wikipedia.org/wiki/2025_Argentine_legislative_election", "https://www.senado.gob.ar/micrositios/DatosAbiertos/ExportarListadoSenadores/json"],
            note="Provincial executive and legislative contests and PARLASUR are not included."),
        dict(
            key="guatemala", polls=True, iso3="GTM", country="Guatemala", flag="guatemala.svg", timezone="America/Guatemala", clock="Guatemala City", worldYear=2027,
            geography=dict(label="Departments", kind="Department", electoral=True, source="OpenStreetMap admin_level 4 relations with ISO 3166-2 codes (ODbL)",
                           note="Distrito Central and the rest of Guatemala department are separate district-list districts; they are drawn here as one department."),
            offices=[
                office_president(
                    title="Presidential Election", dateStatus="expected", date=None, dateNote="date not yet set — TSE's preliminary calendar expects June 2027",
                    rounds=rounds(dict(date=None, dateStatus="expected", dateNote="expected June 2027 (preliminary TSE calendar)"),
                                  dict(date=None, dateStatus="if required", dateNote="expected August 2027, only if no ticket wins an absolute majority")),
                    candidates=True, overseas="Overseas voters vote for President and Vice-President (TSE framework)"),
            ],
            sources=["https://www.tse.org.gt/", "https://en.wikipedia.org/wiki/2027_Guatemalan_general_election"],
            note="Municipal and PARLACEN contests in the same TSE files are not included."),
        dict(
            key="palestine", polls=True, iso3="PSE", country="Palestine", flag="palestine.svg", timezone="Asia/Hebron", clock="Ramallah", worldYear=2027,
            geography=dict(label="Governorates", kind="Governorate", electoral=False, source="geoBoundaries gbOpen PSE ADM2 (reference geometry only)",
                           note="Reference geography only: governorate returns, if published, are breakdowns of a national result, not local MP races."),
            offices=[
                office_president(
                    title="Presidential Election", dateStatus="announced", date="2027-09-11", dateNote="announced for September 11, 2027 (decree of October 10, 2026)",
                    rounds=rounds(dict(date="2027-09-11", dateStatus="announced", dateNote="announced for September 11, 2027"),
                                  dict(date=None, dateStatus="if required", dateNote="runoff provisions not verified")),
                    candidates=True, overseas="Overseas voting: not verified; no diaspora votes assumed"),
            ],
            sources=["https://president.ps/Eng/NewsPage/493202", "https://www.elections.ps/tabid/288/language/en-US/Default.aspx",
                     "https://en.wikipedia.org/wiki/2027_Palestinian_legislative_election"],
            note="The 2006 seat model is not copied; Hamas's and Fatah's seat counts shown are the outgoing 2006 Council's."),
    ]
    for e in events:
        e["retrieved"] = RETRIEVED
        e["rulesVerified"] = False
    return {"generated": RETRIEVED, "events": events}


def main() -> None:
    manifest = build()
    atomic_write_json(OUT, manifest)
    print(f"Wrote {len(manifest['events'])} combined events")


if __name__ == "__main__":
    main()

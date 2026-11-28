"""Builds app/static/data/legislative_manifest.json: the source-backed election manifest for the upcoming national legislative elections added from the
2027 parliamentary plan (Mexico, UAE, Greece, Montenegro, Fiji, Papua New Guinea, Angola, Lesotho, Finland).

Each event records country, chamber, event id, year, date and DATE STATUS (confirmed / deadline / window / expected -- a date is never invented to enable a
country), seats contested, geography (what the map's units really are -- reference/navigation units vs. seat-allocating districts), the seat TIERS (every
category of membership: constituency, list, compensatory, appointed, ...; seats the sources do not give are null, never guessed), and its sources.

Hand-curated facts (dates, tier structure) come from the sources named in each event, retrieved 2026-10-20 -- they are not immutable constants and
`rulesVerified: false` marks structure taken from a historical baseline that still needs the target event's own legal text. Counts that a public table
supplies are computed here from that table: Mexico's federal districts per state, Lesotho's constituencies per district, Greece's constituency seats.

Usage: python -m ingestion.build_legislative_manifest
"""
from __future__ import annotations

import re
from pathlib import Path

from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "legislative_manifest.json"
RETRIEVED = "2026-10-20"


def mexico_districts_by_state() -> dict[str, int]:
    """{state: federal districts since 2023} from Wikipedia's "Federal electoral districts of Mexico" evolution table (300 in all)."""
    text = fetch_wikitext("Federal electoral districts of Mexico") or ""
    out = {}
    for m in re.finditer(r"^\|\s*([^\n|]+?)\s*\n\|\|?\s*(?:[\d']+\s*\|\|\s*){5}(\d+)\s*$", text, re.M):
        name = re.sub(r"\s*\(Federal District\)", "", m.group(1)).strip()
        if "Chamber" not in name:
            out[name] = int(m.group(2))
    return out


def lesotho_constituencies_by_district() -> dict[str, int]:
    """{district: constituencies} counted from the numbered constituency tables under each district heading (80 in all)."""
    text = fetch_wikitext("Constituencies of Lesotho") or ""
    out = {}
    for block in re.split(r"^=== ", text, flags=re.M)[1:]:
        name = block.split(" ===")[0].strip()
        count = len(re.findall(r"^! scope=row \| \d+\s*$", block, re.M))
        if count:
            out[name] = count
    return out


def greece_constituency_seats() -> tuple[int, int]:
    """(constituencies, seats) from the constituency table of Wikipedia's "List of parliamentary constituencies of Greece"."""
    text = fetch_wikitext("List of parliamentary constituencies of Greece") or ""
    rows = re.findall(r"^\|align=\"left\"\|\[\[[^\n]*\n\|[\d,]+\n\|(\d+)\n", text, re.M)
    return len(rows), sum(int(r) for r in rows)


POLLED = ("finland", "mexico")        # events whose Wikipedia article has a polling page (app/services/legislature_polling_client.py)


def event(**kw) -> dict:
    kw.setdefault("polls", kw.get("key") in POLLED)
    kw.setdefault("worldYear", 2027)
    kw.setdefault("rulesVerified", False)
    kw.setdefault("retrieved", RETRIEVED)
    return kw


def uk_events() -> list[dict]:
    """The United Kingdom's 2027 devolved election: the Northern Ireland Assembly (opened from the 2027 United Kingdom map, parent "GBR")."""
    return [event(
        key="uk_ni", iso3="GBR", parent="GBR", provinceId="northern_ireland", country="Northern Ireland", flag="uk.svg",
        chamber="Northern Ireland Assembly", title="Assembly Election", eventId="gb-ni-2027-assembly", year=2027, dateStatus="deadline", date=None,
        dateNote="no later than May 6, 2027", seatsContested=90, totalMembership=90, timezone="Europe/London", clock="Belfast",
        geography=dict(label="Assembly constituencies", kind="Assembly constituency", electoral=True,
                       source="ONS Westminster parliamentary constituencies (December 2019), the 18 Northern Ireland constituencies the Assembly also uses",
                       note="Each constituency elects five MLAs by single transferable vote and is coloured by the party holding most of its seats (grey when tied)."),
        unitSeats=None, tiers=[dict(name="Assembly constituencies", seats=90, mechanism="single transferable vote, five members per constituency", scope="18 constituencies", status="not yet elected")],
        seatNote="The statutory deadline is 6 May 2027; the date is not yet fixed.", outgoingLabel="Sitting Assembly", unitsColoured=True,
        sources=["https://en.wikipedia.org/wiki/Next_Northern_Ireland_Assembly_election", "https://en.wikipedia.org/wiki/7th_Northern_Ireland_Assembly"])]


def build() -> dict:
    mx = mexico_districts_by_state()
    ls = lesotho_constituencies_by_district()
    gr_n, gr_seats = greece_constituency_seats()
    if sum(mx.values()) != 300:
        raise RuntimeError(f"Mexico districts: {len(mx)} states, {sum(mx.values())} districts")
    if sum(ls.values()) != 80:
        raise RuntimeError(f"Lesotho constituencies: {ls}")
    events = [
        event(
            key="mexico", iso3="MEX", country="Mexico", flag="mexico.svg", chamber="Chamber of Deputies", title="Chamber of Deputies Election",
            eventId="mx-2027-chamber", year=2027, dateStatus="confirmed", date="2027-06-06", dateNote="scheduled June 6, 2027",
            seatsContested=500, totalMembership=500, timezone="America/Mexico_City", clock="Mexico City",
            geography=dict(label="States", kind="State", electoral=False, source="OpenStreetMap admin_level 4 (ODbL), clipped to the land outline",
                           note="The 32 states are navigation units. The 300 single-member federal districts are not mapped: INE's district boundaries were not fetched."),
            unitSeats=mx, unitSeatsLabel="single-member federal districts (2023 districting)",
            tiers=[dict(name="Single-member federal districts", seats=300, mechanism="plurality (one deputy per district)", scope="300 federal districts, counted per state",
                        status="not yet elected"),
                   dict(name="Proportional representation", seats=200, mechanism="party lists by circumscription (INE allocation)",
                        scope="multi-state circumscriptions (not mapped)", status="not yet elected")],
            seatNote="The Senate is not elected in 2027. Coalition ballots and the 300 + 200 split follow INE's allocation rules; a coalition candidate is counted once.",
            outgoingLabel="Outgoing Chamber of Deputies",
            sources=["https://ine.mx/elecciones-2027/", "https://en.wikipedia.org/wiki/2027_Mexican_legislative_election"]),
        event(
            key="uae", iso3="ARE", country="United Arab Emirates", flag="uae.svg", chamber="Federal National Council", title="Federal National Council Election",
            eventId="ae-2027-fnc", year=2027, dateStatus="deadline", date=None, dateNote="date not yet set — due by October 2027",
            seatsContested=20, totalMembership=40, timezone="Asia/Dubai", clock="Abu Dhabi",
            geography=dict(label="Emirates", kind="Emirate", electoral=True, source="OpenStreetMap admin_level 4 (ODbL), clipped to the land outline",
                           note="Each emirate is one electoral college; voters are an appointed electoral college, not the whole citizenry."),
            unitSeats={"Abu Dhabi": 4, "Dubai": 4, "Sharjah": 3, "Ras al-Khaimah": 3, "Ajman": 2, "Fujairah": 2, "Umm al-Quwain": 2},
            unitSeatsLabel="elected seats (electoral college)",
            tiers=[dict(name="Elected members", seats=20, mechanism="single non-transferable vote in seven emirate electoral colleges",
                        scope="7 emirates (4/4/3/3/2/2/2)", status="not yet elected"),
                   dict(name="Appointed members", seats=20, mechanism="appointed by the rulers of the emirates", scope="by emirate", status="names not available")],
            seatNote="Not a party contest: candidates stand individually. Appointed members are neither votes won nor a party list.",
            outgoingLabel=None, noParties=True,
            sources=["https://www.mfnca.gov.ae/en/areas-of-focus/organizing-fnc-elections", "https://en.wikipedia.org/wiki/2027_Emirati_parliamentary_election"]),
        event(
            key="greece", iso3="GRC", country="Greece", flag="greece.svg", chamber="Hellenic Parliament", title="Hellenic Parliament Election",
            eventId="gr-2027-parliament", year=2027, dateStatus="expected", date=None, dateNote="date not yet set — expected in spring 2027",
            seatsContested=300, totalMembership=300, timezone="Europe/Athens", clock="Athens",
            geography=dict(label="Regions", kind="Region", electoral=False, source="OpenStreetMap admin_level 5 (ODbL), clipped to the land outline",
                           note=f"The 13 regions are navigation units; the {gr_n} electoral constituencies are not mapped."),
            unitSeats=None,
            tiers=[dict(name="Constituency seats", seats=gr_seats, mechanism="party lists with preference votes by constituency", scope=f"{gr_n} constituencies",
                        status="not yet elected"),
                   dict(name="State Deputies (nationwide)", seats=300 - gr_seats, mechanism="nationwide list", scope="one nationwide constituency", status="not yet elected")],
            seatNote="Any majority bonus is not added here: the formula for the target election has not been verified.",
            outgoingLabel="Outgoing Parliament",
            sources=["https://www.ypes.gr/en/Elections/national-elections/elections-results", "https://www.hellenicparliament.gr/en/vouleftes"]),
        event(
            key="montenegro", iso3="MNE", country="Montenegro", flag="montenegro.svg", chamber="Parliament", title="Parliamentary Election",
            eventId="me-2027-parliament", year=2027, dateStatus="deadline", date=None, dateNote="date not yet set — due before June 30, 2027",
            seatsContested=81, totalMembership=81, timezone="Europe/Podgorica", clock="Podgorica",
            geography=dict(label="Municipalities", kind="Municipality", electoral=False, source="OpenStreetMap admin_level 6 (ODbL), clipped to the land outline",
                           note="Montenegro elects its whole Parliament in one nationwide constituency; municipalities are reference units for local vote patterns, never seat districts."),
            unitSeats=None,
            tiers=[dict(name="Nationwide list seats", seats=81, mechanism="proportional representation, one nationwide constituency (lists and coalitions)",
                        scope="national", status="not yet elected")],
            seatNote="There is no constituency-versus-leveling split. Minority lists follow the electoral law's own rules.",
            outgoingLabel="Outgoing Parliament",
            sources=["https://www.dik.co.me/dik-izbori", "https://www.skupstina.me/en/mps/distribution-of-seats"]),
        event(
            key="fiji", iso3="FJI", country="Fiji", flag="fiji.svg", chamber="Parliament", title="Parliamentary Election",
            eventId="fj-2026-27-parliament", year=2027, yearStatus="unverified", dateStatus="window", date=None,
            dateNote="date not yet set — legally due between August 7, 2026 and February 6, 2027",
            seatsContested=55, totalMembership=55, timezone="Pacific/Fiji", clock="Suva", projectionRotate=[-180, 0],
            geography=dict(label="Divisions", kind="Division", electoral=False, source="OpenStreetMap admin_level 4 (ODbL), clipped to the land outline",
                           note="Fiji has used one nationwide constituency; the divisions are reference units only."),
            unitSeats=None,
            tiers=[dict(name="Nationwide seats", seats=55, mechanism="open-list proportional representation in one nationwide constituency (historical baseline)",
                        scope="national", status="not yet elected")],
            seatNote="Rules for the target event are not verified (a historical baseline is shown); no local MPs are implied by the divisions.",
            outgoingLabel="Outgoing Parliament",
            sources=["https://www.feo.org.fj/", "https://fijisun.com.fj/news/nation/government-publishes-key-election-timelines-for-20262027"]),
        event(
            key="png", iso3="PNG", country="Papua New Guinea", flag="papua-new-guinea.svg", chamber="National Parliament", title="National Parliament Election",
            eventId="pg-2027-parliament", year=2027, dateStatus="expected", date=None, dateNote="date not yet set — expected in 2027",
            seatsContested=None, totalMembership=None, timezone="Pacific/Port_Moresby", clock="Port Moresby",
            geography=dict(label="Provinces", kind="Province", electoral=False, source="OpenStreetMap admin_level 4 (ODbL), clipped to the land outline",
                           note="Open electorates are inside provinces; each province also elects one Regional member. Electorate boundaries are not mapped (the roster is under review)."),
            unitSeats=None,
            tiers=[dict(name="Open electorates", seats=None, mechanism="limited preferential voting, one member each", scope="open electorates within provinces",
                        status="roster pending boundary review"),
                   dict(name="Regional (provincial) electorates", seats=None, mechanism="limited preferential voting, one member per province", scope="provinces",
                        status="roster pending boundary review")],
            seatNote="Open and Regional seats are overlapping parliamentary seat categories in one chamber, counted once each; there is no party list.",
            outgoingLabel="Outgoing Parliament",
            sources=["https://www.pngec.gov.pg/", "https://en.wikipedia.org/wiki/Next_Papua_New_Guinean_general_election"]),
        event(
            key="angola", iso3="AGO", country="Angola", flag="angola.svg", chamber="National Assembly", title="National Assembly Election",
            eventId="ao-2027-assembly", year=2027, dateStatus="expected", date=None, dateNote="date not yet set — expected in 2027",
            seatsContested=220, totalMembership=220, timezone="Africa/Luanda", clock="Luanda",
            geography=dict(label="Provinces", kind="Province", electoral=False, source="OpenStreetMap admin_level 4 (ODbL), clipped to the land outline",
                           note="OpenStreetMap shows 19 provinces; Angola now has 21, so two are missing from this geography. Seat allocation by province is not verified."),
            unitSeats=None,
            tiers=[dict(name="National constituency seats", seats=130, mechanism="closed party lists, one national constituency (historical allocation)", scope="national",
                        status="not yet elected"),
                   dict(name="Provincial constituency seats", seats=90, mechanism="closed party lists by province (historical allocation)", scope="provinces",
                        status="not yet elected")],
            seatNote="The same ballot feeds both components; national votes are not doubled. The 130 + 90 split is the historical allocation, not verified for 2027.",
            outgoingLabel="Outgoing National Assembly", noPresidential=True,
            sources=["https://www.cne.ao/", "https://en.wikipedia.org/wiki/2027_Angolan_general_election"]),
        event(
            key="lesotho", iso3="LSO", country="Lesotho", flag="lesotho.svg", chamber="National Assembly", title="National Assembly Election",
            eventId="ls-2027-assembly", year=2027, dateStatus="deadline", date=None, dateNote="date not yet set — due by October 2027",
            seatsContested=120, totalMembership=120, timezone="Africa/Maseru", clock="Maseru",
            geography=dict(label="Districts", kind="District", electoral=False, source="OpenStreetMap admin_level 5 (ODbL), clipped to the land outline",
                           note="The 10 districts group the 80 constituencies (counted from the IEC's constituency list); constituency boundaries are not mapped."),
            unitSeats=ls, unitSeatsLabel="constituencies (2022 demarcation)",
            tiers=[dict(name="Constituency seats", seats=80, mechanism="first past the post", scope="80 constituencies in 10 districts", status="not yet elected"),
                   dict(name="Compensatory proportional seats", seats=40, mechanism="national list seats linked to the overall result (not a separate ballot)",
                        scope="national", status="not yet elected")],
            seatNote="The 40 PR seats compensate the constituency result; they are not Japan-style independent parallel seats. Postponed or vacant seats stay pending.",
            outgoingLabel="Outgoing National Assembly",
            sources=["https://iec.org.ls/constituencies/", "https://iec.org.ls/2022-pr-lists/", "https://en.wikipedia.org/wiki/Next_Lesotho_general_election"]),
        event(
            key="finland", iso3="FIN", country="Finland", flag="finland.svg", chamber="Eduskunta / Riksdag", title="Parliamentary Election",
            eventId="fi-2027-eduskunta", year=2027, dateStatus="confirmed", date="2027-04-18", dateNote="scheduled April 18, 2027",
            seatsContested=200, totalMembership=200, timezone="Europe/Helsinki", clock="Helsinki",
            geography=dict(label="Electoral districts", kind="Electoral district", electoral=True,
                           source="Regions (OpenStreetMap admin_level 4, ODbL) grouped into the 13 districts by the Election Act; Helsinki city is its own district",
                           note="Seat counts are the last allocation (2023); the 2027 allocation is published by the Ministry of Justice."),
            unitSeats=None, unitSeatsLabel="seats (last allocation)", unitSeatsFromGeometry=True,
            tiers=[dict(name="District seats (open-list proportional, D'Hondt)", seats=200, mechanism="open lists in 13 districts (Aland: 1 seat)",
                        scope="13 electoral districts", status="not yet elected")],
            seatNote="No national list or leveling tier exists: the national party totals are the sum of the district allocations. Aland's seat is part of the 200.",
            outgoingLabel="Outgoing Parliament",
            sources=["https://vaalit.fi/en/parliamentary-elections", "https://vaalit.fi/en/electoral-districts", "https://en.wikipedia.org/wiki/2027_Finnish_parliamentary_election"]),
        # --- 2027 Canadian provincial / territorial general elections: opened from the 2027 Canada map (parent "CAN"), not from the world map ---
        event(
            key="canada_manitoba", iso3="CAN", parent="CAN", provinceId="manitoba", country="Manitoba", flag="canada_provinces/manitoba.svg",
            chamber="Legislative Assembly of Manitoba", title="General Election", eventId="ca-mb-2027-general", year=2027, dateStatus="confirmed", date="2027-10-05",
            dateNote="scheduled October 5, 2027", seatsContested=57, totalMembership=57, timezone="America/Winnipeg", clock="Winnipeg",
            geography=dict(label="Electoral divisions", kind="Electoral division", electoral=True,
                           source="Elections Manitoba 2018 final electoral division boundaries (57)", note="Each division is coloured by the party of its sitting member."),
            unitSeats=None, tiers=[dict(name="Electoral divisions", seats=57, mechanism="first past the post", scope="57 electoral divisions", status="not yet elected")],
            seatNote="Fixed-date election (first Tuesday of October); an earlier call is possible.", outgoingLabel="Sitting Legislative Assembly", unitsColoured=True,
            sources=["https://en.wikipedia.org/wiki/44th_Manitoba_general_election", "https://www.electionsmanitoba.ca/en/Resources/Maps",
                     "https://represent.opennorth.ca/representatives/manitoba-legislature/"]),
        event(
            key="canada_alberta", iso3="CAN", parent="CAN", provinceId="alberta", country="Alberta", flag="canada_provinces/alberta.svg",
            chamber="Legislative Assembly of Alberta", title="General Election", eventId="ca-ab-2027-general", year=2027, dateStatus="confirmed", date="2027-10-18",
            dateNote="scheduled October 18, 2027", seatsContested=87, totalMembership=87, timezone="America/Edmonton", clock="Edmonton",
            geography=dict(label="Electoral divisions", kind="Electoral division", electoral=True,
                           source="Elections Alberta 2017 electoral divisions via Represent (87)", note="Each division is coloured by the party of its sitting member."),
            unitSeats=None, tiers=[dict(name="Electoral divisions", seats=87, mechanism="first past the post", scope="87 electoral divisions", status="not yet elected")],
            seatNote="Fixed-date election (third Monday of October); an earlier call is possible.", outgoingLabel="Sitting Legislative Assembly", unitsColoured=True,
            sources=["https://en.wikipedia.org/wiki/32nd_Alberta_general_election", "https://represent.opennorth.ca/representatives/alberta-legislature/"]),
        event(
            key="canada_pei", iso3="CAN", parent="CAN", provinceId="prince_edward_island", country="Prince Edward Island", flag="canada_provinces/prince_edward_island.svg",
            chamber="Legislative Assembly of Prince Edward Island", title="General Election", eventId="ca-pe-2027-general", year=2027, dateStatus="confirmed",
            date="2027-10-04", dateNote="scheduled on or before October 4, 2027", seatsContested=27, totalMembership=27, timezone="America/Halifax", clock="Charlottetown",
            geography=dict(label="Electoral districts", kind="Electoral district", electoral=True,
                           source="Government of Prince Edward Island electoral district boundaries (27)", note="Each district is coloured by the party of its sitting member."),
            unitSeats=None, tiers=[dict(name="Electoral districts", seats=27, mechanism="first past the post", scope="27 electoral districts", status="not yet elected")],
            seatNote="Fixed-date election (first Monday of October); an earlier call is possible.", outgoingLabel="Sitting Legislative Assembly", unitsColoured=True,
            sources=["https://en.wikipedia.org/wiki/68th_Prince_Edward_Island_general_election", "https://represent.opennorth.ca/representatives/pei-legislature/"]),
        event(
            key="canada_nwt", iso3="CAN", parent="CAN", provinceId="northwest_territories", country="Northwest Territories", flag="canada_provinces/northwest_territories.svg",
            chamber="Legislative Assembly of the Northwest Territories", title="General Election", eventId="ca-nt-2027-general", year=2027, dateStatus="confirmed",
            date="2027-10-05", dateNote="scheduled October 5, 2027", seatsContested=22, totalMembership=22, timezone="America/Yellowknife", clock="Yellowknife", noParties=True, showMembers=True,
            geography=dict(label="Electoral districts", kind="Electoral district", electoral=True,
                           source="GNWT Geomatics electoral district layer (the 19 current districts, 2023)",
                           note="The Electoral Boundaries Commission's final report (tabled February 27, 2026) recommends 22 districts for 2027 but publishes no digital boundaries, so the 19 current districts are drawn."),
            unitSeats=None, tiers=[dict(name="Members (non-partisan, consensus government)", seats=22, mechanism="first past the post; every candidate stands as an independent", scope="22 districts at the 2027 election (19 mapped)", status="not yet elected")],
            seatNote="No parties: the Premier is chosen by the members after the election.", outgoingLabel=None,
            sources=["https://en.wikipedia.org/wiki/2027_Northwest_Territories_general_election", "https://www.electionsnwt.ca/",
                     "https://www.ntlegislativeassembly.ca/sites/default/files/tabled-documents/2026-02/TD%20483-20%281%29%202025-26%20Electoral%20Boundaries%20Commission%20Final%20Report.pdf"]),
    ]
    events += uk_events()
    return {"generated": RETRIEVED, "events": events}


def main() -> None:
    manifest = build()
    atomic_write_json(OUT, manifest)
    print(f"Wrote {len(manifest['events'])} events")


if __name__ == "__main__":
    main()

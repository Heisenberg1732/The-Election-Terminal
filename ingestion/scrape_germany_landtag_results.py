"""Real per-constituency (Wahlkreis) results for a German state (Landtag)
election — backs Germany's "click a state -> see its constituencies" drill-
down, the same way a US state's own click-through shows its counties.

Sourced from two real, independent sources, merged by constituency number
(never fabricated or interpolated):
  - Geometry: that state's own official state statistics office (e.g.
    Statistisches Landesamt Baden-Württemberg's real, published
    Wahlkreiskarte GeoJSON) — a real, government-sourced boundary file,
    same standard as germany_states.geojson's own Eurostat GISCO source.
  - Results: Wikipedia's own per-constituency article
    (e.g. "Stuttgart II (Landtag electoral district)"), which already
    carries a real, structured {{MMP election box candidate win/lose}}
    template per candidate for the specific election year requested —
    the same MediaWiki wikitext-template scraping approach
    ingestion/load_wikipedia_polls.py already uses for US races (this
    module reuses that file's own get_with_retry/fetch_wikitext/
    _heading_outline/_find_heading rather than re-implementing them).

Every one of a state's real constituency pages is discovered live (via
real backlinks to that state's own main election article, filtered to
titles containing "electoral district" — confirmed against Baden-
Württemberg's real 70 constituencies: 70 discovered, 70 matched, zero
guessed) rather than a hand-typed list that could silently drift out of
date if Wikipedia renames or adds a page.

Three states are currently supported — see STATE_CONFIGS — each using
whichever real source is actually the best available for that state's
own election:
  - Baden-Württemberg (`results_source: "wikipedia"`): the election was
    already decided before this was built, so Wikipedia's own
    structured per-constituency templates (see parse_constituency_result)
    are the real source.
  - Sachsen-Anhalt (`results_source: "official_live"`): this election is
    live on its own election day (2026-09-06), before Wikipedia's own
    structured templates exist for it -- so this uses the Landeswahl-
    leiterin's (state returning officer's) own official live results
    site directly (wahlergebnisse.sachsen-anhalt.de), which publishes
    a real per-constituency, per-candidate first-vote (Erststimme)
    breakdown as an embedded Reactable/crosstalk JSON dataset inside its
    own Quarto-generated HTML page (see fetch_official_erg_wkr_json/
    parse_official_constituency_results) -- an even more authoritative
    real source than Wikipedia, and one that updates as counting
    continues rather than only once an article is written after the
    fact.
  - Rheinland-Pfalz (`results_source: "official_excel"`): confirmed live
    that this state has ZERO real per-constituency Wikipedia pages for
    its 2026 election (zero backlinks to its own main article containing
    "electoral district" -- unlike Baden-Württemberg's real 70), so this
    uses the Landeswahlleiter's own two real, official, FINAL
    (certified) Excel workbooks instead: one with real party-level
    first-vote (Wahlkreisstimmen) counts/percentages per constituency,
    and a separate one with the real candidate NAME nominated by each
    party in each constituency -- neither file alone has both a
    candidate's name and their real vote count, so both are merged by
    (constituency number, party abbreviation) (see
    _official_excel_results_by_number).

The same real per-state work (finding that state's own official
geometry download and confirming its own results convention) is needed
before another state can be added; nothing here assumes every German
state's electoral system or results-publishing convention is shaped the
same way as any of these three (some states' electoral systems/
Wikipedia conventions/results sites differ).
"""
from __future__ import annotations

import argparse
import csv
import io
import json
import os
import re
import tempfile
import time
import zipfile
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import geopandas as gpd
import openpyxl
from bs4 import BeautifulSoup
from shapely.geometry.polygon import orient as shapely_orient
import requests

from ingestion import germany_statewide_votes
from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import _find_heading, _heading_outline, clean_cell, fetch_wikitext, get_with_retry

# Real, standard party colors used consistently across German broadcasters/
# publications (ARD/ZDF/Forschungsgruppe Wahlen election graphics) — not
# guessed, the same real colors this app's own PARTY_RGB-style tables use
# for US parties, just Germany's real equivalent set.
GERMAN_PARTY_COLORS = {
    "Christian Democratic Union of Germany": "#000000",
    "Christian Social Union in Bavaria": "#008AC5",
    "Social Democratic Party of Germany": "#E3000F",
    "Alliance 90/The Greens": "#64A12D",
    "Free Democratic Party (Germany)": "#FFED00",
    "Alternative for Germany": "#009EE0",
    "The Left (Germany)": "#BE3075",
    # Same real party, own real German native name -- confirmed live: the
    # 2026 Baden-Württemberg state election infobox itself uses "Die
    # Linke" directly rather than "The Left (Germany)".
    "Die Linke": "#BE3075",
    "Bündnis Sahra Wagenknecht": "#7D1354",
    # Same real party, English Wikipedia's own election-infobox convention
    # just uses this English name (see parse_statewide_results) rather
    # than the German "Bündnis Sahra Wagenknecht" the per-constituency
    # MMP box templates use above -- both real names for the same party,
    # so both map to the same real color/abbreviation.
    "Sahra Wagenknecht Alliance": "#7D1354",
    "Free Voters": "#FF8000",
    # Real, standard colors for smaller parties that also field real
    # candidates in these states' own real constituencies (confirmed via
    # each party's own real branding/Wikipedia infobox color, not
    # guessed) -- previously fell back to DEFAULT_PARTY_COLOR gray,
    # indistinguishable from an actually-unlisted party.
    "Ecological Democratic Party": "#EE7100",
    "Pirate Party Germany": "#FF8800",
    "Volt Germany": "#562883",
}
GERMAN_PARTY_ABBREV = {
    "Christian Democratic Union of Germany": "CDU",
    "Christian Social Union in Bavaria": "CSU",
    "Social Democratic Party of Germany": "SPD",
    "Alliance 90/The Greens": "Grüne",
    "Free Democratic Party (Germany)": "FDP",
    "Alternative for Germany": "AfD",
    "The Left (Germany)": "Linke",
    "Die Linke": "Linke",
    "Sahra Wagenknecht Alliance": "BSW",
    "Bündnis Sahra Wagenknecht": "BSW",
    "Free Voters": "Freie Wähler",
    "Ecological Democratic Party": "ÖDP",
    "Pirate Party Germany": "Piraten",
    "Volt Germany": "Volt",
}
DEFAULT_PARTY_COLOR = "#9E9E9E"

# Same real official colors as GERMAN_PARTY_COLORS above, keyed by the
# short German abbreviation a state's own official results site
# publishes directly (rather than Wikipedia's own long English party
# name) -- used for the "official_live" results_source path, which
# never sees a long English party name at all.
GERMAN_PARTY_COLORS_BY_ABBREV = {
    "CDU": "#000000",
    "SPD": "#E3000F",
    "GRÜNE": "#64A12D",
    "FDP": "#FFED00",
    "AfD": "#009EE0",
    "Die Linke": "#BE3075",
    "BSW": "#7D1354",
    "FREIE WÄHLER": "#FF8000",
    # Same real smaller-party colors as GERMAN_PARTY_COLORS above, just
    # keyed by the short abbreviation an official source (Sachsen-
    # Anhalt/Rheinland-Pfalz/Mecklenburg-Vorpommern) actually publishes.
    "ÖDP": "#EE7100",
    "PIRATEN": "#FF8800",
    "Volt": "#562883",
    "Die PARTEI": "#B92837",
}


def party_color(party: str) -> str:
    return GERMAN_PARTY_COLORS.get(party, DEFAULT_PARTY_COLOR)


def party_abbrev(party: str) -> str:
    return GERMAN_PARTY_ABBREV.get(party, party)


def party_color_official(party_abbrev_str: str) -> str:
    return GERMAN_PARTY_COLORS_BY_ABBREV.get(party_abbrev_str, DEFAULT_PARTY_COLOR)


STATE_CONFIGS = {
    "berlin": {
        # Used only for the statewide results infobox (see
        # parse_statewide_results) -- per-constituency results use
        # "official_live_berlin" below instead, this election's own real
        # 2026-09-20 election day having already passed by the time this
        # was built (confirmed live: real counted results already
        # available), so Wikipedia's own infobox should already carry
        # real statewide seat numbers too by now.
        "main_article": "2026 Berlin state election",
        "election_year": "2026",
        # Real, official WFS layer confirmed live at
        # https://gdi.berlin.de/services/wfs/wahlgebiete_agh2026 (GetCapabilities
        # lists it as "wahlgebiete_agh2026:agh2026_awk") -- published by
        # the Amt für Statistik Berlin-Brandenburg, current as of
        # 22.04.2026 per that service's own metadata. Real GeoJSON
        # response, not a zip -- see geometry_format below.
        "geometry_url": (
            "https://gdi.berlin.de/services/wfs/wahlgebiete_agh2026?service=WFS&version=2.0.0"
            "&request=GetFeature&typeNames=wahlgebiete_agh2026:agh2026_awk&outputFormat=application/json"
        ),
        "geometry_source_attribution": "© Amt für Statistik Berlin-Brandenburg",
        "geometry_format": "wfs_geojson",
        "geometry_number_field": "awk",
        # No real name field on this layer at all (confirmed live: just
        # id/bez/awk) -- left unset; _berlin_live_results_by_number's own
        # "name" (from the real aggregate CSV's own Gebietsname column)
        # supplies it instead (see build_state_geojson's own fallback).
        "output_path": "app/static/data/germany_berlin_constituencies.geojson",
        "state_id": "DE3",
        "results_source": "official_live_berlin",
        # Real, official aggregate first-vote export confirmed live at
        # https://www.wahlen-berlin.de/wahlen/BE2026/afspraes/AGH/downloads.html
        # -- used by _berlin_constituency_codes to discover the real
        # 78-constituency list (number + name), not for the vote counts
        # themselves (those come from each constituency's own real page
        # instead -- see results_page_base_url -- which also carries real
        # per-candidate names this aggregate file doesn't).
        "results_url": "https://www.wahlen-berlin.de/wahlen/BE2026/afspraes/AGH/Datenexport_AGH2026_Erststimme_A_BE.csv",
        # Real per-constituency results page base -- the real 4-digit
        # zero-padded constituency number (e.g. "0101") is appended
        # directly (see _berlin_live_results_by_number).
        "results_page_base_url": "https://www.wahlen-berlin.de/wahlen/BE2026/afspraes/AGH/ergebnisse_wahlkreis_",
    },
    "baden_wurttemberg": {
        "main_article": "2026 Baden-Württemberg state election",
        "election_year": "2026",
        # Real, official download confirmed live at
        # https://www.statistik-bw.de/service/karten-und-atlanten/wahlkreiskarten/
        # -- "© Statistisches Landesamt Baden-Württemberg, Fellbach 2025",
        # required attribution per that file's own Copyright-Hinweis.txt.
        "geometry_url": "https://www.statistik-bw.de/fileadmin/user_upload/medien/bilder/Karten_und_Geometrien_der_Wahlkreise/LTWahlkreise2026-BW_GEOJSON.zip",
        "geometry_source_attribution": "© Statistisches Landesamt Baden-Württemberg, Fellbach 2025",
        "geometry_number_field": "Nummer",
        "geometry_name_field": "WK Name",
        "output_path": "app/static/data/germany_baden_wurttemberg_constituencies.geojson",
        "state_id": "DE1",
        "results_source": "wikipedia",
    },
    "sachsen_anhalt": {
        # Used only for the statewide results infobox (see
        # parse_statewide_results), not for per-constituency discovery --
        # Sachsen-Anhalt's per-constituency results use "official_live"
        # below instead (see this module's own docstring for why).
        "main_article": "2026 Saxony-Anhalt state election",
        "election_year": "2026",
        # Real, official download confirmed live at
        # https://statistik.sachsen-anhalt.de/themen/gebiet-und-wahlen/wahlen/landtagswahl-2026-2/uebersicht-wahlkreiseinteilung
        # -- published by the Statistisches Landesamt Sachsen-Anhalt.
        "geometry_url": "https://statistik.sachsen-anhalt.de/fileadmin/Bibliothek/Landesaemter/StaLa/startseite/Themen/Wahlen/Wahlkreise/Wahlkreise_LTW_2026_geosjon-Datei.zip",
        "geometry_source_attribution": "© Statistisches Landesamt Sachsen-Anhalt",
        "geometry_number_field": "Nr. Wahlkr",
        "geometry_name_field": "Name Wahlk",
        "output_path": "app/static/data/germany_sachsen_anhalt_constituencies.geojson",
        "state_id": "DEE",
        "results_source": "official_live",
        # The Landeswahlleiterin's own official live results page for this
        # election, confirmed live -- publishes real per-constituency,
        # per-candidate first-vote results as they're counted on election
        # night (2026-09-06), well before Wikipedia has its own structured
        # per-constituency templates for this specific election.
        "results_url": "https://wahlergebnisse.sachsen-anhalt.de/wahlen/lt26/erg_wkr.html",
    },
    "rheinland_pfalz": {
        # Used only for the statewide results infobox -- Rheinland-Pfalz's
        # per-constituency results use "official_excel" below instead
        # (confirmed live: zero real Wikipedia constituency pages exist
        # for this state's 2026 election -- see this module's docstring).
        "main_article": "2026 Rhineland-Palatinate state election",
        "election_year": "2026",
        # Real, official download confirmed live at
        # https://www.wahlen.rlp.de/service/geodaten -- a genuine
        # multi-layer Shapefile bundle (county/Verbandsgemeinde/
        # municipality/constituency boundaries all in one zip), unlike
        # Baden-Württemberg/Sachsen-Anhalt's own single-layer GeoJSON
        # zips, so this uses "shapefile_zip" (see _load_state_geometry).
        "geometry_url": "https://www.wahlen.rlp.de/fileadmin/wahlen.rlp.de/dokumente-wahlen/ltw/Shapefiles/Geodaten_LW2026_RP.zip",
        "geometry_source_attribution": "© Landeswahlleiterin Rheinland-Pfalz",
        "geometry_format": "shapefile_zip",
        # The real 52-constituency (Wahlkreis) layer -- the same zip's
        # other four layers are county/Verbandsgemeinde/municipality/
        # precinct boundaries at a finer or coarser real granularity,
        # confirmed live by inspecting the zip's own file list.
        "geometry_shapefile_name": "LW2026_RP_WK_2_WK.shp",
        "geometry_number_field": "26_IDEN",
        # This layer's own real area-code field isn't a plain 1-52
        # constituency number -- e.g. "1140000000000" for real
        # constituency 14 -- confirmed live that the real number is
        # always digits 2-3 of its own 13-digit decimal form (a leading
        # digit for a coarser Regierungsbezirk-style grouping, then the
        # real 01-52 constituency number, then trailing zero padding).
        "geometry_number_transform": lambda v: int(str(int(v))[1:3]),
        "geometry_name_field": "26_NAM",
        # Real names in this field carry a trailing ", Wahlkreis" suffix
        # (e.g. "Bad Neuenahr-Ahrweiler, Wahlkreis") that every other
        # state's own geometry field omits -- stripped here for the same
        # plain display name convention as Baden-Württemberg/
        # Sachsen-Anhalt.
        "geometry_name_transform": lambda v: v.replace(", Wahlkreis", "").strip(),
        # This real official layer is published at FULL survey resolution
        # (confirmed live: ~5,880 real vertices per constituency on
        # average, vs. Baden-Württemberg's own ~266 and Sachsen-Anhalt's
        # own ~1,926 -- both states whose own official files are already
        # web-map-appropriate resolution) -- simplified here down to a
        # comparable real density (~340/constituency at this tolerance)
        # for a reasonable file size/load time, same Douglas-Peucker
        # simplification this app already applies to every other
        # boundary file it ships to the browser (see CLAUDE.md's own
        # "Accessibility/perf" note).
        "geometry_simplify_tolerance": 0.0005,
        "output_path": "app/static/data/germany_rheinland_pfalz_constituencies.geojson",
        "state_id": "DEB",
        "results_source": "official_excel",
        # Real, official, FINAL (certified) results confirmed live at
        # https://www.wahlen.rlp.de/landtagswahl/ergebnisse -- real
        # party-level first-vote (Wahlkreisstimmen) counts/percentages
        # per constituency, but no candidate names (see
        # _official_excel_results_by_number's own docstring for why a
        # second file is needed).
        "results_excel_url": "https://www.wahlen.rlp.de/fileadmin/wahlen.rlp.de/dokumente-wahlen/ltw/Ergebnisdateien/2026/Endgueltiges_Ergebnis_LW_2026_Wahlkreise.xlsx",
        "results_sheet_name": "LW_2026_WK",
        # Real per-constituency candidate nominations (candidate name per
        # party per constituency) confirmed live at
        # https://www.wahlen.rlp.de/landtagswahl/landeslisten-und-wahlkreisbewerbungen
        # -- has no vote counts of its own, merged with results_excel_url
        # above by (constituency number, party abbreviation).
        "candidates_excel_url": "https://www.wahlen.rlp.de/fileadmin/wahlen.rlp.de/dokumente-wahlen/ltw/PDF/LW2026_RLP_Kandidaturen_Wahlkreise.xlsx",
        "candidates_sheet_name": "LW2026_Wahlkreiskandidaten",
    },
    "mecklenburg_vorpommern": {
        # Used only for the statewide infobox (see parse_statewide_results)
        # -- real per-constituency results use "official_csv_plus_candidates"
        # below instead. Election day (2026-09-20) has now passed -- see
        # that results_source's own comment for the real live-results CSV
        # this state's own returning officer publishes once counting
        # started, confirmed live.
        "main_article": "2026 Mecklenburg-Vorpommern state election",
        "election_year": "2026",
        # Real, official download confirmed live at
        # https://www.laiv-mv.de/Geoinformation/Karten/Gebietskarten/ --
        # published by the Amt für Geoinformation, Vermessung und
        # Katasterwesen Mecklenburg-Vorpommern together with the state
        # returning officer, at 1:250,000 (already web-appropriate
        # resolution -- no further simplification needed).
        "geometry_url": "https://www.laiv-mv.de/static/LAIV/Geoinformation/Dateien/Karten/LTwahl_Wahlkreise.zip",
        "geometry_source_attribution": "© Amt für Geoinformation, Vermessung und Katasterwesen Mecklenburg-Vorpommern",
        "geometry_format": "shapefile_zip",
        "geometry_shapefile_name": "LTwahl_Wahlkreise/LTwahl_Wahlkreise.shp",
        "geometry_number_field": "WkNr",
        # Already a plain 1-36 int in this file (unlike Rheinland-Pfalz's
        # own packed area-code field) -- no real transform needed beyond
        # a bare int() cast.
        "geometry_number_transform": lambda v: int(v),
        "geometry_name_field": "text",
        "output_path": "app/static/data/germany_mecklenburg_vorpommern_constituencies.geojson",
        "state_id": "DE8",
        "results_source": "official_csv_plus_candidates",
        # Real, official, already-APPROVED (Kreiswahlausschuss decided
        # 2026-07-22) candidate directory confirmed live at
        # https://www.laiv-mv.de/Wahlen/Landtagswahlen/2026/ -- has no
        # votes of its own (see _official_candidates_only_by_number's own
        # docstring, from back when this was this state's only real
        # source, pre-election) -- merged here with results_csv_url below
        # by (constituency, party), same real two-file-merge shape as
        # Rheinland-Pfalz's own official_excel results_source.
        "candidates_excel_url": "https://www.laiv-mv.de/serviceassistent/download?id=1692101",
        "candidates_sheet_name": "4. Kreiswahlvor. n. Bewerbern",
        # Real, official per-constituency (Wahlkreis) party-level vote
        # counts confirmed live at https://wahlen.mvnet.de/wahl/land (the
        # Landeswahlleiter's own real live-results portal, linked from
        # that state's own https://www.laiv-mv.de/Wahlen/Landtagswahlen/2026/
        # as "Zu den vorläufigen Ergebnissen...") -- both Erststimme and
        # Zweitstimme rows live in this ONE real file (see
        # _mv_votes_from_csv's own docstring for its real row/column
        # layout), ISO-8859-1 encoded (confirmed live, not UTF-8 like
        # this module's other real sources).
        "results_csv_url": "https://wahlen.mvnet.de/dateien/ergebnisse.2026/landtagswahl/csv/l_wahlkreise.csv",
    },
}


def fetch_constituency_titles(main_article: str) -> list[str]:
    """Every real constituency page for this state's election -- discovered
    live via backlinks to the main election article (every constituency
    page cites it as its own election's title link), filtered to titles
    that look like a constituency article. Never a hand-typed list, so a
    renamed/added/removed Wikipedia page is picked up automatically rather
    than silently going stale.
    """
    resp = get_with_retry({
        "action": "query", "list": "backlinks", "bltitle": main_article,
        "bllimit": 500, "blnamespace": 0, "format": "json",
    })
    data = resp.json()
    titles = [
        b["title"] for b in data["query"]["backlinks"]
        if "electoral district" in b["title"]
    ]
    return titles


def _extract_template_blocks(wikitext: str, template_prefix: str) -> list[str]:
    """Every real `{{template_prefix ...}}` block's own raw text, from its
    own `{{` to its own matching `}}` (brace-depth aware, so a value
    containing a nested template like `{{increase}}` can't cut a block
    short) -- never a fixed-field-order regex, which would silently break
    if Wikipedia's own template field order ever varies.
    """
    blocks = []
    prefix = "{{" + template_prefix
    for m in re.finditer(re.escape(prefix), wikitext):
        start = m.start()
        depth = 0
        i = start
        while i < len(wikitext):
            if wikitext[i:i + 2] == "{{":
                depth += 1
                i += 2
            elif wikitext[i:i + 2] == "}}":
                depth -= 1
                i += 2
                if depth == 0:
                    break
            else:
                i += 1
        blocks.append(wikitext[start:i])
    return blocks


def _template_field(block: str, field: str) -> str | None:
    m = re.search(r"\|\s*" + re.escape(field) + r"\s*=\s*([^\|\n]*)", block)
    if not m:
        return None
    value = m.group(1).strip()
    return value or None


def _infobox_field(infobox_text: str, field: str) -> str | None:
    """Same real per-field extraction as `_template_field`, but depth
    aware about a value that itself contains a nested `{{template}}` or
    `[[wikilink]]` using '|' as its OWN internal separator. Two real,
    independently-confirmed cases:
      - A real 2026 Baden-Württemberg candidate field,
        `[[Markus Frohnmaier]]{{efn|name="Weidel"|Minister-President
        candidate; head of list was [[Emil Sänze]].}}` --
        `_template_field`'s simpler "stop at the first '|'" rule would
        truncate this right after `{{efn`, before its own real closing
        `}}`, leaving a broken half-template in the result.
      - A real 2026 Rhineland-Palatinate candidate field,
        `[[Alexander Schweitzer (politician)|Alexander Schweitzer]]` --
        a piped wikilink whose OWN internal '|' (separating the real
        target page from its real display text) isn't inside any
        `{{...}}` at all, so tracking brace depth alone still truncated
        this one right after the target page name, before the real
        display text.
    A '|' strictly inside a nested `{{...}}` or `[[...]]` doesn't end the
    field's value; only one at the infobox's own top level (outside
    both) does.
    """
    m = re.search(r"\|\s*" + re.escape(field) + r"\s*=\s*", infobox_text)
    if m is None:
        return None
    i = m.end()
    start = i
    depth = 0
    while i < len(infobox_text):
        pair = infobox_text[i:i + 2]
        if pair in ("{{", "[["):
            depth += 1
            i += 2
        elif pair in ("}}", "]]"):
            depth -= 1
            i += 2
        elif depth == 0 and infobox_text[i] in "|\n":
            break
        else:
            i += 1
    value = infobox_text[start:i].strip()
    return value or None


def fetch_state_infobox_text(main_article: str) -> str:
    """The raw wikitext of the state's own main election article's real
    `{{Infobox election ...}}` block -- the statewide second-vote
    results, seats, and each qualifying party's own Spitzenkandidat
    (leader), sourced the same way this module already sources
    per-constituency results (Wikipedia's own structured templates), just
    at the whole-article level. For an election still being counted on
    its own election night (e.g. Sachsen-Anhalt 2026-09-06) this infobox
    is itself live-updated by Wikipedia's own editors as results come in
    -- deliberately used here rather than computing a state's own real
    seat apportionment independently: Germany's real Sitzzuteilungs-
    verfahren (including overhang/leveling seats) is genuinely complex,
    and reimplementing it risks getting a real seat count wrong, whereas
    reading the number Wikipedia's own editors already computed does not.
    """
    wikitext = fetch_wikitext(main_article)
    if wikitext is None:
        raise RuntimeError(f"Could not fetch the Wikipedia article {main_article!r}")
    match = re.search(r"\{\{Infobox election\b(.*?)\n\}\}", wikitext, re.S)
    if match is None:
        raise RuntimeError(f"No 'Infobox election' template found in {main_article!r}")
    return match.group(1)


def _parse_seat_change(raw: str | None) -> int | None:
    """Real seat change vs. that state's own prior real election, straight
    from the infobox's own `seat_change{n}` field -- real values seen are
    `{{increase}} N`, `{{decrease}} N`, `{{steady}}`, or `''New''` (a real
    party with no prior real seat count to compare against, e.g. BSW's
    own real 2026 debut in both Baden-Württemberg and Sachsen-Anhalt).
    Returns None for "no real prior baseline exists" -- deliberately
    never fabricated as a same-as-0 change, same "real gap, not a
    guess" rule as every other None in this module.
    """
    if raw is None:
        return None
    lowered = raw.lower()
    if "new" in lowered:
        return None
    digit_match = re.search(r"(\d+)", raw)
    if digit_match is None:
        return 0  # {{steady}} has no digit of its own
    n = int(digit_match.group(1))
    return -n if "decrease" in lowered else n


# Wikipedia's own generic "no free photo exists yet" silhouette
# placeholders -- real, standard filenames used across many articles when
# no free-licensed photo of that specific person exists, never a real
# photo of them. Confirmed live: Baden-Württemberg's own real 2026
# candidate3 (AfD's Markus Frohnmaier) uses `image3 = 3x4.svg` for
# exactly this reason.
GERMANY_PLACEHOLDER_IMAGE_FILENAMES = {
    "3x4.svg",
    "replace this image male.svg",
    "replace this image female.svg",
}


def _extract_image_filename(raw: str | None) -> str | None:
    """The real filename out of an infobox `image{n}` field, whichever of
    the three real forms this app has confirmed live so far:
      - A bare filename with no wiki markup at all (Rheinland-Pfalz's
        own real convention, e.g. `Gordon Schnieder-2613.jpg`).
      - A bracketed wikilink, `[[File:X|150x150px]]` (Baden-
        Württemberg's own real convention for some candidates).
      - A real `{{Css image crop|Image=X|...}}` template (Sachsen-
        Anhalt's own real convention, cropping a wider real news photo
        down to a portrait crop).
    """
    if raw is None:
        return None
    crop_match = re.search(r"\{\{Css image crop\s*\|\s*Image\s*=\s*([^|\n}]+)", raw, re.I)
    if crop_match:
        return crop_match.group(1).strip()
    link_match = re.search(r"\[\[(?:File|Image)\s*:\s*([^|\]]+)", raw, re.I)
    if link_match:
        return link_match.group(1).strip()
    bare = raw.strip()
    return bare or None


_PHOTO_URL_CACHE: dict[str, str | None] = {}


def _resolve_photo_url(image_raw: str | None) -> str | None:
    """Real, direct `upload.wikimedia.org` URL for a party leader's own
    real Wikipedia infobox photo -- resolved via the same MediaWiki
    `imageinfo` API this app's own ingestion/find_candidate_photos.py
    already uses for US candidates (`action=query&titles=File:...&
    prop=imageinfo&iiprop=url`), so this hotlinks the exact same real,
    already-trusted CDN host every other real candidate photo in this
    app uses -- never downloaded/re-hosted locally. Returns None (not a
    fabricated fallback) for a missing field, a known placeholder
    silhouette (see GERMANY_PLACEHOLDER_IMAGE_FILENAMES), or a filename
    Wikimedia's own API can't resolve.
    """
    filename = _extract_image_filename(image_raw)
    if not filename:
        return None
    if filename.lower() in GERMANY_PLACEHOLDER_IMAGE_FILENAMES:
        return None
    if filename in _PHOTO_URL_CACHE:
        return _PHOTO_URL_CACHE[filename]
    resp = get_with_retry({
        "action": "query", "titles": f"File:{filename}",
        "prop": "imageinfo", "iiprop": "url", "format": "json",
    })
    data = resp.json()
    pages = data.get("query", {}).get("pages", {})
    url = None
    for page in pages.values():
        imageinfo = page.get("imageinfo")
        if imageinfo and imageinfo[0].get("url"):
            # Strip MediaWiki's own ?utm_source=... tracking params --
            # same plain upload.wikimedia.org/... form every other real
            # Wikimedia photo_url in this app already uses.
            parts = urlsplit(imageinfo[0]["url"])
            url = urlunsplit((parts.scheme, parts.netloc, parts.path, "", ""))
            break
    _PHOTO_URL_CACHE[filename] = url
    return url


def parse_statewide_results(infobox_text: str) -> dict:
    """Real statewide second-vote results straight from the infobox's own
    numbered `party{n}`/`candidate{n}`/`popular_vote{n}`/`percentage{n}`/
    `seats{n}` fields (n = 1, 2, 3... in the infobox's own real
    party-ranking order, stopping at the first missing `party{n}`) --
    every real party the infobox itself lists, including one that won 0
    seats (e.g. missed the real 5% threshold), never filtered down to
    just the seat-winners.
    """
    total_seats = None
    seats_match = re.search(r"seats_for_election\s*=\s*All (\d+) seats", infobox_text)
    if seats_match:
        total_seats = int(seats_match.group(1))
    majority_raw = _infobox_field(infobox_text, "majority_seats")
    majority_seats = int(clean_cell(majority_raw)) if majority_raw else None

    parties = []
    n = 1
    while True:
        party_raw = _infobox_field(infobox_text, f"party{n}")
        if party_raw is None:
            break
        candidate_raw = _infobox_field(infobox_text, f"candidate{n}")
        seats_raw = _infobox_field(infobox_text, f"seats{n}")
        votes_raw = _infobox_field(infobox_text, f"popular_vote{n}")
        pct_raw = _infobox_field(infobox_text, f"percentage{n}")
        seat_change_raw = _infobox_field(infobox_text, f"seat_change{n}")
        image_raw = _infobox_field(infobox_text, f"image{n}")
        # Real current/outgoing seat count for this party BEFORE this
        # election -- confirmed live on a real, not-yet-held 2026 election's
        # own infobox (e.g. Mecklenburg-Vorpommern, Berlin): `seats{n}` is
        # genuinely blank until real votes exist, but `seats_before{n}` is
        # already populated (it's just this party's own current Landtag
        # seat count, unrelated to whether THIS election has happened yet).
        # Real, sourced data for a state with no real 2026 result yet,
        # never a fabricated projection -- see germanyPartylistSeats' own
        # JS-side fallback to this field specifically when `seats` is None.
        seats_before_raw = _infobox_field(infobox_text, f"seats_before{n}")
        seats_clean = clean_cell(seats_raw) if seats_raw else None
        votes_clean = clean_cell(votes_raw) if votes_raw else None
        pct_clean = clean_cell(pct_raw) if pct_raw else None
        seats_before_clean = clean_cell(seats_before_raw) if seats_before_raw else None
        party = clean_cell(party_raw)
        parties.append({
            "party": party,
            "party_abbrev": party_abbrev(party),
            "color": party_color(party),
            "leader": clean_cell(candidate_raw) if candidate_raw else None,
            "photo": _resolve_photo_url(image_raw),
            "seats": int(seats_clean) if seats_clean and seats_clean.isdigit() else None,
            "seat_change": _parse_seat_change(seat_change_raw),
            "votes": int(votes_clean.replace(",", "")) if votes_clean else None,
            "pct": float(pct_clean.rstrip("%")) / 100 if pct_clean else None,
            "seats_before": int(seats_before_clean) if seats_before_clean and seats_before_clean.isdigit() else None,
        })
        n += 1
    # Real seats (an already-decided election) still take priority when
    # present; a state with no real 2026 result yet falls back to real
    # current/outgoing seats so this still reads in a meaningful order
    # rather than falling back to the infobox's own raw listing order.
    parties.sort(key=lambda p: -(p["seats"] if p["seats"] is not None else (p["seats_before"] or 0)))
    return {"total_seats": total_seats, "majority_seats": majority_seats, "parties": parties}


def parse_constituency_number(wikitext: str) -> int | None:
    """The real constituency number straight from the page's own Infobox
    constituency `|name = N: Name` field (e.g. "2: Stuttgart II" -> 2) --
    used to match this Wikipedia page to its real official geometry
    feature by number, immune to the two sources' own name-spelling
    differences (confirmed live: Wikipedia's own "Heindenheim" typo for
    official "Heidenheim" would silently break a name-string match).
    """
    m = re.search(r"\|\s*name\s*=\s*(\d+)\s*:", wikitext)
    return int(m.group(1)) if m else None


def _wiki_number(raw: str, *, share: bool):
    """A vote count or percentage from an election box. The pages carry typos ("31,1" and "11/7" for 31.1 and 11.7, "10.496" for 10,496 votes), and a row that was skipped for one of them took a major
    party's votes out of its constituency. A value with digits that still cannot be read stops the build."""
    value = re.split(r"<|\{\{", raw)[0].strip().rstrip("%").strip()
    value = re.sub(r"[,/]", ".", value) if share else re.sub(r"[.,\s]", "", value)
    if not re.search(r"\d", value):
        return None
    return float(value) / 100 if share else int(value)


def parse_constituency_result(wikitext: str, election_year: str) -> dict | None:
    """Real per-candidate first-vote (constituency/FPTP) results for this
    election year, from the page's own real `{{MMP election box candidate
    win/lose}}` templates within that year's own `=== {year} election
    ===` section — never a table-scrape guess. `{{MMP election box party
    only}}` entries (a party on the second-vote/list ballot with no
    candidate standing in THIS constituency) are deliberately excluded --
    this is the direct-mandate/FPTP race specifically, the real analogue
    of a US House district's own single race.

    Deliberately matches every real `{{MMP election box ...}}` variant
    generically (filtered by "has both a real candidate and a real votes
    field"), rather than a fixed list of variant names -- confirmed live
    that Wikipedia uses MORE real variants than just "candidate win"/
    "candidate lose": "incumbent win" (the winner is the sitting
    incumbent) and "candidate list" (elected via the party list despite
    NOT winning this constituency's own plurality) both real, both seen
    on real 2026 pages (e.g. Main-Tauber's own real winner, CDU's Wolfgang
    Reinhart, uses "incumbent win" -- an earlier version of this function
    that only matched "candidate win"/"candidate lose" silently missed
    him entirely, along with every other incumbent winner). `{{MMP
    election box party only}}` (a party with no candidate standing in
    this specific constituency) has no `candidate` field at all, so it's
    excluded by construction, not by name.
    """
    outline = _heading_outline(wikitext)
    heading = _find_heading(outline, re.escape(f"{election_year} election"))
    if heading is None:
        return None
    section_text = wikitext[heading["start"]:heading["end"]]

    candidates = []
    for block in _extract_template_blocks(section_text, "MMP election box"):
        # _infobox_field (not the simpler _template_field) -- a real, live
        # regression: a small/local party with no standard Wikipedia
        # {{party color}}/{{party abbreviation}} template mapping is given
        # as a PIPED wikilink instead (e.g. "2026 Baden-Württemberg" Ulm's
        # own real `|party = [[Pirate Party Germany|Pirates]]`), whose own
        # internal '|' truncated the value right after the target page
        # name under the simpler first-'|' rule.
        party_raw = _infobox_field(block, "party")
        candidate = _template_field(block, "candidate")
        votes_raw = _template_field(block, "votes")
        pct_raw = _template_field(block, "percentage")
        if not (party_raw and candidate and votes_raw):
            continue
        votes = _wiki_number(votes_raw, share=False)
        pct = _wiki_number(pct_raw, share=True) if pct_raw else None          # a blank share is worked out from the votes
        if votes is None:
            continue
        party = clean_cell(party_raw)
        # Wikipedia's own real per-block `|color=` override -- confirmed
        # live on that same real Pirates block above (`|color = #FF820A`),
        # the "MMP election box local party candidate" variant's own way
        # of supplying a real color for a party with no standard
        # {{party color}} template entry, rather than this app guessing
        # one -- preferred over GERMAN_PARTY_COLORS' own dict lookup when
        # present (see _wikipedia_results_by_number).
        color_raw = _template_field(block, "color")
        candidates.append({
            "party": party,
            "candidate": candidate,
            "votes": votes,
            "pct": pct,
            "color": clean_cell(color_raw) if color_raw else None,
        })
    if not candidates:
        return None
    # The real winner is simply whoever got the most real first-vote
    # ballots -- determined here directly from the real vote counts, never
    # from a template name (which variant names the winner "win" vs
    # "incumbent win" is real but inconsistent, per this function's own
    # docstring, so it's not a safe signal to rely on).
    candidates.sort(key=lambda c: -c["votes"])
    for i, c in enumerate(candidates):
        c["won"] = i == 0
    return {"candidates": candidates, "total_votes": _box_total(section_text, "votes")}


def _box_total(section_text: str, field: str) -> int | None:
    """The page's own "total vote" line (`votes` for the constituency ballot, `party votes` for the list)."""
    for block in _extract_template_blocks(section_text, "MMP election box"):
        if "total vote" in block[:60] and (raw := _template_field(block, field)):
            return _wiki_number(raw, share=False)
    return None


def parse_constituency_party_list_result(wikitext: str, election_year: str) -> dict | None:
    """Real per-party SECOND-vote (Zweitstimme/party-list) results for
    this constituency and election year -- the real, separate ballot
    German voters cast for a party rather than a person, which is what
    actually decides each party's own overall statewide seats (distinct
    from `parse_constituency_result`'s own first-vote/direct-mandate
    numbers above). Every real `{{MMP election box ...}}` variant in the
    year's own section carries this real second-vote data via its own
    `party votes`/`party percent` fields (confirmed live against
    Stuttgart I's real 2026 page) -- including `{{MMP election box party
    only}}` blocks, which have no candidate at all but still carry a
    real party-list vote total, so this deliberately does NOT require a
    `candidate` field the way parse_constituency_result does. A block
    missing `party votes`/`party percent` (seen on some real 2021-era
    archival pages, though not on the live 2026 ones checked so far) is a
    real, disclosed gap, skipped rather than fabricated.
    """
    outline = _heading_outline(wikitext)
    heading = _find_heading(outline, re.escape(f"{election_year} election"))
    if heading is None:
        return None
    section_text = wikitext[heading["start"]:heading["end"]]

    parties = []
    for block in _extract_template_blocks(section_text, "MMP election box"):
        # See parse_constituency_result's own identical comment -- same
        # real piped-wikilink regression, same fix.
        party_raw = _infobox_field(block, "party")
        votes_raw = _template_field(block, "party votes")
        pct_raw = _template_field(block, "party percent")
        if not (party_raw and votes_raw):
            continue
        votes = _wiki_number(votes_raw, share=False)
        pct = _wiki_number(pct_raw, share=True) if pct_raw else None
        if votes is None:
            continue
        party = clean_cell(party_raw)
        color_raw = _template_field(block, "color")
        parties.append({
            "party": party,
            "votes": votes,
            "pct": pct,
            "color": clean_cell(color_raw) if color_raw else None,
        })
    if not parties:
        return None
    parties.sort(key=lambda p: -p["votes"])
    for i, p in enumerate(parties):
        p["won"] = i == 0
    return {"parties": parties, "total_votes": _box_total(section_text, "party votes")}


def fetch_official_erg_wkr_json(results_url: str) -> dict:
    """Downloads the Landeswahlleiterin's own real, live official results
    page and extracts its own embedded `ergtable` dataset -- a Reactable
    table whose full underlying data Quarto/crosstalk ships to the
    browser as a `<script type="application/json" data-for="ergtable">`
    block (confirmed live: same real shape Quarto's own crosstalk widgets
    always use, not specific to this state). That block carries the
    state's own real per-constituency turnout AND per-candidate
    first-vote figures in one flat table -- see
    parse_official_constituency_results for how the two are told apart.
    """
    resp = requests.get(results_url, timeout=60)
    resp.raise_for_status()
    # requests guesses the response's encoding from its headers when the
    # server doesn't declare a charset (confirmed live: this page's own
    # Content-Type has none), which silently mis-decodes every non-ASCII
    # party/candidate name (e.g. "GRÜNE") via resp.text's default guess --
    # decoding the real bytes as UTF-8 explicitly is the only way to get
    # the state's own real umlauts back intact.
    text = resp.content.decode("utf-8")
    match = re.search(
        r'<script type="application/json" data-for="ergtable"[^>]*>(.*?)</script>',
        text, re.S,
    )
    if match is None:
        raise RuntimeError(f"Could not find the official 'ergtable' results dataset at {results_url}")
    return json.loads(match.group(1))


def _reformat_last_first_name(name: str) -> str:
    """Sachsen-Anhalt's own official live results site publishes each real
    candidate's name as "Last, First [Middle]" (confirmed live, e.g.
    "Lansmann, Simon") -- reformatted here to the plain "First [Middle]
    Last" order every other state/source in this app already uses (a
    bare comma-free name is returned unchanged, since that shape has
    already been through this function once, or never needed it).
    """
    if "," not in name:
        return name
    last, _, first = name.partition(",")
    return f"{first.strip()} {last.strip()}"


_ERGTABLE_TURNOUT_ROWS = ("Wahlberechtig", "Wähler/innen", "Briefwähler", "Ungültig", "Gültig")


def parse_official_constituency_results(ergtable_json: dict) -> dict[int, dict]:
    """Real per-constituency results straight from the official ergtable
    dataset -- keyed by the real constituency number (the table's own
    zero-padded `id` column, e.g. "001", cast to int to match the
    geometry file's own number field). Returns both real votes cast:
      - "candidates": first-vote (Erststimme/direct-mandate) results, from the
        table's `.y` columns, one row per named candidate.
      - "party_list": second-vote (Zweitstimme/party-list) results, from the
        `.x` columns, one row per party -- including the parties that stand no
        candidate in the constituency.

    The `.x` columns are the SECOND vote: until 2026-12-30 they were read as
    the first, which swapped the two ballots and named the wrong winner in two
    constituencies. Parties with no local candidate have figures only there,
    and the statewide sums of `.x` match the published list votes (`.y` the
    published constituency votes: AfD 38 direct seats, Die Linke 3).
    """
    data = ergtable_json["x"]["tag"]["attribs"]["data"]
    by_constituency: dict[int, dict] = {}
    for i, label in enumerate(data["merkmal"]):
        party_abbrev_str = re.sub(r"&shy;", "", label).strip()
        if party_abbrev_str.startswith(_ERGTABLE_TURNOUT_ROWS):
            continue
        number = int(data["id"][i])
        list_votes, list_pct = data["anzahl.wj.x"][i], data["prozent.wj.x"][i]
        first_votes, first_pct = data["anzahl.wj.y"][i], data["prozent.wj.y"][i]
        entry = by_constituency.setdefault(number, {"candidates": [], "party_list": []})
        # A value that is missing or "NA" is a real gap (not counted yet, or no candidate / no list here) -- never a fabricated 0.
        if list_votes is not None and not isinstance(list_votes, str) and not isinstance(list_pct, str):
            entry["party_list"].append({"party_abbrev": party_abbrev_str, "votes": int(list_votes), "pct": float(list_pct) / 100})
        candidate_raw = data["bewerber_name"][i]
        if candidate_raw and first_votes is not None and not isinstance(first_votes, str) and not isinstance(first_pct, str):
            candidate_no_party = re.sub(r"\s*\([^)]*\)\s*$", "", candidate_raw).strip()
            entry["candidates"].append({
                "party_abbrev": party_abbrev_str,
                "candidate": _reformat_last_first_name(candidate_no_party),
                "votes": int(first_votes),
                "pct": float(first_pct) / 100,
            })
    by_constituency = {number: entry for number, entry in by_constituency.items() if entry["candidates"] or entry["party_list"]}
    for entry in by_constituency.values():
        # Same real-vote-count-decides-the-winner rule as the Wikipedia
        # path (parse_constituency_result) -- never inferred from row
        # order or any other positional signal.
        entry["candidates"].sort(key=lambda c: -c["votes"])
        for i, c in enumerate(entry["candidates"]):
            c["won"] = i == 0
        entry["party_list"].sort(key=lambda p: -p["votes"])
        for i, p in enumerate(entry["party_list"]):
            p["won"] = i == 0
    return by_constituency


def _wikipedia_results_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Real per-constituency results via Wikipedia's own structured
    per-constituency article templates -- returns each constituency's
    results already normalized to the same
    {"candidates": [...], "source_url": ...} shape
    `_official_live_results_by_number` returns, so `build_state_geojson`
    doesn't need to know which real source a given state used.
    """
    titles = fetch_constituency_titles(config["main_article"])
    results_by_number: dict[int, dict] = {}
    unmatched: list[str] = []
    for title in titles:
        wikitext = fetch_wikitext(title)
        if wikitext is None:
            unmatched.append(f"{title} (page fetch failed)")
            continue
        number = parse_constituency_number(wikitext)
        if number is None:
            unmatched.append(f"{title} (no constituency number found)")
            continue
        result = parse_constituency_result(wikitext, config["election_year"])
        if result is None:
            unmatched.append(f"{title} (no {config['election_year']} results section found)")
            continue
        party_list_result = parse_constituency_party_list_result(wikitext, config["election_year"])
        results_by_number[number] = {
            "candidate_total": result.get("total_votes"),
            "party_list_total": (party_list_result or {}).get("total_votes"),
            "candidates": [
                {
                    "party": c["party"],
                    "party_abbrev": party_abbrev(c["party"]),
                    # A real per-block Wikipedia `|color=` override (see
                    # parse_constituency_result's own comment) takes
                    # priority over GERMAN_PARTY_COLORS' own dict lookup
                    # when Wikipedia itself supplies one.
                    "color": c["color"] or party_color(c["party"]),
                    "candidate": c["candidate"],
                    "votes": c["votes"],
                    "pct": c["pct"],
                    "won": c["won"],
                }
                for c in result["candidates"]
            ],
            "party_list": [
                {
                    "party": p["party"],
                    "party_abbrev": party_abbrev(p["party"]),
                    "color": p["color"] or party_color(p["party"]),
                    "votes": p["votes"],
                    "pct": p["pct"],
                    "won": p["won"],
                }
                for p in (party_list_result["parties"] if party_list_result else [])
            ],
            "source_url": f"https://en.wikipedia.org/wiki/{title.replace(' ', '_')}",
        }
    return results_by_number, unmatched


def _official_live_results_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Real per-constituency results via that state's own official live
    results site -- same normalized return shape as
    `_wikipedia_results_by_number` (see its docstring). There's no
    "unmatched title" concept here (there's one single results page, not
    one page per constituency), so the second element is always empty;
    any constituency this page has no candidate rows for yet (e.g. not
    counted yet on election night) simply won't be a key in the returned
    dict, which `build_state_geojson` already treats as a real, disclosed
    gap the same way it does for the Wikipedia path.
    """
    ergtable_json = fetch_official_erg_wkr_json(config["results_url"])
    parsed = parse_official_constituency_results(ergtable_json)
    results_by_number = {
        number: {
            "candidates": [
                {
                    # No real long English party name is published by
                    # this source (unlike Wikipedia's own long-name
                    # convention above) -- reusing the real abbreviation
                    # here keeps the same schema shape across states
                    # without fabricating a name that isn't there.
                    "party": c["party_abbrev"],
                    "party_abbrev": c["party_abbrev"],
                    "color": party_color_official(c["party_abbrev"]),
                    "candidate": c["candidate"],
                    "votes": c["votes"],
                    "pct": c["pct"],
                    "won": c["won"],
                }
                for c in entry["candidates"]
            ],
            "party_list": [
                {
                    "party": p["party_abbrev"],
                    "party_abbrev": p["party_abbrev"],
                    "color": party_color_official(p["party_abbrev"]),
                    "votes": p["votes"],
                    "pct": p["pct"],
                    "won": p["won"],
                }
                for p in entry["party_list"]
            ],
            "source_url": config["results_url"],
        }
        for number, entry in parsed.items()
    }
    return results_by_number, []


def _fetch_url_with_retry(url: str, attempts: int = 5) -> requests.Response:
    """Same real retry-on-transient-failure shape as
    ingestion/load_wikipedia_polls.py's own get_with_retry, for an
    arbitrary URL rather than that module's own hardcoded MediaWiki API
    endpoint -- Berlin's own real per-constituency results pages (see
    _berlin_live_results_by_number) are fetched 78 times in one run
    against a live, actively-being-hit-by-many-people-on-election-night
    government site, so a transient 429/connection hiccup partway
    through shouldn't lose the whole run.
    """
    delay = 3.0
    for attempt in range(attempts):
        try:
            resp = requests.get(
                url, timeout=30, headers={"User-Agent": "Mozilla/5.0 (compatible; ElectionTerminal/1.0)"}
            )
        except requests.exceptions.ConnectionError:
            if attempt == attempts - 1:
                raise
            time.sleep(delay)
            delay *= 2
            continue
        if resp.status_code != 429:
            resp.raise_for_status()
            return resp
        retry_after = resp.headers.get("Retry-After")
        time.sleep(float(retry_after) if retry_after else delay)
        delay *= 2
    resp.raise_for_status()
    return resp


def _berlin_constituency_codes(config: dict) -> list[tuple[int, str]]:
    """Real (constituency number, real name) pairs discovered live from
    Berlin's own official aggregate first-vote CSV export -- see
    STATE_CONFIGS' own `results_url` comment for the real download URL
    and format. Filtered to `Gebietsart == "Abgeordnetenhauswahlkreis"`
    (the CSV's own real per-Wahlkreis rows) so this never picks up its
    own real borough/state/east-west AGGREGATE rows (e.g. "Bezirk",
    "Bundesland", "Ost/West"), which the same file also carries.
    """
    resp = _fetch_url_with_retry(config["results_url"])
    # utf-8-sig strips the real BOM this file's own export carries
    # (confirmed live) -- csv.DictReader would otherwise see it as part
    # of the very first header name ("﻿Adresse").
    reader = csv.DictReader(resp.content.decode("utf-8-sig").splitlines(), delimiter=";")
    pairs = []
    for row in reader:
        if row.get("Gebietsart") != "Abgeordnetenhauswahlkreis":
            continue
        pairs.append((int(row["Nummer"]), row["Gebietsname"]))
    return pairs


def _berlin_party_name_abbrev(party_cell) -> tuple[str, str]:
    """A Berlin results-table party cell is either a real
    `<abbr title="Full Name">ABBREV</abbr>` (most parties) or, confirmed
    live, plain text with no abbr wrapper at all for at least one real
    party ("Die Linke") -- both handled here rather than assuming every
    party cell has the same real markup.
    """
    name_span = party_cell.select_one(".partei__name")
    if name_span is None:
        text = party_cell.get_text(strip=True)
        return text, text
    abbr = name_span.find("abbr")
    if abbr is not None:
        return abbr.get("title", abbr.get_text(strip=True)), abbr.get_text(strip=True)
    text = name_span.get_text(strip=True)
    return text, text


def _berlin_cell_number(td) -> float | None:
    """Reads a results-table cell's own `data-sort` attribute -- already
    a clean, real machine-readable number (e.g. "16.1812679322") -- never
    the human-formatted, German-locale visible text (e.g. "16,2 %" comma-
    decimal, or "4.117" dot-as-thousands-separator for a raw vote count,
    two DIFFERENT real conventions in the same table depending on the
    column), which would need fragile locale-aware parsing to recover
    the same real value this attribute already carries directly.
    """
    raw = td.get("data-sort", "").strip()
    if not raw or raw == "-":
        return None
    return float(raw)


_BERLIN_TURNOUT_ROWS = ("Wahlberechtigte", "Wählende", "Ungültige Stimmen", "Gültige Stimmen")


def _parse_berlin_wahlkreis_page(html: str, url: str) -> dict:
    """Real per-party Erststimme (direct candidate) and Zweitstimme
    (party-list) results for ONE Berlin Abgeordnetenhauswahlkreis, from
    that constituency's own real official results page's own real
    `table.table-stimmen` (confirmed live: Partei | Direktbewerber/in |
    Erststimmen [votes, %, +/-] | Zweitstimmen [votes, %, +/-]). A real
    party row has TWO `<th scope="row">` cells (party, then candidate) --
    the table's own leading summary rows (Wahlberechtigte, Wählende,
    Ungültige/Gültige Stimmen) have only one, which is how those are told
    apart here rather than by position/order.
    """
    soup = BeautifulSoup(html, "html.parser")
    table = soup.select_one("table.table-stimmen")
    candidates = []
    party_list = []
    if table is not None:
        for tr in table.select("tbody tr"):
            headers = tr.find_all("th", attrs={"scope": "row"})
            cells = tr.find_all("td")
            if len(headers) == 1 and len(cells) >= 6 and headers[0].get_text(strip=True) not in _BERLIN_TURNOUT_ROWS:
                # A party-list vote with no candidate here: its figures are the last three cells.
                list_votes, list_pct = _berlin_cell_number(cells[-3]), _berlin_cell_number(cells[-2])
                if list_votes is not None:
                    name, abbrev = _berlin_party_name_abbrev(headers[0])
                    party_list.append({"party": name, "party_abbrev": abbrev, "color": party_color_official(abbrev), "votes": int(list_votes),
                                       "pct": list_pct / 100 if list_pct is not None else None, "won": False})
                continue
            if len(headers) != 2:
                continue
            party_name, party_abbrev = _berlin_party_name_abbrev(headers[0])
            # The real candidate name is carried in this <th>'s own
            # data-sort attribute (confirmed live, identical to its
            # visible text) -- read from there directly rather than the
            # rendered text, same reasoning as _berlin_cell_number below.
            candidate_name = headers[1].get("data-sort", "").strip() or headers[1].get_text(strip=True)
            if len(cells) < 6:
                continue
            erst_votes = _berlin_cell_number(cells[0])
            zweit_votes = _berlin_cell_number(cells[3])
            # This file's own established convention (see e.g.
            # parse_statewide_results and _official_live_results_by_number,
            # both dividing by 100) is a 0-1 FRACTION, not the 0-100 scale
            # this table's own data-sort attribute carries directly (e.g.
            # "16.1812679322" for 16.2%) -- real, confirmed bug once fixed:
            # every OTHER results_source already divides by 100, this one
            # didn't, so Berlin's own percentages rendered 100x too large
            # everywhere the frontend expected the same 0-1 scale every
            # other state's data already uses.
            erst_pct_raw = _berlin_cell_number(cells[1])
            zweit_pct_raw = _berlin_cell_number(cells[4])
            erst_pct = erst_pct_raw / 100 if erst_pct_raw is not None else None
            zweit_pct = zweit_pct_raw / 100 if zweit_pct_raw is not None else None
            color = party_color_official(party_abbrev)
            if erst_votes is not None:
                candidates.append({
                    "party": party_name,
                    "party_abbrev": party_abbrev,
                    "color": color,
                    "candidate": candidate_name,
                    "votes": int(erst_votes),
                    "pct": erst_pct,
                    "won": False,  # set below, from this page's own real "gewählter Direktbewerber" callout
                })
            if zweit_votes is not None:
                party_list.append({
                    "party": party_name,
                    "party_abbrev": party_abbrev,
                    "color": color,
                    "votes": int(zweit_votes),
                    "pct": zweit_pct,
                    "won": False,  # set below, from the real vote totals just collected
                })
    # Real, explicit winner callout the page itself already carries (see
    # .gewaehlter-direktbewerber__name/__partei) -- used directly instead
    # of re-deriving "won" from the same vote counts a moment later,
    # since this is the source's own authoritative call, not a guess that
    # could disagree with it on some real edge case (a late correction,
    # a tie-break rule this app doesn't know).
    winner_el = soup.select_one(".gewaehlter-direktbewerber__name")
    if winner_el is not None:
        winner_name = winner_el.get_text(strip=True)
        for c in candidates:
            c["won"] = c["candidate"] == winner_name
    # No equivalent real "winner" callout exists for the party-list
    # (Zweitstimme) side -- Berlin's own MMP system doesn't allocate a
    # seat per constituency from it the way Erststimme does, so "won"
    # here just means "led the party-list vote in this one constituency"
    # (the same real leading-party signal this map's own choropleth
    # shading uses everywhere else), computed directly from the real
    # vote counts just parsed above.
    if party_list:
        top = max(party_list, key=lambda p: p["votes"])
        for p in party_list:
            p["won"] = p is top
    # Same real "highest votes first" order every other results_source in
    # this file already sorts into (see e.g. _wikipedia_results_by_number's
    # own candidates.sort(key=lambda c: -c["votes"])) -- missing here was
    # a real, confirmed bug: this table's own real HTML row order is a
    # FIXED party sequence (CDU, SPD, GRÜNE, Linke, AfD, FDP, ...), not a
    # per-constituency vote ranking, so whichever party happens to sit
    # second in that fixed sequence (confirmed live: SPD) rendered at the
    # top of this app's own candidate list regardless of whether it
    # actually placed anywhere near that in this specific constituency's
    # real results.
    candidates.sort(key=lambda c: -c["votes"])
    party_list.sort(key=lambda p: -p["votes"])
    return {"candidates": candidates, "party_list": party_list}


def _berlin_live_results_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Real per-constituency results for Berlin's 2026 Abgeordnetenhaus
    election -- one real page fetch per constituency (see
    _parse_berlin_wahlkreis_page), the real constituency list itself
    discovered live from the official aggregate CSV (see
    _berlin_constituency_codes) rather than hand-typed, so a real
    boundary redraw that changes the real 78-constituency count wouldn't
    silently go stale here.
    """
    unmatched: list[str] = []
    results_by_number: dict[int, dict] = {}
    codes = _berlin_constituency_codes(config)
    for number, name in codes:
        url = f"{config['results_page_base_url']}{number:04d}.html"
        try:
            resp = _fetch_url_with_retry(url)
        except requests.exceptions.RequestException as exc:
            unmatched.append(f"constituency {number} ({name}): {exc.__class__.__name__} fetching {url}")
            continue
        parsed = _parse_berlin_wahlkreis_page(resp.text, url)
        if not parsed["candidates"]:
            unmatched.append(f"constituency {number} ({name}): no real candidate rows found on {url}")
            continue
        results_by_number[number] = {**parsed, "name": name, "source_url": url}
        # A light, deliberate pause between each of the 78 real fetches --
        # this is a live government site being hit by many real people at
        # once on/right after election day, not an API meant for bulk
        # scripted access; nothing here needs to finish in under a
        # minute, so there's no real reason to hammer it faster.
        time.sleep(0.3)
    return results_by_number, unmatched


_RLP_CONSTITUENCY_NUMBER_RE = re.compile(r"^\s*\d+\s+(\d+)\s*$")


def _votes_from_workbook(wb: "openpyxl.Workbook", sheet_name: str, code_prefix: str = "D") -> dict[tuple[int, str], dict]:
    """Real per-constituency, per-party vote counts/percentages straight
    from the state's own official FINAL results workbook -- keyed by
    (constituency number, party abbreviation). The workbook's own header
    carries 3 real stacked rows (row 1: top-level section, e.g. "Wahl in
    den Wahlkreisen"; row 3: each party's own name; row 5: that party's
    own column code, e.g. "D1", immediately followed by its own "%"
    column) -- row 3 and row 5 are read together here since a party's
    own name only appears in row 3, aligned to its own code in row 5.
    `code_prefix` selects which real vote this reads: "D" (the default)
    for the FIRST-vote/Wahlkreisstimmen section (a real per-constituency
    direct-mandate race), or "F" for the real, separate SECOND-vote/
    Landesstimmen (party-list) section -- same sheet, a differently-
    numbered code family, confirmed live to use a real, slightly
    different party list (independent direct candidates like "Bastian
    Ruhl" have real first-vote columns but no real second-vote/party-
    list column of their own, since a list vote is cast for a party, not
    a person). A `None` cell (no vote count) means that party didn't
    nominate a real candidate (first vote) or wasn't on the real
    party-list ballot (second vote) in that specific constituency -- a
    real, legitimate gap, not an error. Split out from
    `_parse_official_excel_votes` (its own real HTTP-fetching wrapper)
    so this real parsing logic is directly testable against a small
    in-memory workbook, no network needed.
    """
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    party_row = rows[2]
    code_row = rows[4]

    votes_by_key: dict[tuple[int, str], dict] = {}
    for row in rows[5:]:
        if row[0] is None:
            break
        number_match = _RLP_CONSTITUENCY_NUMBER_RE.match(str(row[0]))
        if number_match is None:
            continue
        number = int(number_match.group(1))
        for i, code in enumerate(code_row):
            if not code or not str(code).startswith(code_prefix) or code == code_prefix:
                continue
            party = party_row[i]
            votes = row[i]
            if party is None or votes is None:
                continue
            pct = row[i + 1]
            votes_by_key[(number, party)] = {
                "votes": int(votes),
                "pct": float(pct) if pct is not None else None,
            }
    return votes_by_key


def _parse_official_excel_votes(config: dict, code_prefix: str = "D") -> dict[tuple[int, str], dict]:
    """Real HTTP-fetching wrapper around `_votes_from_workbook` -- see its
    own docstring for the actual real parsing logic and what
    `code_prefix` selects.
    """
    resp = requests.get(config["results_excel_url"], timeout=60)
    resp.raise_for_status()
    wb = openpyxl.load_workbook(io.BytesIO(resp.content), data_only=True)
    return _votes_from_workbook(wb, config["results_sheet_name"], code_prefix)


def _candidates_from_workbook(wb: "openpyxl.Workbook", sheet_name: str) -> dict[tuple[int, str], str]:
    """Real candidate names nominated per (constituency number, party
    abbreviation), straight from the state's own official candidate-
    nomination workbook -- the same real key shape
    `_votes_from_workbook` uses, so the two can be merged directly.
    Filtered to `Kandidatur-Art == "DIREKTBEWERBER"` (a real
    constituency/direct-mandate candidacy) -- this workbook also lists
    each party's own state-list (Landesliste) candidates further down,
    which is a different real candidacy type out of scope here. Split
    out from `_parse_official_excel_candidates` (its own real
    HTTP-fetching wrapper) for the same directly-testable-with-no-
    network reason as `_votes_from_workbook`.
    """
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    header = rows[0]
    col = {name: i for i, name in enumerate(header)}

    names_by_key: dict[tuple[int, str], str] = {}
    for row in rows[1:]:
        if row[col["Wahlkreisnummer"]] is None:
            continue
        if row[col["Kandidatur-Art"]] != "DIREKTBEWERBER":
            continue
        number = int(row[col["Wahlkreisnummer"]])
        party = row[col["Gruppe-Kurzname"]]
        title = row[col["Kandidatur-Titel"]] or ""
        first = row[col["Kandidatur-Rufname"]] or row[col["Kandidatur-Vornamen"]] or ""
        last = row[col["Kandidatur-Familienname"]] or ""
        names_by_key[(number, party)] = " ".join(p for p in (title, first, last) if p)
    return names_by_key


def _parse_official_excel_candidates(config: dict) -> dict[tuple[int, str], str]:
    """Real HTTP-fetching wrapper around `_candidates_from_workbook` --
    see its own docstring for the actual real parsing logic.
    """
    resp = requests.get(config["candidates_excel_url"], timeout=60)
    resp.raise_for_status()
    wb = openpyxl.load_workbook(io.BytesIO(resp.content), data_only=True)
    return _candidates_from_workbook(wb, config["candidates_sheet_name"])


def _official_excel_results_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Real per-constituency results merged from the state's own two
    official Excel workbooks -- same normalized return shape as
    `_wikipedia_results_by_number`/`_official_live_results_by_number`
    (see their own docstrings). Neither official file alone carries both
    a candidate's real name and their real vote count (see
    `_parse_official_excel_votes`/`_parse_official_excel_candidates`'s
    own docstrings), so this merges them by (constituency number, party
    abbreviation) -- a (number, party) pair present in the votes file
    but missing from the candidates file (or vice versa) is a real,
    disclosed gap, appended to `unmatched` rather than silently dropped.
    """
    votes_by_key = _parse_official_excel_votes(config, code_prefix="D")
    names_by_key = _parse_official_excel_candidates(config)
    # Real second-vote (Landesstimme/party-list) totals -- same official
    # workbook, the "F" code family instead of "D" (see
    # _votes_from_workbook's own docstring). No candidate name lookup
    # needed here: a list vote is cast for the party itself, not a person.
    party_list_votes_by_key = _parse_official_excel_votes(config, code_prefix="F")

    by_number: dict[int, list[dict]] = {}
    unmatched: list[str] = []
    for (number, party), vote_info in votes_by_key.items():
        name = names_by_key.get((number, party))
        if name is None:
            unmatched.append(f"constituency {number}, party {party}: no matching candidate name found")
            continue
        by_number.setdefault(number, []).append({
            "party": party,
            "party_abbrev": party,
            "color": party_color_official(party),
            "candidate": name,
            "votes": vote_info["votes"],
            "pct": vote_info["pct"],
        })

    party_list_by_number: dict[int, list[dict]] = {}
    for (number, party), vote_info in party_list_votes_by_key.items():
        party_list_by_number.setdefault(number, []).append({
            "party": party,
            "party_abbrev": party,
            "color": party_color_official(party),
            "votes": vote_info["votes"],
            "pct": vote_info["pct"],
        })

    results_by_number: dict[int, dict] = {}
    all_numbers = set(by_number) | set(party_list_by_number)
    for number in all_numbers:
        candidates = by_number.get(number, [])
        candidates.sort(key=lambda c: -c["votes"])
        for i, c in enumerate(candidates):
            c["won"] = i == 0
        party_list = party_list_by_number.get(number, [])
        party_list.sort(key=lambda p: -p["votes"])
        for i, p in enumerate(party_list):
            p["won"] = i == 0
        results_by_number[number] = {
            "candidates": candidates,
            "party_list": party_list,
            "source_url": config["results_excel_url"],
        }
    return results_by_number, unmatched


# A real official candidate-only-no-votes-yet workbook's own real section
# header, e.g. "4.1 Wahlkreis: 1 - Greifswald" -- marks the start of that
# one real constituency's own block of candidate rows in the sheet.
_MV_WAHLKREIS_HEADER_RE = re.compile(r"Wahlkreis:\s*(\d+)")


def _mv_format_candidate_name(first_name: str, family_name: str) -> str:
    """Mecklenburg-Vorpommern's own official candidate workbook bakes an
    academic title straight into the family-name cell as a real trailing
    ", Dr." / ", Prof. Dr." suffix (confirmed live, e.g. "Ringlepp, Dr.",
    "Schirmer, Prof. Dr.") rather than a separate title column -- moved
    to the front here ("Dr. Anne Ringlepp") to match every other
    candidate's own plain "First Last" order elsewhere in this app,
    rather than displaying the source's own literal "Anne Ringlepp, Dr."
    """
    if "," in family_name:
        family, _, title = family_name.partition(",")
        return f"{title.strip()} {first_name} {family.strip()}".strip()
    return f"{first_name} {family_name}".strip()


def _candidates_only_from_workbook(wb: "openpyxl.Workbook", sheet_name: str) -> dict[int, list[dict]]:
    """Real per-constituency DIRECT candidates (no votes -- this election
    hasn't happened yet) from a state returning officer's own official
    "Kreiswahlvorschläge nach Bewerberinnen und Bewerbern" workbook
    (confirmed live: Mecklenburg-Vorpommern's own real 2026 candidate
    directory, laiv-mv.de) -- one real section per constituency (see
    `_MV_WAHLKREIS_HEADER_RE`), each followed by that constituency's own
    real candidate rows (`Lfd. Nr.` int in column A) until the next
    section header or the sheet's own trailing blank-row marker.
    Genuinely no "won"/votes/pct here -- there's no real result to rank
    by yet, only who's actually running, so candidates are kept in the
    workbook's own real row order (already alphabetical-by-party-
    Landesliste-position, not a fabricated ranking).
    """
    ws = wb[sheet_name]
    by_number: dict[int, list[dict]] = {}
    current_number: int | None = None
    for row in ws.iter_rows(values_only=True):
        col_b = row[1]
        if isinstance(col_b, str):
            m = _MV_WAHLKREIS_HEADER_RE.search(col_b)
            if m:
                current_number = int(m.group(1))
                continue
        if current_number is None or not isinstance(row[0], int):
            continue
        party = row[1]
        family_name = row[3]
        first_name = row[4]
        if not party or not family_name:
            continue
        candidate = _mv_format_candidate_name(str(first_name or "").strip(), str(family_name).strip())
        by_number.setdefault(current_number, []).append({
            "party": party,
            "party_abbrev": party,
            "color": party_color_official(party),
            "candidate": candidate,
        })
    return by_number


def _official_candidates_only_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Real HTTP-fetching wrapper around `_candidates_only_from_workbook`,
    normalized to the same shape every other `results_source` produces
    (`{"candidates": [...], "party_list": [...], "source_url": ...}` per
    constituency number) so `build_state_geojson` never needs to know
    this state has no real votes yet -- `party_list` is always empty
    here (a real, honest absence: the second/list vote genuinely hasn't
    been cast, so there's no real per-constituency party-list breakdown
    to show, unlike a candidate name, which IS real and already known).
    """
    resp = requests.get(config["candidates_excel_url"], timeout=60)
    resp.raise_for_status()
    wb = openpyxl.load_workbook(io.BytesIO(resp.content), data_only=True)
    candidates_by_number = _candidates_only_from_workbook(wb, config["candidates_sheet_name"])
    results_by_number = {
        number: {"candidates": candidates, "party_list": [], "source_url": config["candidates_excel_url"]}
        for number, candidates in candidates_by_number.items()
    }
    return results_by_number, []


def _mv_votes_from_csv(text: str) -> dict[tuple[int, int], dict[str, dict]]:
    """Real per-constituency, per-vote-type party vote counts/percentages
    from Mecklenburg-Vorpommern's own official live-results CSV
    (l_wahlkreise.csv, see STATE_CONFIGS' own `results_csv_url` comment
    for the real source). Confirmed live layout: 4 real header/credit
    lines, a blank line, then the real column header row (index 5), then
    data rows -- TWO real rows per (constituency, vote type): one with
    `Ausgabe == "A"` (absolute vote counts) and one with `Ausgabe == "P"`
    (percentages), and `Erst-/Zweitstimme` distinguishing Erststimme (1)
    from Zweitstimme (2), all for the SAME constituency. Rather than
    assuming those two rows are always adjacent, this keys everything by
    (Wahlkreis, vote type) explicitly and merges the "A"/"P" values for
    that same key as each row is read, so real row order never matters.
    A cell value of "x" is this file's own real "not applicable" marker
    (this party didn't contest -- or wasn't on the ballot in -- this
    specific constituency), kept as `None` here, never coerced to 0.
    Returns {(wahlkreis, vote_type): {party_name: {"votes": int|None, "pct": float|None}}}.
    """
    lines = [l for l in text.splitlines() if l.strip()]
    header = lines[4].split(";")
    party_cols = header[12:]
    rows_by_key: dict[tuple[int, int], dict[str, dict]] = {}
    for line in lines[5:]:
        cells = line.split(";")
        if len(cells) < 12:
            continue
        ausgabe = cells[1]
        wahlkreis = int(cells[2])
        vote_type = int(cells[9])
        bucket = rows_by_key.setdefault((wahlkreis, vote_type), {})
        for i, party in enumerate(party_cols):
            col = 12 + i
            raw = cells[col].strip() if col < len(cells) else "x"
            value = None if raw in ("x", "") else float(raw.replace(",", "."))
            entry = bucket.setdefault(party, {"votes": None, "pct": None})
            if ausgabe == "A":
                entry["votes"] = int(value) if value is not None else None
            elif ausgabe == "P":
                # This file's own established convention (see e.g.
                # parse_statewide_results, dividing by 100) is a 0-1
                # FRACTION, not the 0-100 scale this CSV's own "P" rows
                # carry directly (e.g. "35,1" for 35.1%) -- same real,
                # confirmed bug as Berlin's own per-constituency parser
                # (see _parse_berlin_wahlkreis_page's own comment).
                entry["pct"] = value / 100 if value is not None else None
    return rows_by_key


def _official_csv_plus_candidates_by_number(config: dict) -> tuple[dict[int, dict], list[str]]:
    """Mecklenburg-Vorpommern's own two-real-source merge -- real
    candidate NAMES from the official candidate-nomination workbook (see
    `_candidates_only_from_workbook`, already built for this state
    pre-election) joined with real vote counts from the official live
    results CSV (see `_mv_votes_from_csv`), by (constituency number,
    party) -- the same real "votes file has no names, names file has no
    votes, merge by key" shape Rheinland-Pfalz's own official_excel
    results_source already uses, just a CSV instead of a second workbook
    on the votes side. `candidates` only ever lists REAL people who
    actually filed in that specific constituency (never every party the
    CSV happens to have a column for) -- a party with no real direct
    candidate there simply isn't in the workbook's own real per-
    constituency list, an honest omission, not a fabricated one.
    """
    cand_resp = requests.get(config["candidates_excel_url"], timeout=60)
    cand_resp.raise_for_status()
    wb = openpyxl.load_workbook(io.BytesIO(cand_resp.content), data_only=True)
    candidates_by_number = _candidates_only_from_workbook(wb, config["candidates_sheet_name"])

    csv_resp = _fetch_url_with_retry(config["results_csv_url"])
    votes = _mv_votes_from_csv(csv_resp.content.decode("iso-8859-1"))

    results_by_number: dict[int, dict] = {}
    unmatched: list[str] = []
    for number, candidates in candidates_by_number.items():
        erst = votes.get((number, 1), {})
        zweit = votes.get((number, 2), {})
        out_candidates = []
        for c in candidates:
            v = erst.get(c["party"], {"votes": None, "pct": None})
            out_candidates.append({**c, "votes": v["votes"], "pct": v["pct"], "won": False})
        counted = [c for c in out_candidates if c["votes"] is not None]
        if counted:
            top = max(counted, key=lambda c: c["votes"])
            for c in out_candidates:
                c["won"] = c is top
        else:
            unmatched.append(f"constituency {number}: no real Erststimme counts yet in the results CSV")
        out_party_list = [
            {
                "party": party,
                "party_abbrev": party,
                "color": party_color_official(party),
                "votes": v["votes"],
                "pct": v["pct"],
                "won": False,
            }
            for party, v in zweit.items()
            if v["votes"] is not None
        ]
        if out_party_list:
            top = max(out_party_list, key=lambda p: p["votes"])
            for p in out_party_list:
                p["won"] = p is top
        # Same real "highest votes first" order every other results_source
        # in this file already sorts into -- missing here was the same
        # real, confirmed bug as Berlin's own _parse_berlin_wahlkreis_page:
        # out_candidates started in the candidate-workbook's own row order
        # (alphabetical-by-Landesliste-position, not a vote ranking), so
        # whichever party happened to sit first/second there rendered at
        # the top of this app's own candidate list regardless of its real
        # result in that specific constituency. A `None` votes value (a
        # party's own real candidate wasn't matched to a CSV vote entry --
        # see the `v = erst.get(...)` fallback above) sorts last, never
        # crashing the comparison against a real int.
        out_candidates.sort(key=lambda c: -(c["votes"] if c["votes"] is not None else -1))
        out_party_list.sort(key=lambda p: -p["votes"])
        results_by_number[number] = {
            "candidates": out_candidates,
            "party_list": out_party_list,
            "source_url": config["results_csv_url"],
        }
    return results_by_number, unmatched


def fetch_and_reproject_geometry(url: str) -> gpd.GeoDataFrame:
    """Downloads the real official Wahlkreiskarte zip and reprojects it
    from its own real source CRS (Baden-Württemberg's own file publishes
    EPSG:31467, Gauss-Krüger zone 3/DHDN -- confirmed live, not assumed)
    to WGS84 (EPSG:4326), the plain lat/lon this app's own D3 rendering
    expects everywhere else.
    """
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
        geojson_name = next(n for n in zf.namelist() if n.lower().endswith(".geojson"))
        with zf.open(geojson_name) as f:
            gdf = gpd.read_file(f)
    return gdf.to_crs(4326)


def fetch_and_reproject_wfs_geojson(url: str) -> gpd.GeoDataFrame:
    """Downloads a real GeoJSON FeatureCollection directly from a state's
    own WFS (Web Feature Service) GetFeature endpoint -- unlike
    fetch_and_reproject_geometry's own zip-of-a-.geojson case, a WFS
    response is already raw GeoJSON (no zip to open), but still carries
    its own real source CRS as an embedded `crs` member (Berlin's own
    real WFS publishes EPSG:25833, ETRS89/UTM zone 33N -- confirmed
    live). Read from that member rather than hardcoded, so a future
    state whose own WFS happens to publish a different CRS doesn't
    silently reproject wrong.
    """
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    data = resp.json()
    crs_name = data.get("crs", {}).get("properties", {}).get("name")
    gdf = gpd.GeoDataFrame.from_features(data["features"], crs=crs_name)
    return gdf.to_crs(4326)


def fetch_and_reproject_shapefile(url: str, shapefile_name: str) -> gpd.GeoDataFrame:
    """Same real reprojection role as fetch_and_reproject_geometry, for a
    state whose own official zip is a genuine multi-layer Shapefile
    bundle (e.g. Rheinland-Pfalz's own zip has real county/
    Verbandsgemeinde/municipality/constituency boundaries all in one
    archive) rather than a single .geojson -- reads the ONE real layer
    this state's own config names (`shapefile_name`) via GDAL's own zip
    virtual filesystem, so the archive never needs extracting to disk.
    """
    resp = requests.get(url, timeout=120)
    resp.raise_for_status()
    with tempfile.NamedTemporaryFile(suffix=".zip", delete=False) as tmp:
        tmp.write(resp.content)
        tmp_path = tmp.name
    try:
        gdf = gpd.read_file(f"zip://{tmp_path}!{shapefile_name}")
    finally:
        os.unlink(tmp_path)
    return gdf.to_crs(4326)


def _normalize_ring_winding(gdf: gpd.GeoDataFrame) -> gpd.GeoDataFrame:
    """Re-orients every real polygon/multipolygon ring to a single,
    CONSISTENT winding direction (clockwise exterior rings, via shapely's
    own `orient(..., sign=-1.0)`) -- fixes a real, confirmed-live d3-geo
    rendering bug: a MultiPolygon constituency with more than one real
    part (e.g. a small real exclave) whose parts DISAGREE on winding
    direction (some parts clockwise, some counter-clockwise -- both
    Baden-Württemberg's own official GeoJSON and, separately, Rheinland-
    Pfalz's own official Shapefile publish this way) makes d3.geoPath's
    own projection/clip machinery lose track of which side of the ring
    is "inside", rendering that ONE feature as a solid rectangle
    covering the ENTIRE map instead of its own small real shape.
    Confirmed live against Baden-Württemberg's own real Leonberg/Ehingen/
    Ravensburg constituencies (each a real multi-part MultiPolygon with
    mixed-winding parts) -- normalizing every ring to the SAME direction
    (matching this pipeline's own dominant convention; the RFC 7946
    "correct" counter-clockwise direction was tried first and made
    MORE real constituencies break, not fewer, confirming this
    particular d3 setup expects the opposite of the GeoJSON spec's own
    convention) fixed all three without affecting any other real,
    already-correctly-rendering constituency.
    """
    gdf = gdf.copy()
    gdf["geometry"] = gdf["geometry"].apply(lambda geom: shapely_orient(geom, sign=-1.0))
    return gdf


def _load_state_geometry(config: dict) -> gpd.GeoDataFrame:
    """Dispatches to whichever real geometry format this state's own
    config uses (a plain `.geojson` zip by default, a multi-layer
    Shapefile zip for `geometry_format: "shapefile_zip"`, or a live WFS
    GetFeature response for `geometry_format: "wfs_geojson"`), returning
    a GeoDataFrame with clean "number" (int) and "name" (str) columns
    already applied -- so `build_state_geojson`'s own per-row loop never
    needs to know which real format or column-naming convention a given
    state's own official source happens to use. Ring winding is also
    normalized here (see `_normalize_ring_winding`) so every state gets
    the same real rendering-correctness fix regardless of format, and a
    state whose own source publishes at unnecessarily high resolution
    can set `geometry_simplify_tolerance` to get simplified here too.
    """
    number_field = config["geometry_number_field"]
    # Optional -- Berlin's own real WFS layer (agh2026_awk) carries no
    # real constituency-name field of its own at all (confirmed live:
    # just id/bez/awk), so its own results source supplies the real name
    # instead (see build_state_geojson's own name-fallback and
    # _berlin_live_results_by_number's own "name" key).
    name_field = config.get("geometry_name_field")
    if config.get("geometry_format") == "shapefile_zip":
        gdf = fetch_and_reproject_shapefile(config["geometry_url"], config["geometry_shapefile_name"])
        number_transform = config["geometry_number_transform"]
        name_transform = config.get("geometry_name_transform", lambda v: v)
        gdf["number"] = gdf[number_field].apply(number_transform)
        gdf["name"] = gdf[name_field].apply(name_transform) if name_field else ""
    elif config.get("geometry_format") == "wfs_geojson":
        gdf = fetch_and_reproject_wfs_geojson(config["geometry_url"])
        gdf["number"] = gdf[number_field].astype(int)
        gdf["name"] = gdf[name_field] if name_field else ""
    else:
        gdf = fetch_and_reproject_geometry(config["geometry_url"])
        gdf["number"] = gdf[number_field].astype(int)
        gdf["name"] = gdf[name_field]
    simplify_tolerance = config.get("geometry_simplify_tolerance")
    if simplify_tolerance is not None:
        gdf["geometry"] = gdf.geometry.simplify(simplify_tolerance, preserve_topology=True)
    return _normalize_ring_winding(gdf)


def build_state_geojson(state_key: str) -> tuple[int, list[str]]:
    """Merges the real official geometry with real per-constituency
    results (from whichever real source this state's own config says to
    use -- see STATE_CONFIGS' own `results_source`), writes the result to
    `output_path`. Returns (n_constituencies_with_results, [real,
    disclosed gaps -- a title that couldn't be matched/parsed, or a
    constituency with no result yet -- never silently skipped]).
    """
    config = STATE_CONFIGS[state_key]
    gdf = _load_state_geometry(config)

    if config["results_source"] == "official_live":
        results_by_number, unmatched = _official_live_results_by_number(config)
    elif config["results_source"] == "official_live_berlin":
        results_by_number, unmatched = _berlin_live_results_by_number(config)
    elif config["results_source"] == "official_excel":
        results_by_number, unmatched = _official_excel_results_by_number(config)
    elif config["results_source"] == "candidates_only_excel":
        results_by_number, unmatched = _official_candidates_only_by_number(config)
    elif config["results_source"] == "official_csv_plus_candidates":
        results_by_number, unmatched = _official_csv_plus_candidates_by_number(config)
    else:
        results_by_number, unmatched = _wikipedia_results_by_number(config)

    features = []
    n_with_results = 0
    for _, row in gdf.iterrows():
        number = row["number"]
        result = results_by_number.get(number)
        # The results source's own "name" wins when the geometry itself
        # doesn't carry a real constituency-name field (Berlin's own real
        # WFS layer -- see _load_state_geometry's own comment); every
        # other state's geometry already has a real name, so this is a
        # no-op there (result never carries a "name" key for them).
        name = (result.get("name") if result else None) or row["name"]
        geom = json.loads(gpd.GeoSeries([row.geometry]).to_json())["features"][0]["geometry"]
        props = {"id": number, "name": name}
        if result is not None:
            props["candidates"] = germany_statewide_votes.settle(result["candidates"], result.get("candidate_total"), candidates=True)
            props["party_list"] = germany_statewide_votes.settle(result.get("party_list", []), result.get("party_list_total"))
            props["source_url"] = result["source_url"]
            n_with_results += 1
        else:
            unmatched.append(f"constituency {number} ({name}): no matching result found")
        features.append({"type": "Feature", "id": number, "properties": props, "geometry": geom})

    collection_properties = {"source_attribution": config["geometry_source_attribution"]}
    # Statewide second-vote results/seats/leaders come from Wikipedia's own
    # infobox regardless of which real source `results_source` used for
    # the per-constituency first-vote breakdown above (see
    # fetch_state_infobox_text's own docstring for why) -- every state in
    # STATE_CONFIGS needs a real "main_article" for this, even
    # Sachsen-Anhalt, which has one purely for this purpose (see its own
    # config comment).
    infobox_text = fetch_state_infobox_text(config["main_article"])
    collection_properties["statewide_results"] = parse_statewide_results(infobox_text)
    germany_statewide_votes.apply(collection_properties["statewide_results"], Path(config["output_path"]).stem.removeprefix("germany_").removesuffix("_constituencies"))
    collection_properties["statewide_results"]["source_url"] = (
        f"https://en.wikipedia.org/wiki/{config['main_article'].replace(' ', '_')}"
    )

    out = {
        "type": "FeatureCollection",
        "properties": collection_properties,
        "features": features,
    }
    atomic_write_json(config["output_path"], out)
    return n_with_results, unmatched


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("state", choices=sorted(STATE_CONFIGS), help="Which state's Landtag election to scrape")
    args = parser.parse_args()
    n_with_results, unmatched = build_state_geojson(args.state)
    print(f"Loaded {n_with_results} constituencies with real results for {args.state}.")
    if unmatched:
        print(f"{len(unmatched)} real, disclosed gaps (no fabricated data):")
        for line in unmatched:
            print(f"  - {line}")


if __name__ == "__main__":
    main()

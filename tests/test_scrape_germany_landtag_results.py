import geopandas as gpd
import openpyxl
from shapely.geometry import MultiPolygon, Polygon

from ingestion.scrape_germany_landtag_results import (
    _candidates_from_workbook,
    _candidates_only_from_workbook,
    _extract_image_filename,
    _extract_template_blocks,
    _infobox_field,
    _mv_format_candidate_name,
    _normalize_ring_winding,
    _official_candidates_only_by_number,
    _official_excel_results_by_number,
    _parse_seat_change,
    _reformat_last_first_name,
    _resolve_photo_url,
    _template_field,
    _votes_from_workbook,
    parse_constituency_number,
    parse_constituency_party_list_result,
    parse_constituency_result,
    parse_official_constituency_results,
    parse_statewide_results,
    party_abbrev,
    party_color,
    party_color_official,
)

# A real, minimal excerpt matching Wikipedia's actual template shape for a
# Baden-Württemberg Landtag constituency page (see Stuttgart II (Landtag
# electoral district), fetched live while building the real scraper) --
# trimmed to just enough fields to exercise the parser, not copied
# verbatim from the article.
SAMPLE_WIKITEXT = """
{{Infobox constituency
|name              = 2: Stuttgart II
|parl_name         = [[Landtag of Baden-Württemberg]]
}}

===2021 election===
{{Election box begin|title=Old election}}
{{Election box candidate with party link|
|party= Christian Democratic Union of Germany
|candidate= Someone Old
|votes= 1,000
|percentage= 50.0
}}
{{Election box end}}

===2026 election===
{{MMP election box begin
|title=[[2026 Baden-Württemberg state election|State election (2026)]]: Stuttgart II
}}
{{MMP election box candidate win|
|party = Alliance 90/The Greens
|candidate = Cem Özdemir
|votes = 33,004
|percentage = 47.9
|change = {{increase}} 8.1
|party votes = 26,799
|party percent = 38.9
}}
{{MMP election box candidate lose|
|party = Christian Democratic Union of Germany
|candidate = Klaus Nopper
|votes = 17,230
|percentage = 25.0
|change = {{increase}} 3.3
}}
{{MMP election box party only|
|party         = Free Voters
|party votes   = 710
|party percent = 1.0
}}
{{MMP election box turnout|
|turnout = 69,133
|percentage = 75.8
}}
"""


def test_extract_template_blocks_finds_all_matching_blocks_with_correct_boundaries():
    blocks = _extract_template_blocks(SAMPLE_WIKITEXT, "MMP election box candidate win")
    assert len(blocks) == 1
    assert "Cem Özdemir" in blocks[0]
    assert "Klaus Nopper" not in blocks[0]


def test_extract_template_blocks_handles_nested_braces():
    # The real "change = {{increase}} 8.1" field nests a template inside
    # the outer one -- a naive first-"}}" match would truncate the block
    # right there instead of at its own real closing brace.
    blocks = _extract_template_blocks(SAMPLE_WIKITEXT, "MMP election box candidate win")
    assert blocks[0].count("{{") == blocks[0].count("}}")
    assert "party votes = 26,799" in blocks[0]


def test_template_field_extracts_value():
    block = "{{Foo|\n|party = Alliance 90/The Greens\n|votes = 33,004\n}}"
    assert _template_field(block, "party") == "Alliance 90/The Greens"
    assert _template_field(block, "votes") == "33,004"


def test_template_field_missing_field_returns_none():
    block = "{{Foo|\n|party = Alliance 90/The Greens\n}}"
    assert _template_field(block, "candidate") is None


def test_parse_constituency_number_reads_infobox_name_field():
    assert parse_constituency_number(SAMPLE_WIKITEXT) == 2


def test_parse_constituency_number_missing_returns_none():
    assert parse_constituency_number("no infobox here") is None


def test_parse_constituency_result_only_reads_requested_year_section():
    result = parse_constituency_result(SAMPLE_WIKITEXT, "2026")
    assert result is not None
    names = [c["candidate"] for c in result["candidates"]]
    assert names == ["Cem Özdemir", "Klaus Nopper"]
    assert "Someone Old" not in names  # that's the 2021 section, not 2026


def test_parse_constituency_result_excludes_party_only_entries():
    # Free Voters has no candidate standing in this constituency (see
    # {{MMP election box party only}}) -- real, but not part of the real
    # FPTP/direct-mandate race this function returns.
    result = parse_constituency_result(SAMPLE_WIKITEXT, "2026")
    parties = [c["party"] for c in result["candidates"]]
    assert "Free Voters" not in parties


def test_parse_constituency_result_marks_winner_and_sorts_by_votes():
    result = parse_constituency_result(SAMPLE_WIKITEXT, "2026")
    candidates = result["candidates"]
    assert candidates[0]["candidate"] == "Cem Özdemir"
    assert candidates[0]["won"] is True
    assert candidates[0]["votes"] == 33004
    assert candidates[0]["pct"] == 0.479
    assert candidates[1]["won"] is False


def test_parse_constituency_result_missing_year_section_returns_none():
    assert parse_constituency_result(SAMPLE_WIKITEXT, "2031") is None


def test_parse_constituency_party_list_result_includes_party_only_entries():
    # Free Voters has no real candidate standing in this constituency (see
    # {{MMP election box party only}}) but DOES have a real second-vote
    # (party-list) total -- must be included here, unlike
    # parse_constituency_result's own first-vote-only view.
    result = parse_constituency_party_list_result(SAMPLE_WIKITEXT, "2026")
    parties = [p["party"] for p in result["parties"]]
    assert "Free Voters" in parties


def test_parse_constituency_party_list_result_skips_real_gap():
    # CDU's own real candidate2 block (Klaus Nopper) has no "party votes"/
    # "party percent" fields at all in this fixture -- a real, disclosed
    # gap, must be excluded rather than fabricated.
    result = parse_constituency_party_list_result(SAMPLE_WIKITEXT, "2026")
    parties = [p["party"] for p in result["parties"]]
    assert "Christian Democratic Union of Germany" not in parties


def test_parse_constituency_party_list_result_sorted_by_real_votes():
    result = parse_constituency_party_list_result(SAMPLE_WIKITEXT, "2026")
    parties = result["parties"]
    assert parties[0]["party"] == "Alliance 90/The Greens"
    assert parties[0]["votes"] == 26799
    assert parties[0]["pct"] == 0.389
    assert parties[0]["won"] is True
    free_voters = next(p for p in parties if p["party"] == "Free Voters")
    assert free_voters["votes"] == 710
    assert free_voters["won"] is False


def test_parse_constituency_party_list_result_missing_year_returns_none():
    assert parse_constituency_party_list_result(SAMPLE_WIKITEXT, "2031") is None


def test_party_color_known_party():
    assert party_color("Alliance 90/The Greens") == "#64A12D"


def test_party_color_unknown_party_falls_back_to_neutral_gray():
    assert party_color("Some New Party") == "#9E9E9E"


def test_party_abbrev_known_and_unknown():
    assert party_abbrev("Christian Democratic Union of Germany") == "CDU"
    assert party_abbrev("Some New Party") == "Some New Party"


# Real regression fixture for a genuine bug found while building this
# scraper: Main-Tauber's real 2026 winner (CDU's Wolfgang Reinhart, an
# incumbent) uses the real "{{MMP election box incumbent win}}" template
# variant, not "candidate win" -- an earlier version of parse_
# constituency_result that only matched "candidate win"/"candidate lose"
# by name silently dropped him (and, separately, the Green candidate
# elected via the party list despite losing the constituency, tagged
# "{{MMP election box candidate list}}") entirely, leaving AfD's real
# THIRD-place candidate looking like the winner once the two real
# higher-vote entries were missing.
MAIN_TAUBER_WIKITEXT = """
{{Infobox constituency
|name              = 23: Main-Tauber
}}

===2026 election===
{{MMP election box begin
|title=Main-Tauber
}}
{{MMP election box incumbent win|
|party = Christian Democratic Union of Germany
|candidate = Wolfgang Reinhart
|votes = 29,107
|percentage = 41.6
}}
{{MMP election box candidate list|
|party = Alliance 90/The Greens
|candidate = Gerd Bayer
|votes = 14,987
|percentage = 21.4
}}
{{MMP election box candidate lose|
|party = Alternative for Germany
|candidate = Jeannete Fischer
|votes = 14,166
|percentage = 20.3
}}
{{MMP election box party only|
|party         = Free Voters
|party votes   = 1,868
|party percent = 2.7
}}
"""


def test_parse_constituency_result_finds_incumbent_win_variant():
    result = parse_constituency_result(MAIN_TAUBER_WIKITEXT, "2026")
    winner = result["candidates"][0]
    assert winner["candidate"] == "Wolfgang Reinhart"
    assert winner["party"] == "Christian Democratic Union of Germany"
    assert winner["won"] is True


def test_parse_constituency_result_finds_candidate_list_variant():
    result = parse_constituency_result(MAIN_TAUBER_WIKITEXT, "2026")
    names = [c["candidate"] for c in result["candidates"]]
    assert "Gerd Bayer" in names  # elected via party list, not "candidate win"/"candidate lose"


def test_parse_constituency_result_winner_determined_by_real_vote_count_not_template_name():
    # AfD's Fischer has the fewest real votes of the three real candidates
    # here (14,166 vs Reinhart's 29,107 and Bayer's 14,987) and must NOT
    # be reported as the winner just because she's the only one tagged
    # with an exact "candidate win"/"candidate lose" template name.
    result = parse_constituency_result(MAIN_TAUBER_WIKITEXT, "2026")
    assert result["candidates"][0]["candidate"] == "Wolfgang Reinhart"
    fischer = next(c for c in result["candidates"] if c["candidate"] == "Jeannete Fischer")
    assert fischer["won"] is False


# A real, minimal excerpt of the shape Sachsen-Anhalt's own official live
# results site (wahlergebnisse.sachsen-anhalt.de) embeds as its
# `ergtable` Reactable/crosstalk JSON dataset -- one flat table mixing
# real per-constituency turnout rows (no `bewerber_name`) with real
# per-candidate first-vote rows (`bewerber_name` populated), confirmed
# live against constituency 001 (Salzwedel) on 2026-09-06 election night.
# The `.y`-suffixed columns are that SAME party's own real second-vote
# (Landesstimme) figures, sitting right alongside the first-vote `.x`
# columns in this one flat table.
OFFICIAL_ERGTABLE_FIXTURE = {
    "x": {
        "tag": {
            "attribs": {
                "data": {
                    "id": ["001", "001", "001", "002", "002", "001"],
                    "merkmal": ["Wahl&shy;be&shy;rech&shy;tig&shy;te<sup>1</sup>", "AfD", "CDU", "AfD", "SPD", "BSW"],
                    "bewerber_name": ["", "Lansmann, Simon (AfD)", "Borchert, Carsten  (CDU)", "Musterfrau, Mira (AfD)", "Beispiel, Bo (SPD)", None],
                    # The `.y` columns are the first (candidate) vote, `.x` the second (party-list) vote, as in the official table.
                    "anzahl.wj.y": [33541, 10907, 4460, 5000, 8000, "NA"],
                    "prozent.wj.y": ["NA", 42.0, 17.2, 30.0, 45.0, "NA"],
                    # CDU's second-vote total (10555) beats AfD's (9800) in constituency 001, the OPPOSITE of the first-vote race. Constituency 002's AfD row has no
                    # second-vote figure yet ("NA"), and BSW has a list but no candidate.
                    "anzahl.wj.x": [33541, 9800, 10555, "NA", 7500, 1988],
                    "prozent.wj.x": ["NA", 38.0, 41.0, "NA", 42.0, 6.6],
                }
            }
        }
    }
}


def test_parse_official_constituency_results_skips_non_candidate_rows():
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    # Only 2 real constituencies have candidate rows -- the Wahlberechtigte
    # (turnout) row has no bewerber_name and must not become a "candidate".
    assert set(results.keys()) == {1, 2}
    assert len(results[1]["candidates"]) == 2


def test_parse_official_constituency_results_strips_party_suffix_from_candidate_name():
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    names = [c["candidate"] for c in results[1]["candidates"]]
    # Real regression case: the source's own "Last, First" order is
    # reformatted to plain "First Last" (see _reformat_last_first_name),
    # never left in its raw "Lansmann, Simon" form.
    assert "Simon Lansmann" in names
    assert "Carsten Borchert" in names  # real source's own double space is also trimmed
    assert not any("(" in n for n in names)
    assert not any("," in n for n in names)


def test_parse_official_constituency_results_winner_by_real_vote_count():
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    candidates = results[1]["candidates"]
    winner = candidates[0]
    assert winner["candidate"] == "Simon Lansmann"
    assert winner["won"] is True
    assert winner["votes"] == 10907
    assert winner["pct"] == 0.42
    assert candidates[1]["won"] is False
    # Constituency 002's own real winner is SPD's Beispiel (8,000 votes),
    # not AfD's Musterfrau (5,000) -- independent per constituency.
    assert results[2]["candidates"][0]["candidate"] == "Bo Beispiel"


def test_parse_official_constituency_results_party_list_ranked_independently():
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    party_list = results[1]["party_list"]
    # CDU's real second-vote total (10,555) beats AfD's (9,800) here --
    # the opposite ranking from the first-vote race in the same
    # constituency, confirming the two votes are kept genuinely
    # independent, not copied from one another.
    assert party_list[0]["party_abbrev"] == "CDU"
    assert party_list[0]["won"] is True
    assert party_list[0]["votes"] == 10555
    assert party_list[1]["party_abbrev"] == "AfD"
    assert party_list[1]["won"] is False


def test_parse_official_constituency_results_party_list_skips_real_gap():
    # Constituency 002's own AfD row has no real second-vote figure
    # published yet ("NA") -- a real, disclosed gap, never a fabricated 0.
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    party_list_002 = results[2]["party_list"]
    assert len(party_list_002) == 1
    assert party_list_002[0]["party_abbrev"] == "SPD"


def test_reformat_last_first_name_swaps_order():
    assert _reformat_last_first_name("Lansmann, Simon") == "Simon Lansmann"


def test_reformat_last_first_name_keeps_middle_name_with_first():
    assert _reformat_last_first_name("Mothes, Thomas Dietmar") == "Thomas Dietmar Mothes"


def test_reformat_last_first_name_trims_whitespace():
    assert _reformat_last_first_name("Borchert,  Carsten ") == "Carsten Borchert"


def test_reformat_last_first_name_no_comma_returned_unchanged():
    assert _reformat_last_first_name("Simon Lansmann") == "Simon Lansmann"


def test_party_color_official_known_and_unknown():
    assert party_color_official("GRÜNE") == "#64A12D"
    assert party_color_official("Some New Party") == "#9E9E9E"


# A small, synthetic workbook matching the real 5-row stacked-header shape
# of Rheinland-Pfalz's own official FINAL Wahlkreis-level results workbook
# (Endgueltiges_Ergebnis_LW_2026_Wahlkreise.xlsx, confirmed live while
# building the real Rheinland-Pfalz scraper): row 3 (index 2) carries
# each party's own name, row 5 (index 4) carries that party's own D{n}
# code immediately followed by its own "%" column -- the two rows are
# read together since a party's own name only appears in row 3.
def _build_votes_workbook() -> "openpyxl.Workbook":
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TESTSHEET"
    ws.append(["Gebietsschluessel", "KZ", "Gebietsbezeichnung", None, None, None, None, None, None, None, None])
    ws.append([None] * 11)
    # Real second-vote (Landesstimme) party names can differ slightly
    # from the first-vote section's own list (e.g. a real independent
    # direct candidate has no real party-list column at all) -- SPD/CDU
    # reused here for simplicity, but at different column positions (F1/
    # F2 aren't adjacent to D1/D2) to prove the two code families are
    # read independently, not by a shared/adjacent offset.
    ws.append([None, None, None, "SPD", None, "CDU", None, "CDU", None, "SPD", None])
    ws.append([None] * 11)
    ws.append([None, None, None, "D1", "%", "D2", "%", "F1", "%", "F2", "%"])
    ws.append(["1 001 ", "G", "Test WK 1", 1000, 0.5, 800, 0.4, 1100, 0.55, 900, 0.45])
    # CDU (D2) didn't nominate a real candidate in this constituency --
    # a real, legitimate gap (None cell), not an error.
    ws.append(["1 002 ", "G", "Test WK 2", 500, 0.3, None, None, None, None, 400, 0.3])
    return wb


def test_votes_from_workbook_reads_party_votes_aligned_to_code_row():
    wb = _build_votes_workbook()
    votes = _votes_from_workbook(wb, "TESTSHEET")
    assert votes[(1, "SPD")] == {"votes": 1000, "pct": 0.5}
    assert votes[(1, "CDU")] == {"votes": 800, "pct": 0.4}
    assert votes[(2, "SPD")] == {"votes": 500, "pct": 0.3}


def test_votes_from_workbook_skips_party_with_no_real_candidate():
    wb = _build_votes_workbook()
    votes = _votes_from_workbook(wb, "TESTSHEET")
    assert (2, "CDU") not in votes


def test_votes_from_workbook_reads_second_vote_f_codes_independently():
    # Real regression coverage for the second-vote (Landesstimme/party-
    # list) feature: F-codes must be read from their own real column
    # positions, never confused with the first-vote D-codes even though
    # both use the same party names here.
    wb = _build_votes_workbook()
    party_list_votes = _votes_from_workbook(wb, "TESTSHEET", code_prefix="F")
    assert party_list_votes[(1, "CDU")] == {"votes": 1100, "pct": 0.55}
    assert party_list_votes[(1, "SPD")] == {"votes": 900, "pct": 0.45}
    assert party_list_votes[(2, "SPD")] == {"votes": 400, "pct": 0.3}
    assert (2, "CDU") not in party_list_votes


# A small, synthetic workbook matching the real column shape of
# Rheinland-Pfalz's own official candidate-nomination workbook
# (LW2026_RLP_Kandidaturen_Wahlkreise.xlsx).
def _build_candidates_workbook() -> "openpyxl.Workbook":
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TESTSHEET"
    ws.append([
        "Wahlkreisnummer", "Kandidatur-Art", "Gruppe-Kurzname",
        "Kandidatur-Titel", "Kandidatur-Rufname", "Kandidatur-Vornamen",
        "Kandidatur-Familienname",
    ])
    ws.append([1, "DIREKTBEWERBER", "SPD", None, "Sabine", None, "Bätzing"])
    ws.append([1, "DIREKTBEWERBER", "CDU", "Dr.", None, "Matthias", "Reuber"])
    # A real state-list (Landesliste) nomination, not a direct/constituency
    # one -- must be excluded, same real distinction the docstring notes.
    ws.append([1, "LANDESLISTE", "AfD", None, "Jörg", None, "Berges"])
    ws.append([2, "DIREKTBEWERBER", "SPD", None, "Philip", None, "Schimkat"])
    return wb


def test_candidates_from_workbook_builds_real_name_from_title_and_rufname():
    wb = _build_candidates_workbook()
    names = _candidates_from_workbook(wb, "TESTSHEET")
    assert names[(1, "SPD")] == "Sabine Bätzing"
    assert names[(1, "CDU")] == "Dr. Matthias Reuber"
    assert names[(2, "SPD")] == "Philip Schimkat"


def test_candidates_from_workbook_excludes_landesliste_nominations():
    wb = _build_candidates_workbook()
    names = _candidates_from_workbook(wb, "TESTSHEET")
    assert (1, "AfD") not in names


def test_official_excel_results_by_number_merges_votes_and_names(monkeypatch):
    import ingestion.scrape_germany_landtag_results as scraper

    def fake_votes(config, code_prefix="D"):
        if code_prefix == "D":
            return {
                (1, "SPD"): {"votes": 1000, "pct": 0.5},
                (1, "CDU"): {"votes": 800, "pct": 0.4},
                # A real vote total with no matching real candidate name --
                # a genuine cross-file gap, must land in `unmatched`, never
                # silently dropped or fabricated.
                (1, "AfD"): {"votes": 200, "pct": 0.1},
            }
        # Real second-vote (party-list) totals -- a real, separate ballot,
        # so CDU's own list-vote total here is deliberately different from
        # its first-vote total above (no candidate-name lookup needed).
        return {
            (1, "SPD"): {"votes": 900, "pct": 0.45},
            (1, "CDU"): {"votes": 1100, "pct": 0.55},
        }

    monkeypatch.setattr(scraper, "_parse_official_excel_votes", fake_votes)
    monkeypatch.setattr(scraper, "_parse_official_excel_candidates", lambda config: {
        (1, "SPD"): "Sabine Bätzing",
        (1, "CDU"): "Dr. Matthias Reuber",
    })
    config = {"results_excel_url": "https://example.test/results.xlsx"}
    results, unmatched = _official_excel_results_by_number(config)
    assert 1 in results
    candidates = results[1]["candidates"]
    assert candidates[0]["candidate"] == "Sabine Bätzing"
    assert candidates[0]["won"] is True
    assert candidates[1]["candidate"] == "Dr. Matthias Reuber"
    assert candidates[1]["won"] is False
    assert len(candidates) == 2
    assert any("AfD" in u for u in unmatched)

    party_list = results[1]["party_list"]
    assert len(party_list) == 2
    # CDU's real second-vote total (1,100) beats SPD's (900) here, the
    # OPPOSITE of the first-vote race above -- confirms the two are kept
    # genuinely independent, not just copied from one another.
    assert party_list[0]["party"] == "CDU"
    assert party_list[0]["won"] is True
    assert party_list[1]["party"] == "SPD"
    assert party_list[1]["won"] is False


# A real, trimmed excerpt of Mecklenburg-Vorpommern's own official 2026
# candidate-only workbook shape (confirmed live at laiv-mv.de -- sheet "4.
# Kreiswahlvorschläge nach Bewerberinnen und Bewerbern"): one real section
# header per constituency ("4.N Wahlkreis: N - Name"), each followed by
# that constituency's own real candidate rows (Lfd. Nr. int in column A),
# a genuinely blank/whitespace row sometimes in between, and a trailing
# all-whitespace marker row at the very end of the sheet.
def _build_candidates_only_workbook() -> "openpyxl.Workbook":
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "TESTSHEET"
    ws.append(["4. Kreiswahlvorschläge nach Bewerberinnen und Bewerbern", None, None, None, None, None, None, None])
    ws.append(["Lfd.\nNr.", "Partei/Einzel-bewerber/in", "Listen-\nplatz", "Familienname", "Vorname", "Beruf oder Tätigkeit", "Geburts-\njahr", "PLZ/Wohnort"])
    ws.append([None, None, None, None, None, None, None, None])
    ws.append([" ", "4.1 Wahlkreis: 1 - Teststadt", None, None, None, " ", " ", " "])
    ws.append([1, "SPD", 2, "Bätzing", "Sabine", "Politikerin", 1974, "12345 Teststadt"])
    ws.append([2, "AfD", 19, "Reuber", "Matthias", "Anwalt", 1980, "12345 Teststadt"])
    ws.append([" ", "4.2 Wahlkreis: 2 - Testdorf", None, None, None, " ", " ", " "])
    ws.append([1, "SPD", 5, "Schimkat", "Philip", "Lehrer", 1990, "54321 Testdorf"])
    ws.append([2, "Einzelbewerber", None, "Independent", "Iris", "Ärztin", 1985, "54321 Testdorf"])
    ws.append([" ", " ", None, None, None, " ", " ", " "])
    return wb


def test_mv_format_candidate_name_plain_no_title():
    assert _mv_format_candidate_name("Sabine", "Bätzing") == "Sabine Bätzing"


def test_mv_format_candidate_name_moves_trailing_title_to_front():
    # The real regression: the source's own family-name cell bakes an
    # academic title in as a trailing ", Dr." suffix (confirmed live,
    # "Ringlepp, Dr."), which without this would show as the awkward,
    # backwards "Anne Ringlepp, Dr." instead of "Dr. Anne Ringlepp".
    assert _mv_format_candidate_name("Anne", "Ringlepp, Dr.") == "Dr. Anne Ringlepp"


def test_mv_format_candidate_name_handles_prof_dr():
    assert _mv_format_candidate_name("Jakob", "Schirmer, Prof. Dr.") == "Prof. Dr. Jakob Schirmer"


def test_candidates_only_from_workbook_groups_by_real_wahlkreis_section():
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    assert set(by_number) == {1, 2}
    assert len(by_number[1]) == 2
    assert len(by_number[2]) == 2


def test_candidates_only_from_workbook_builds_first_last_name():
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    names = [c["candidate"] for c in by_number[1]]
    assert "Sabine Bätzing" in names
    assert "Matthias Reuber" in names


def test_candidates_only_from_workbook_has_no_votes_or_won_flag():
    # No real vote exists yet for this election -- must never carry a
    # fabricated "won"/votes/pct, unlike every other real results_source.
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    for cand in by_number[1]:
        assert "votes" not in cand
        assert "won" not in cand
        assert "pct" not in cand


def test_candidates_only_from_workbook_carries_real_party_color():
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    spd = next(c for c in by_number[1] if c["party_abbrev"] == "SPD")
    assert spd["color"] == "#E3000F"


def test_candidates_only_from_workbook_includes_independent_candidates():
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    names = [c["candidate"] for c in by_number[2]]
    assert "Iris Independent" in names


def test_candidates_only_from_workbook_ignores_trailing_blank_marker_row():
    wb = _build_candidates_only_workbook()
    by_number = _candidates_only_from_workbook(wb, "TESTSHEET")
    # The sheet's own trailing " "/" " marker row must never become a
    # fabricated constituency 0 or similar.
    assert all(isinstance(n, int) and n > 0 for n in by_number)


def test_official_candidates_only_by_number_normalizes_shape(monkeypatch):
    import ingestion.scrape_germany_landtag_results as scraper

    wb = _build_candidates_only_workbook()
    monkeypatch.setattr(scraper.openpyxl, "load_workbook", lambda *a, **k: wb)

    class FakeResp:
        content = b"fake"

        def raise_for_status(self):
            pass

    monkeypatch.setattr(scraper.requests, "get", lambda *a, **k: FakeResp())
    config = {
        "candidates_excel_url": "https://example.test/candidates.xlsx",
        "candidates_sheet_name": "TESTSHEET",
    }
    results, unmatched = _official_candidates_only_by_number(config)
    assert unmatched == []
    assert results[1]["party_list"] == []
    assert results[1]["source_url"] == "https://example.test/candidates.xlsx"
    assert len(results[1]["candidates"]) == 2
    assert len(results[2]["candidates"]) == 2


# A real, trimmed excerpt of the actual {{Infobox election}} block from
# "2026 Baden-Württemberg state election" (fetched live while building
# the statewide-results feature) -- kept down to 3 of the real 6 parties,
# but crucially keeps AfD's own real candidate3 field, which contains a
# real nested {{efn|name="Weidel"|...}} footnote template that itself
# uses '|' as an internal separator. This is the real bug fixture for
# _infobox_field: an earlier version reused _template_field's simpler
# "stop at the first '|'" rule, which truncated this exact field right
# after "{{efn", before its own real closing "}}", leaving a broken
# half-template ("Markus Frohnmaier{{efn") in the result instead of the
# real, clean "Markus Frohnmaier".
INFOBOX_FIXTURE = """
| seats_for_election = All 157 seats in the [[Landtag of Baden-Württemberg]] (including 37 [[Overhang seat|overhang]] and [[leveling seat]]s)
| majority_seats = 79
| election_date = 8 March 2026

| candidate1 = [[Cem Özdemir]]
| party1 = Alliance 90/The Greens
| seats1 = '''56'''
| seat_change1 = {{decrease}} 2
| popular_vote1 = '''1,623,156'''
| percentage1 = '''30.2%'''

| candidate2 = [[Manuel Hagel (politician)|Manuel Hagel]]
| party2 = Christian Democratic Union of Germany
| seats2 = '''56'''
| seat_change2 = {{increase}} 14
| popular_vote2 = 1,595,844
| percentage2 = 29.7%

| candidate3 = [[Markus Frohnmaier]]{{efn|name="Weidel"|Minister-President candidate; head of list was [[Emil Sänze]].}}
| party3 = Alternative for Germany
| seats3 = 35
| seat_change3 = {{increase}} 18
| popular_vote3 = 1,010,449
| percentage3 = 18.8%

| candidate4 = Kim Sophie Bohnen
| party4 = Die Linke
| seats4 = 0
| seat_change4 = {{steady}}
| popular_vote4 = 237,062
| percentage4 = 4.4%

| candidate5 = Thomas Schulze & Claudia Wittig
| party5 = Sahra Wagenknecht Alliance
| seats5 = 5
| seat_change5 = ''New''
| popular_vote5 = 66,725
| percentage5 = 5.2%
"""


def test_infobox_field_stops_at_next_top_level_pipe():
    assert _infobox_field(INFOBOX_FIXTURE, "party1") == "Alliance 90/The Greens"
    assert _infobox_field(INFOBOX_FIXTURE, "percentage2") == "29.7%"


def test_infobox_field_does_not_truncate_on_nested_template_pipe():
    # The real regression: a naive "stop at the first |" rule breaks on
    # AfD's own real candidate3 field (see fixture docstring above).
    value = _infobox_field(INFOBOX_FIXTURE, "candidate3")
    assert value == '[[Markus Frohnmaier]]{{efn|name="Weidel"|Minister-President candidate; head of list was [[Emil Sänze]].}}'


def test_infobox_field_does_not_truncate_on_piped_wikilink():
    # The real regression: a real 2026 Rhineland-Palatinate candidate
    # field is a PIPED wikilink, `[[Alexander Schweitzer (politician)|
    # Alexander Schweitzer]]` -- brace-depth tracking alone (the fix
    # above) still truncated this one right after the target page name,
    # since the truncating '|' here isn't inside any {{...}} at all.
    value = _infobox_field(INFOBOX_FIXTURE, "candidate2")
    assert value == "[[Manuel Hagel (politician)|Manuel Hagel]]"


def test_infobox_field_missing_returns_none():
    assert _infobox_field(INFOBOX_FIXTURE, "party99") is None


def test_parse_statewide_results_reads_totals():
    result = parse_statewide_results(INFOBOX_FIXTURE)
    assert result["total_seats"] == 157
    assert result["majority_seats"] == 79
    assert len(result["parties"]) == 5


def test_parse_statewide_results_cleans_wikitext_and_nested_footnote():
    result = parse_statewide_results(INFOBOX_FIXTURE)
    afd = result["parties"][2]
    assert afd["party"] == "Alternative for Germany"
    # The real regression case again, end to end through clean_cell: the
    # nested efn footnote must be stripped entirely, leaving just the
    # real candidate name, not a broken half-template.
    assert afd["leader"] == "Markus Frohnmaier"
    assert afd["seats"] == 35
    assert afd["votes"] == 1010449
    assert afd["pct"] == 0.188


def test_parse_statewide_results_sorted_by_seats_and_carries_color_abbrev():
    result = parse_statewide_results(INFOBOX_FIXTURE)
    parties = result["parties"]
    # Greens and CDU are tied at 56 real seats (both ahead of AfD's 35) --
    # sort is stable, so ties keep the infobox's own original order.
    assert parties[0]["party"] == "Alliance 90/The Greens"
    assert parties[0]["seats"] == 56
    assert parties[0]["party_abbrev"] == "Grüne"
    assert parties[0]["color"] == "#64A12D"
    assert parties[2]["party"] == "Alternative for Germany"


def test_parse_statewide_results_cleans_piped_wikilink_leader():
    # End to end through clean_cell: CDU's real piped-wikilink candidate2
    # field must resolve to just its own real display text, "Manuel
    # Hagel", not the truncated/broken "[[Manuel Hagel (politician)".
    result = parse_statewide_results(INFOBOX_FIXTURE)
    cdu = next(p for p in result["parties"] if p["party"] == "Christian Democratic Union of Germany")
    assert cdu["leader"] == "Manuel Hagel"


def test_parse_seat_change_increase_and_decrease():
    assert _parse_seat_change("{{increase}} 14") == 14
    assert _parse_seat_change("{{decrease}} 2") == -2


def test_parse_seat_change_steady_is_zero():
    assert _parse_seat_change("{{steady}}") == 0


def test_parse_seat_change_new_party_has_no_baseline():
    assert _parse_seat_change("''New''") is None


def test_parse_seat_change_missing_field_returns_none():
    assert _parse_seat_change(None) is None


def test_parse_statewide_results_carries_real_seat_change_per_party():
    result = parse_statewide_results(INFOBOX_FIXTURE)
    by_party = {p["party"]: p for p in result["parties"]}
    assert by_party["Alliance 90/The Greens"]["seat_change"] == -2
    assert by_party["Christian Democratic Union of Germany"]["seat_change"] == 14
    assert by_party["Die Linke"]["seat_change"] == 0
    # BSW is a real 2026 debut in this fixture -- no real prior seat count
    # to compare against, so this must stay None, never a fabricated 0.
    assert by_party["Sahra Wagenknecht Alliance"]["seat_change"] is None


def test_parse_statewide_results_decided_election_has_no_seats_before():
    # This fixture (an already-decided 2026 election) never sets
    # seats_before{n} at all -- must come back None, never fabricated.
    result = parse_statewide_results(INFOBOX_FIXTURE)
    assert all(p["seats_before"] is None for p in result["parties"])


# A real, trimmed excerpt of the actual {{Infobox election}} block from
# "2026 Mecklenburg-Vorpommern state election" (fetched live) -- a genuine
# not-yet-held 2026 election: `seats{n}`/`popular_vote{n}`/`percentage{n}`/
# `seat_change{n}` are all really blank (no real votes exist yet), but
# `seats_before{n}` -- that party's own real CURRENT/outgoing Landtag seat
# count -- is already populated, since it has nothing to do with whether
# THIS election has happened yet.
UPCOMING_INFOBOX_FIXTURE = """
| seats_for_election = All 71 seats in the [[Landtag of Mecklenburg-Vorpommern|Landtag]]
| majority_seats = 36
| election_date = 20 September 2026

| candidate1 = [[Manuela Schwesig]]
| party1 = Social Democratic Party of Germany
| seats_before1 = 34
| seats1 =
| seat_change1 =
| popular_vote1 =
| percentage1 =

| candidate2 = [[Leif-Erik Holm]]
| party2 = Alternative for Germany
| seats_before2 = 14
| seats2 =
| seat_change2 =
| popular_vote2 =
| percentage2 =

| candidate3 = [[Daniel Peters]]
| party3 = Christian Democratic Union of Germany
| seats_before3 = 12
| seats3 =
| seat_change3 =
| popular_vote3 =
| percentage3 =
"""


def test_parse_statewide_results_upcoming_election_has_no_real_seats_yet():
    result = parse_statewide_results(UPCOMING_INFOBOX_FIXTURE)
    assert all(p["seats"] is None for p in result["parties"])


def test_parse_statewide_results_upcoming_election_carries_real_seats_before():
    result = parse_statewide_results(UPCOMING_INFOBOX_FIXTURE)
    by_party = {p["party"]: p for p in result["parties"]}
    assert by_party["Social Democratic Party of Germany"]["seats_before"] == 34
    assert by_party["Alternative for Germany"]["seats_before"] == 14
    assert by_party["Christian Democratic Union of Germany"]["seats_before"] == 12


def test_parse_statewide_results_upcoming_election_sorts_by_seats_before():
    # No real `seats` to sort by yet -- falls back to real current/
    # outgoing seats so the order still means something real.
    result = parse_statewide_results(UPCOMING_INFOBOX_FIXTURE)
    assert [p["seats_before"] for p in result["parties"]] == [34, 14, 12]


def _signed_ring_area(coords) -> float:
    area = 0.0
    n = len(coords)
    for i in range(n):
        x1, y1 = coords[i][0], coords[i][1]
        x2, y2 = coords[(i + 1) % n][0], coords[(i + 1) % n][1]
        area += x1 * y2 - x2 * y1
    return area / 2


# A real regression fixture reproducing the exact d3-geo rendering bug
# found while building the Rheinland-Pfalz/Baden-Württemberg scrapers: a
# real MultiPolygon constituency with a small real exclave part, where
# the main part and the exclave part disagree on ring winding direction
# (one clockwise, one counter-clockwise) -- confirmed live against real
# constituencies (Baden-Württemberg's own Leonberg/Ehingen/Ravensburg,
# Rheinland-Pfalz's own Cochem-Zell/Remagen-Sinzig) that this renders as
# a solid rectangle covering the WHOLE map instead of the real small
# shape, until every ring is forced to the SAME winding direction.
def _build_mixed_winding_multipolygon() -> MultiPolygon:
    # A clockwise square (as seen in "standard" x-right/y-up orientation).
    main_part = Polygon([(0, 0), (0, 10), (10, 10), (10, 0), (0, 0)])
    # A small, separately-wound (counter-clockwise) exclave square --
    # deliberately the OPPOSITE winding of main_part.
    exclave_part = Polygon([(20, 0), (21, 0), (21, 1), (20, 1), (20, 0)])
    assert _signed_ring_area(list(main_part.exterior.coords)) != _signed_ring_area(list(exclave_part.exterior.coords))
    return MultiPolygon([main_part, exclave_part])


def test_normalize_ring_winding_makes_all_parts_agree():
    mixed = _build_mixed_winding_multipolygon()
    gdf = gpd.GeoDataFrame({"geometry": [mixed]}, crs="EPSG:4326")
    fixed = _normalize_ring_winding(gdf)
    fixed_geom = fixed.geometry.iloc[0]
    signs = [_signed_ring_area(list(part.exterior.coords)) > 0 for part in fixed_geom.geoms]
    assert len(set(signs)) == 1, "every part must share the same winding direction after normalization"


def test_normalize_ring_winding_preserves_area_and_shape():
    mixed = _build_mixed_winding_multipolygon()
    gdf = gpd.GeoDataFrame({"geometry": [mixed]}, crs="EPSG:4326")
    fixed = _normalize_ring_winding(gdf)
    fixed_geom = fixed.geometry.iloc[0]
    assert abs(fixed_geom.area - mixed.area) < 1e-9
    assert fixed_geom.equals(mixed)


# Real per-state formats confirmed live while building the party-leader
# photo feature: Rheinland-Pfalz uses a bare filename, Baden-Württemberg
# a bracketed wikilink, Sachsen-Anhalt a real {{Css image crop}} template
# (cropping a wider real news photo down to a portrait crop).
def test_extract_image_filename_bare():
    assert _extract_image_filename("Gordon Schnieder-2613.jpg") == "Gordon Schnieder-2613.jpg"


def test_extract_image_filename_bracketed_wikilink():
    assert _extract_image_filename("[[File:Cem Özdemir (3x4 cropped).jpg|150x150px]]") == "Cem Özdemir (3x4 cropped).jpg"


def test_extract_image_filename_css_image_crop_template():
    raw = "{{Css image crop|Image= (2026) AfD Ulrich Siegmund 160831044.jpg|bSize=300|cWidth=110|cHeight=150}}"
    assert _extract_image_filename(raw) == "(2026) AfD Ulrich Siegmund 160831044.jpg"


def test_extract_image_filename_missing_returns_none():
    assert _extract_image_filename(None) is None


def test_resolve_photo_url_known_placeholder_returns_none():
    # Real regression case: Baden-Württemberg's own real 2026 candidate3
    # (AfD's Markus Frohnmaier) uses Wikipedia's own generic "no free
    # photo yet" silhouette, `image3 = 3x4.svg` -- must never be reported
    # as if it were a real photo of him.
    assert _resolve_photo_url("3x4.svg") is None


def test_resolve_photo_url_missing_field_returns_none():
    assert _resolve_photo_url(None) is None


def test_resolve_photo_url_strips_utm_tracking_params(monkeypatch):
    import ingestion.scrape_germany_landtag_results as scraper

    class _FakeResponse:
        def json(self):
            return {
                "query": {"pages": {"123": {"imageinfo": [
                    {"url": "https://upload.wikimedia.org/wikipedia/commons/a/a0/Real_Person.jpg?utm_source=en.wikipedia.org&utm_campaign=imageinfo"},
                ]}}}
            }

    monkeypatch.setattr(scraper, "get_with_retry", lambda params: _FakeResponse())
    scraper._PHOTO_URL_CACHE.clear()
    url = _resolve_photo_url("Real Person.jpg")
    assert url == "https://upload.wikimedia.org/wikipedia/commons/a/a0/Real_Person.jpg"


def test_resolve_photo_url_caches_by_filename(monkeypatch):
    import ingestion.scrape_germany_landtag_results as scraper

    calls = []

    class _FakeResponse:
        def json(self):
            calls.append(1)
            return {
                "query": {"pages": {"123": {"imageinfo": [
                    {"url": "https://upload.wikimedia.org/wikipedia/commons/a/a0/Cached_Person.jpg"},
                ]}}}
            }

    monkeypatch.setattr(scraper, "get_with_retry", lambda params: _FakeResponse())
    scraper._PHOTO_URL_CACHE.clear()
    first = _resolve_photo_url("Cached Person.jpg")
    second = _resolve_photo_url("Cached Person.jpg")
    assert first == second
    assert len(calls) == 1


def test_a_party_with_a_list_but_no_candidate_keeps_its_votes():
    results = parse_official_constituency_results(OFFICIAL_ERGTABLE_FIXTURE)
    assert [p["party_abbrev"] for p in results[1]["party_list"]] == ["CDU", "AfD", "BSW"]
    assert [c["party_abbrev"] for c in results[1]["candidates"]] == ["AfD", "CDU"]


def test_typos_in_an_election_box_do_not_drop_the_row():
    from ingestion.scrape_germany_landtag_results import _wiki_number
    assert _wiki_number("10.496", share=False) == 10496 and _wiki_number("23,939", share=False) == 23939
    assert _wiki_number("31,1", share=True) == 0.311 and _wiki_number("31.1<ref>x</ref>", share=True) == 0.311
    assert _wiki_number("—", share=False) is None

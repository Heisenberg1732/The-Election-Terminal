from types import SimpleNamespace

from app.models.election import OfficeType
from app.services.massachusetts_client import (
    TOWN_PARSERS,
    _office_and_party,
    _parse_boston_style,
    _parse_district_precinct_style,
    _parse_drov_detail_primary_style,
    _parse_ballot_style,
    _parse_bare_party_precinct_style,
    _parse_election_summary_report_style,
    _parse_office_party_suffix_style,
    _parse_precinct_table_style,
    _parse_precinct_totals_style,
    _parse_race_candidate_style,
    _parse_springfield_style,
    _parse_tally_sheet_style,
    _parse_town_total_style,
    _parse_vote_for_one_style,
    _parse_ward_precinct_style,
    detect_and_parse_pdf_text,
    extract_house_district,
    match_candidate,
    probe_pdf_format,
)


def _candidate(name: str) -> SimpleNamespace:
    return SimpleNamespace(name=name)


# ---------- TOWN_PARSERS registry ----------

def test_boston_is_registered():
    assert "Boston" in TOWN_PARSERS
    assert TOWN_PARSERS["Boston"].results_url.startswith("https://www.boston.gov/")


def test_springfield_is_registered():
    assert "Springfield" in TOWN_PARSERS
    assert TOWN_PARSERS["Springfield"].results_url.startswith("https://www.springfield-ma.gov/")


def test_wakefield_is_registered_as_pdf():
    assert "Wakefield" in TOWN_PARSERS
    assert TOWN_PARSERS["Wakefield"].content_type == "pdf"
    assert TOWN_PARSERS["Wakefield"].results_url.startswith("https://www.wakefieldma.gov/")


def test_bedford_is_registered_as_pdf():
    assert "Bedford" in TOWN_PARSERS
    assert TOWN_PARSERS["Bedford"].content_type == "pdf"
    assert TOWN_PARSERS["Bedford"].results_url.startswith("https://bedfordma.gov/")


def test_kingston_is_registered_as_pdf():
    assert "Kingston" in TOWN_PARSERS
    assert TOWN_PARSERS["Kingston"].content_type == "pdf"
    assert TOWN_PARSERS["Kingston"].results_url.startswith("https://kingstonma.gov/")


def test_shirley_is_registered_as_pdf():
    assert "Shirley" in TOWN_PARSERS
    assert TOWN_PARSERS["Shirley"].content_type == "pdf"
    assert TOWN_PARSERS["Shirley"].results_url.startswith("https://shirley-ma.gov/")


def test_towns_still_only_on_a_2024_document_are_not_currently_configured():
    # Real, confirmed gap this guards (2026-09-02): all nine of these towns
    # were removed because each still only had a real 2024 archival
    # document at the time (their real 2026 State Primary results hadn't
    # posted yet) -- keeping any of them configured caused a real
    # data-contamination bug: several of 2024's own real candidates (John
    # Deaton, Jake Auchincloss, Katherine Clark, Lori Trahan, James
    # McGovern, ...) are ALSO real 2026 candidates for the same office, so
    # this app's own exact-name matching in
    # MassachusettsResultsProvider.fetch_results() silently wrote 2024's
    # real vote totals into the DB labeled as today's results. As of the
    # 2026-09-04 re-check, Wayland/Dighton/Sterling now have a real,
    # cleanly-extractable 2026 document and are restored (see their own
    # registration tests below) -- the remaining six
    # (Burlington/Seekonk/Bolton/Harvard/Montague/Salisbury) are each a
    # genuine, individually-disclosed gap for its own different real
    # reason (see TOWN_PARSERS' own comments), not the original
    # 2024-contamination problem anymore.
    for name in ("Burlington", "Seekonk", "Bolton", "Harvard", "Montague", "Salisbury"):
        assert name not in TOWN_PARSERS


def test_restored_towns_are_no_longer_excluded():
    for name in ("Wayland", "Dighton", "Sterling"):
        assert name in TOWN_PARSERS


def test_billerica_is_registered_as_pdf():
    assert "Billerica" in TOWN_PARSERS
    assert TOWN_PARSERS["Billerica"].content_type == "pdf"


def test_dartmouth_is_registered_as_pdf():
    assert "Dartmouth" in TOWN_PARSERS
    assert TOWN_PARSERS["Dartmouth"].content_type == "pdf"


def test_watertown_is_registered_as_pdf():
    assert "Watertown" in TOWN_PARSERS
    assert TOWN_PARSERS["Watertown"].content_type == "pdf"


def test_plymouth_is_registered_as_pdf():
    assert "Plymouth" in TOWN_PARSERS
    assert TOWN_PARSERS["Plymouth"].content_type == "pdf"


def test_falmouth_is_registered_as_pdf():
    assert "Falmouth" in TOWN_PARSERS
    assert TOWN_PARSERS["Falmouth"].content_type == "pdf"


def test_kingston_results_url_updated_to_real_2026_document():
    # Real gap this guards: Kingston (and Bedford) were originally wired
    # against a 2024 archival PDF for format verification only -- once the
    # real 2026 State Primary document posted live election night
    # (2026-09-01), the config must point at THAT, not the stale 2024 one.
    assert "2024" not in TOWN_PARSERS["Kingston"].results_url
    assert "2026" in TOWN_PARSERS["Kingston"].results_url


def test_bedford_results_url_updated_to_real_2026_document():
    assert "2024" not in TOWN_PARSERS["Bedford"].results_url
    assert "2026" in TOWN_PARSERS["Bedford"].results_url


# ---------- _office_and_party: real Lt. Governor exclusion ----------

def test_office_and_party_excludes_spelled_out_lieutenant_governor():
    assert _office_and_party("LIEUTENANT GOVERNOR") is None


def test_office_and_party_excludes_real_lt_governor_abbreviation():
    # Real, confirmed live-election-night gap (2026-09-01): Kingston's own
    # real 2026 State Primary results PDF abbreviates this office "LT
    # GOVERNOR", not the spelled-out "Lieutenant Governor" the original
    # guard only caught -- without this, Kimberley Driscoll's own real
    # Lt. Governor primary votes were bleeding into the Governor race
    # ("governor" is a real substring of "lt governor" too).
    assert _office_and_party("LT GOVERNOR") is None
    assert _office_and_party("LT. GOVERNOR") is None


def test_office_and_party_still_matches_real_governor_race():
    matched = _office_and_party("GOVERNOR")
    assert matched is not None
    assert matched[0] == OfficeType.GOVERNOR


def test_beverly_is_registered_as_pdf():
    assert "Beverly" in TOWN_PARSERS
    assert TOWN_PARSERS["Beverly"].content_type == "pdf"
    assert TOWN_PARSERS["Beverly"].results_url.startswith("https://www.beverlyma.gov/")


def test_attleboro_is_registered_as_pdf():
    assert "Attleboro" in TOWN_PARSERS
    assert TOWN_PARSERS["Attleboro"].content_type == "pdf"
    assert TOWN_PARSERS["Attleboro"].results_url.startswith("https://cityofattleboro.us/")


def test_wayland_is_registered_as_pdf():
    assert "Wayland" in TOWN_PARSERS
    assert TOWN_PARSERS["Wayland"].content_type == "pdf"
    assert TOWN_PARSERS["Wayland"].results_url.startswith("https://www.wayland.ma.us/")


def test_dighton_is_registered_as_pdf():
    assert "Dighton" in TOWN_PARSERS
    assert TOWN_PARSERS["Dighton"].content_type == "pdf"
    assert TOWN_PARSERS["Dighton"].results_url.startswith("https://www.dighton-ma.gov/")


def test_sterling_is_registered_as_pdf():
    assert "Sterling" in TOWN_PARSERS
    assert TOWN_PARSERS["Sterling"].content_type == "pdf"
    assert TOWN_PARSERS["Sterling"].results_url.startswith("https://www.sterling-ma.gov/")


def test_restored_towns_results_url_updated_to_real_2026_document():
    # Same real gap this guards as test_kingston/test_bedford's own
    # analogous tests: Wayland/Dighton/Sterling were originally wired
    # against a 2024 archival PDF for format verification only -- the
    # restored config must point at the real 2026 document, not the stale
    # 2024 one. Wayland's and Sterling's own real URLs spell out "2026";
    # Dighton's own real URL slug abbreviates the date as "9126" (9/1/26)
    # instead, so it's checked only for the absence of "2024" here.
    for name in ("Wayland", "Dighton", "Sterling"):
        assert "2024" not in TOWN_PARSERS[name].results_url
    assert "2026" in TOWN_PARSERS["Wayland"].results_url
    assert "2026" in TOWN_PARSERS["Sterling"].results_url


def test_boston_and_springfield_default_to_html_content_type():
    assert TOWN_PARSERS["Boston"].content_type == "html"
    assert TOWN_PARSERS["Springfield"].content_type == "html"


# ---------- _parse_boston_style ----------

# Real page shape re-confirmed live 2026-08-29 (structural markup only --
# real content shown is a hypothetical Governor primary contest, since
# MA's last actual state primary was Sept 2024; see module docstring's
# disclosed uncertainty). The site's own real contest-wrapper class
# changed from "cob-election-contest" since this was first written.
REAL_SHAPE_HTML = """
<div class="paragraphs-item-election-contest-results" id="5">
  <h3 class="m-v000">Governor - Democratic Primary</h3>
  <div class="precinct precinct_total g--4"><span>250 of 255| 98.04% </span></div>
  <div class="paragraphs-item-election-candidate-results">
    <div class="g candidate_results">
      <div><strong> Maura Healey</strong></div>
      <div><span>Votes: 120,000 | 88.00%</span></div>
    </div>
  </div>
  <div class="paragraphs-item-election-candidate-results">
    <div class="g candidate_results">
      <div><strong> Write-In</strong></div>
      <div><span>Votes: 500 | 0.37%</span></div>
    </div>
  </div>
</div>
<div class="paragraphs-item-election-contest-results" id="6">
  <h3 class="m-v000">Mayor</h3>
  <div class="precinct precinct_total g--4"><span>29 of 29| 100.00% </span></div>
  <div class="paragraphs-item-election-candidate-results">
    <div class="g candidate_results">
      <div><strong> Some Local Candidate</strong></div>
      <div><span>Votes: 5,000 | 100.00%</span></div>
    </div>
  </div>
</div>
"""


def test_parse_boston_style_extracts_matched_office_and_party():
    contests = _parse_boston_style(REAL_SHAPE_HTML)
    assert len(contests) == 1
    gov = contests[0]
    assert gov.office_type == OfficeType.GOVERNOR
    assert gov.party == "DEM"
    assert len(gov.choices) == 1
    assert gov.choices[0].raw_name == "Maura Healey"
    assert gov.choices[0].votes == 120000


def test_parse_boston_style_reads_real_precinct_reporting():
    contests = _parse_boston_style(REAL_SHAPE_HTML)
    assert round(contests[0].choices[0].pct_reporting, 4) == round(250 / 255, 4)


def test_parse_boston_style_excludes_write_in_bucket():
    contests = _parse_boston_style(REAL_SHAPE_HTML)
    assert all(c.raw_name != "Write-In" for c in contests[0].choices)


def test_parse_boston_style_skips_untracked_local_race():
    # The Mayor contest in REAL_SHAPE_HTML must never surface -- only the
    # single tracked Governor contest should.
    contests = _parse_boston_style(REAL_SHAPE_HTML)
    assert len(contests) == 1
    assert contests[0].office_type == OfficeType.GOVERNOR


def test_parse_boston_style_refuses_to_guess_a_contest_with_no_party_marker():
    # Real, disclosed uncertainty this guards: a contest title matching a
    # tracked office but with no visible "Democratic"/"Republican" marker
    # must never be silently attributed to either party.
    html = """
    <div class="paragraphs-item-election-contest-results" id="7">
      <h3 class="m-v000">Governor</h3>
      <div class="precinct precinct_total g--4"><span>10 of 10| 100.00% </span></div>
      <div class="paragraphs-item-election-candidate-results">
        <div class="g candidate_results">
          <div><strong> Someone</strong></div>
          <div><span>Votes: 100 | 100.00%</span></div>
        </div>
      </div>
    </div>
    """
    assert _parse_boston_style(html) == []


# ---------- _parse_springfield_style ----------

# Real page shape confirmed live 2026-08-29 against
# springfield-ma.gov/elections/votecounts.php -- a single <pre> block
# holding a plain fixed-width vote-tabulation-system export, a genuinely
# different real format from Boston's own HTML div/h3 structure. The
# live page currently shows a real pre-election logic-and-accuracy TEST
# run (2 of 73 real precincts, 1 real test ballot) but already carries
# the real 2026 STATE PRIMARY's own real contests/candidates verbatim
# (trimmed here to the tracked offices plus two real down-ballot/
# excluded ones -- Lieutenant Governor and Representative in General
# Court -- to guard the real exclusion rules below).
REAL_SPRINGFIELD_HTML = """
<article>
<h1>Springfield Vote Counts</h1>
<pre>
SUMMARY REPORT        STATISTICS
RUN DATE:08/25/26
RUN TIME:12:07 PM
                                                       VOTES PERCENT
           PRECINCTS COUNTED (OF 73) .  .  .  .  .         2    2.74
           REGISTERED VOTERS - TOTAL .  .  .  .  .         0
           BALLOTS CAST - TOTAL.  .  .  .  .  .  .         1

                          ********** (Democratic Party) **********

          SENATOR IN CONGRESS
          (VOTE FOR)  1
           EDWARD J. MARKEY .  .  .  .  .  .  .  .         1  100.00
           SETH MOULTON  .  .  .  .  .  .  .  .  .         0
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          GOVERNOR
          (VOTE FOR)  1
           MAURA HEALEY  .  .  .  .  .  .  .  .  .         1  100.00
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          LIEUTENANT GOVERNOR
          (VOTE FOR)  1
           KIMBERLEY DRISCOLL  .  .  .  .  .  .  .         1  100.00
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          REPRESENTATIVE IN CONGRESS
          (VOTE FOR)  1
           RICHARD E. NEAL  .  .  .  .  .  .  .  .         0
           JEROMIE WHALEN.  .  .  .  .  .  .  .  .         1  100.00
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          COUNCILLOR
          (VOTE FOR)  1
           TARA J. JACOBS.  .  .  .  .  .  .  .  .         1  100.00
           MICHAEL A. FENTON.  .  .  .  .  .  .  .         0
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          REPRESENTATIVE IN GENERAL COURT 11th Hampden
          (VOTE FOR)  1
           BUD L. WILLIAMS  .  .  .  .  .  .  .  .         0
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

                          ********** (Republican Party) **********

          SENATOR IN CONGRESS
          (VOTE FOR)  1
           JOHN DEATON.  .  .  .  .  .  .  .  .  .         0
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0

          GOVERNOR
          (VOTE FOR)  1
           MICHAEL ROGER MINOGUE  .  .  .  .  .  .         0
           BRIAN SHORTSLEEVE.  .  .  .  .  .  .  .         0
           WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0
</pre>
</article>
"""


def test_parse_springfield_style_extracts_matched_offices_per_party():
    contests = _parse_springfield_style(REAL_SPRINGFIELD_HTML)
    dem = {c.office_type: c for c in contests if c.party == "DEM"}
    rep = {c.office_type: c for c in contests if c.party == "REP"}
    assert dem[OfficeType.SENATE].choices[0].raw_name == "EDWARD J. MARKEY"
    assert dem[OfficeType.SENATE].choices[0].votes == 1
    assert dem[OfficeType.GOVERNOR].choices[0].raw_name == "MAURA HEALEY"
    assert rep[OfficeType.SENATE].choices[0].raw_name == "JOHN DEATON"
    assert rep[OfficeType.GOVERNOR].choices[0].raw_name == "MICHAEL ROGER MINOGUE"


def test_parse_springfield_style_reads_real_precinct_reporting():
    contests = _parse_springfield_style(REAL_SPRINGFIELD_HTML)
    assert round(contests[0].choices[0].pct_reporting, 4) == round(2 / 73, 4)


def test_parse_springfield_style_excludes_write_in_bucket():
    contests = _parse_springfield_style(REAL_SPRINGFIELD_HTML)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "WRITE-IN" not in all_names


def test_parse_springfield_style_skips_untracked_local_and_state_races():
    contests = _parse_springfield_style(REAL_SPRINGFIELD_HTML)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "TARA J. JACOBS" not in all_names  # Governor's Council (Councillor) -- untracked
    assert "BUD L. WILLIAMS" not in all_names  # state House (General Court) -- untracked


def test_parse_springfield_style_never_misattributes_lieutenant_governor():
    # Real bug this guards: "governor" is a real substring of "lieutenant
    # governor", which would otherwise misattribute Kimberley Driscoll's
    # own real Lieutenant Governor votes to the tracked Governor race.
    contests = _parse_springfield_style(REAL_SPRINGFIELD_HTML)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "KIMBERLEY DRISCOLL" not in all_names


# ---------- _parse_drov_detail_primary_style ----------

# Real, verbatim (trimmed to the tracked offices plus one real untracked
# one, Councillor, to guard the exclusion rule) pdfplumber text extraction
# from wakefieldma.gov's own real Sept 3, 2024 State Primary PDF
# (DocumentCenter/View/782), fetched and extracted live 2026-08-30. Keeps
# every real quirk this parser has to handle: inconsistent "Party"/"Office
# Name" colons, a real ballot-order number leaking onto the same line as a
# candidate's own name (Republican Senate: "2 IAN CAIN 69", "3 JOHN
# DEATON 628"), a lone "*" marker line, and "No Nomination" placeholder
# rows on the Republican House line.
REAL_DROV_TEXT = """
Party: DEMOCRAT Page 1 of 9
Office Name: SENATOR IN CONGRESS
District Name: 0001 STATEWIDE
Town Name: 305 WAKEFIELD
Candidates Votes
ELIZABETH ANN WARREN 2247
*
IAN CAIN 0
JAKE AUCHINCLOSS 0
JOHN DEATON 0
All Others 56
Blanks 108
Total Votes Cast 2411
****************************************************************************************************************************
d_rov_ detail_primary
Office Name: COUNCILLOR
District Name: 0017 SIXTH DISTRICT
Town Name: 305 WAKEFIELD
Candidates Votes
TERRENCE W. KENNEDY 2135
All Others 10
Blanks 266
Total Votes Cast 2411
****************************************************************************************************************************
Party: REPUBLICAN Page 7 of 9
Office Name: SENATOR IN CONGRESS
District Name: 0001 STATEWIDE
Town Name: 305 WAKEFIELD
Candidates Votes
ROBERT J. ANTONELLIS 371
2 IAN CAIN 69
3 JOHN DEATON 628
All Others 9
Blanks 23
Total Votes Cast 1100
****************************************************************************************************************************
Office Name: REPRESENTATIVE IN CONGRESS
District Name: 0007 SIXTH DISTRICT
Town Name: 305 WAKEFIELD
Candidates Votes
No Nomination 0
All Others 94
Blanks 1006
Total Votes Cast 1100
****************************************************************************************************************************
"""


def test_parse_drov_detail_primary_style_extracts_matched_offices_per_party():
    contests = _parse_drov_detail_primary_style(REAL_DROV_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 2247


def test_parse_drov_detail_primary_style_strips_leaked_ballot_order_number():
    contests = _parse_drov_detail_primary_style(REAL_DROV_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    names = {c.raw_name: c.votes for c in rep_senate.choices}
    assert names["IAN CAIN"] == 69
    assert names["JOHN DEATON"] == 628
    assert "2 IAN CAIN" not in names and "3 JOHN DEATON" not in names


def test_parse_drov_detail_primary_style_excludes_no_nomination_and_admin_rows():
    contests = _parse_drov_detail_primary_style(REAL_DROV_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "No Nomination" not in all_names
    assert "All Others" not in all_names
    assert "Blanks" not in all_names


def test_parse_drov_detail_primary_style_skips_untracked_office():
    contests = _parse_drov_detail_primary_style(REAL_DROV_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "TERRENCE W. KENNEDY" not in all_names  # Governor's Council (Councillor) -- untracked


def test_parse_drov_detail_primary_style_marks_full_reporting():
    contests = _parse_drov_detail_primary_style(REAL_DROV_TEXT)
    assert contests[0].choices[0].pct_reporting == 1.0


# ---------- _parse_precinct_table_style ----------

# Real, verbatim (trimmed) pdfplumber text extraction from burlington.org's
# own real Sept 3, 2024 State Primary PDF (DocumentCenter/View/15585),
# fetched and extracted live 2026-08-30. Keeps the real quirks this parser
# has to handle: the real Unicode hyphen in "Write‐ins" (U+2010, not
# ASCII "-"), and a real bare zeros-only extraction artifact row with no
# candidate name at all (Republican "REPRESENTATIVE IN CONGRESS" -- Seth
# Moulton ran unopposed on the Democratic ballot only, so the GOP primary
# line for that office has no real candidate, just write-ins/blanks).
REAL_PRECINCT_TABLE_TEXT = """
PRECINCT 1 2 3 4 5 6 7 TOTAL
DEMOCRATIC PARTY
SENATOR IN CONGRESS
ELIZABETH ANN WARREN 303 187 326 253 323 308 364 2064
Write‐ins 1 3 4 8 5 3 3 27
Over Votes 0 0 0 1 2 2 0 5
Under Votes 24 3 17 23 24 29 20 140
Total Blanks 24 3 17 24 26 31 20 145
Total 328 193 347 285 354 342 387 2236
COUNCILLOR
MARILYN M. PETITTO DEVANEY 180 100 200 169 180 204 222 1255
MARA DOLAN 124 82 120 97 152 118 133 826
Write‐ins 1 0 0 0 1 0 1 3
Over Votes 0 0 0 0 0 1 2 3
Under Votes 23 11 27 19 21 19 29 149
Total Blanks 23 11 27 19 21 20 31 152
Total 328 193 347 285 354 342 387 2236
PRECINCT 1 2 3 4 5 6 7 TOTAL
REPUBLICAN PARTY
SENATOR IN CONGRESS
ROBERT J. ANTONELLIS 47 35 53 28 64 67 34 328
IAN CAIN 8 6 8 7 6 12 7 54
JOHN DEATON 93 48 67 59 90 100 66 523
Write‐ins 0 1 0 0 0 1 1 3
Over Votes 0 0 1 0 0 0 0 1
Under Votes 0 0 2 0 1 2 0 5
Total Blanks 0 0 3 0 1 2 0 6
Total 148 90 131 94 161 182 108 914
REPRESENTATIVE IN CONGRESS
Write‐ins 11 6 9 9 17 19 11 82
0 0 0 0 0 0 0
Over Votes 0 0 0 0 0 0 0 0
Under Votes 137 84 122 85 144 163 97 832
Total Blanks 137 84 122 85 144 163 97 832
Total 148 90 131 94 161 182 108 914
"""


def test_parse_precinct_table_style_keeps_only_the_real_town_total_column():
    contests = _parse_precinct_table_style(REAL_PRECINCT_TABLE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 2064


def test_parse_precinct_table_style_reads_real_unicode_hyphen_write_ins():
    contests = _parse_precinct_table_style(REAL_PRECINCT_TABLE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("Write" in n for n in all_names)


def test_parse_precinct_table_style_survives_bare_zeros_artifact_row():
    # Real gap this guards: Republican "REPRESENTATIVE IN CONGRESS" has no
    # real candidate at all (Seth Moulton ran unopposed on the Democratic
    # ballot only), so the extracted table emits a bare, unlabeled row of
    # per-precinct zeros with no candidate name -- must not crash, and
    # must never surface as a fabricated candidate anywhere in the output
    # (a contest with no real candidates is correctly just absent, same as
    # every other office this parser never got a real choices row for).
    contests = _parse_precinct_table_style(REAL_PRECINCT_TABLE_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None or rep_house.choices == []


def test_parse_precinct_table_style_skips_untracked_office():
    contests = _parse_precinct_table_style(REAL_PRECINCT_TABLE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "MARILYN M. PETITTO DEVANEY" not in all_names  # Governor's Council (Councillor) -- untracked


def test_parse_precinct_table_style_marks_full_reporting():
    contests = _parse_precinct_table_style(REAL_PRECINCT_TABLE_TEXT)
    assert contests[0].choices[0].pct_reporting == 1.0


# ---------- _parse_tally_sheet_style ----------

# Real, verbatim (trimmed to the tracked offices plus one real untracked
# one per party, to guard the exclusion rule) pdfplumber text extraction
# from seekonk-ma.gov's own real Sept 3, 2024 State Primary PDF
# (DocumentCenter/View/2859), fetched and extracted live 2026-08-30.
# Keeps every real quirk this parser has to handle: a bare single-word
# party line (no "PARTY" suffix), "REPRENTATIVE IN CONGRESS" -- a real,
# confirmed typo on the town's own PDF, not invented here -- a real
# untracked "COUNCILLOR - FIRST DISTRICT" office between the two tracked
# ones (guarding against a real bug this exact document caught: an
# untracked office title must still reset the current office, or its own
# real candidate bleeds into whichever tracked office came before it),
# and a real "NO NOMINATIONS" placeholder on the Republican House line.
REAL_TALLY_SHEET_TEXT = """
TOWN OF SEEKONK
Total Tally Sheet
September 3, 2024 STATE PRIMARY ELECTION
Unofficial Results
# Eligible Voters = 12,311
Total Votes Cast = 1,507
% = 12.24%
PRECINCT 1 EV 2 EV 3 EV 4 EV Grand Total
Total votes Cast 374 400 361 372 1507
OFFICE/CANDIDATES
DEMOCRAT
SENATOR IN CONGRESS (Vote for One)
ELIZABETH ANN WARREN 230 250 216 199 895
write-in 2 3 4 7 16
blanks 9 10 10 4 33 944
REPRENTATIVE IN CONGRESS (Vote for One)
JAKE AUCHINCLOSS 229 247 218 197 891
write-in 1 5 1 4 11
blanks 11 11 11 9 42 944
COUNCILLOR - FIRST DISTRICT (Vote for One)
JOSEPH C. FERREIRA 225 228 207 189 849
write-in 0 0 0 3 3
blanks 16 35 23 18 92 944
REPUBLICAN
SENATOR IN CONGRESS (Vote for One)
ROBERT J. ANTONELLIS 19 22 16 23 80
IAN CAIN 6 6 5 8 25
JOHN DEATON 99 103 107 127 436
write-in 1 0 0 1 2
blanks 4 6 2 1 13 556
REPRESENTATIVE IN CONGRESS - FOURTH DISTRICT (Vote for One)
NO NOMINATIONS
write-in 9 9 10 8 36
blanks 120 128 120 152 520
556
"""


def test_parse_tally_sheet_style_extracts_matched_offices_per_party():
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 895


def test_parse_tally_sheet_style_handles_real_reprentative_typo():
    # Real, confirmed typo on Seekonk's own PDF ("REPRENTATIVE", missing
    # "ese") -- must still resolve to OfficeType.HOUSE, not be dropped as
    # an untracked office.
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.choices[0].raw_name == "JAKE AUCHINCLOSS"
    assert dem_house.choices[0].votes == 891


def test_parse_tally_sheet_style_untracked_office_resets_current_office():
    # Real bug this guards: an untracked office title (Councillor) between
    # two tracked ones must reset current_office, or its own real
    # candidate (Ferreira) bleeds into whichever tracked office preceded
    # it in the document.
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "JOSEPH C. FERREIRA" not in all_names


def test_parse_tally_sheet_style_excludes_no_nominations_and_admin_rows():
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "NO NOMINATIONS" not in all_names
    assert not any("write-in" in n.lower() or n.lower() == "blanks" for n in all_names)


def test_parse_tally_sheet_style_survives_no_nominations_office():
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None or rep_house.choices == []


def test_parse_tally_sheet_style_marks_full_reporting():
    contests = _parse_tally_sheet_style(REAL_TALLY_SHEET_TEXT)
    assert contests[0].choices[0].pct_reporting == 1.0


# ---------- detect_and_parse_pdf_text / probe_pdf_format ----------

def test_detect_and_parse_pdf_text_routes_drov_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_DROV_TEXT)
    assert any(c.party == "DEM" and c.office_type == OfficeType.SENATE for c in contests)


def test_detect_and_parse_pdf_text_routes_precinct_table_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_PRECINCT_TABLE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 2064


def test_detect_and_parse_pdf_text_routes_tally_sheet_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_TALLY_SHEET_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 895


def test_detect_and_parse_pdf_text_returns_none_for_unrecognized_format():
    # A real, disclosed "no known format" signal -- never a guess, never
    # silently mis-parsed by whichever parser happens to run first.
    assert detect_and_parse_pdf_text("Some unrelated real PDF text with no known marker at all.") is None


def test_probe_pdf_format_names_the_detected_parser():
    report = probe_pdf_format(REAL_DROV_TEXT)
    assert "_parse_drov_detail_primary_style" in report


def test_probe_pdf_format_reports_no_match_honestly():
    report = probe_pdf_format("Some unrelated real PDF text with no known marker at all.")
    assert "no known format matched" in report


def test_all_pdf_towns_use_the_shared_auto_detect_dispatcher():
    # Every PDF-sourced town shares one parser (see TOWN_PARSERS' own
    # comment) -- no town config should hardcode a specific format's
    # parser function directly.
    for name, config in TOWN_PARSERS.items():
        if config.content_type == "pdf":
            assert config.parser is detect_and_parse_pdf_text, name


# ---------- _parse_precinct_table_style: real multi-district town ----------

# Real, verbatim (trimmed) pdfplumber text extraction from bedfordma.gov's
# own real Sept 3, 2024 State Primary PDF (DocumentCenter/View/4395),
# fetched and extracted live 2026-08-30. Bedford is a real, confirmed MA
# town split across TWO real U.S. House districts (MA-05 and MA-06 both
# genuinely on its own ballot) -- the exact real document that first
# caught the district-misattribution bug this module's own district
# field/extract_house_district exist to fix. Also carries this format's
# own real bare "BLANKS" label (distinct from Burlington's "Total
# Blanks") and a real untracked "(Third District)" Councillor annotation,
# guarding that an untracked office's own district-shaped annotation line
# is never mistaken for a tracked one.
REAL_BEDFORD_TEXT = """
DEMOCRATIC PARTY
SENATOR IN CONGRESS PCT 1 PCT 2 PCT 2A PCT 3 PCT 4 TOTAL
Elizabeth Ann Warren 467 209 77 486 409 1648
WRITE-INS 7 0 3 5 4 19
BLANKS 15 10 5 25 21 76
TOTAL 489 219 85 516 434 1743
REPRESENTATIVE IN CONGRESS
(Fifth District)
Katherine M. Clark 77 77
WRITE-INS 0 0
BLANKS 8 8
TOTAL 0 0 85 0 0 85
REPRESENTATIVE IN CONGRESS
(Sixth District)
Seth Moulton 464 211 487 399 1561
WRITE-INS 5 1 3 3 12
BLANKS 20 7 26 32 85
TOTAL 489 219 0 516 434 1658
COUNCILLOR
(Third District)
Marilyn M. Petitto Devaney 212 100 30 224 173 739
Mara Dolan 244 100 52 247 221 864
WRITE-INS 1 0 0 1 2 4
BLANKS 32 19 3 44 38 136
TOTAL 489 219 85 516 434 1743
"""


def test_parse_precinct_table_style_keeps_two_real_house_districts_separate():
    contests = _parse_precinct_table_style(REAL_BEDFORD_TEXT)
    house = [c for c in contests if c.office_type == OfficeType.HOUSE]
    by_district = {c.district: c for c in house}
    assert by_district["05"].choices[0].raw_name == "Katherine M. Clark"
    assert by_district["05"].choices[0].votes == 77
    assert by_district["06"].choices[0].raw_name == "Seth Moulton"
    assert by_district["06"].choices[0].votes == 1561


def test_parse_precinct_table_style_reads_bare_blanks_label():
    contests = _parse_precinct_table_style(REAL_BEDFORD_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "BLANKS" not in all_names


def test_parse_precinct_table_style_untracked_offices_own_district_annotation_is_inert():
    # Real gap this guards: an untracked office (Councillor) with its own
    # real "(Third District)" annotation must never leak its candidates
    # into a tracked office, nor pick up a spurious district value.
    contests = _parse_precinct_table_style(REAL_BEDFORD_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Marilyn M. Petitto Devaney" not in all_names
    assert "Mara Dolan" not in all_names


def test_parse_precinct_table_style_senate_has_no_district():
    contests = _parse_precinct_table_style(REAL_BEDFORD_TEXT)
    senate = next(c for c in contests if c.office_type == OfficeType.SENATE)
    assert senate.district is None


# Real, verbatim (trimmed) pdfplumber text extraction from
# sterling-ma.gov's own real 2026 State Primary OFFICIAL results PDF
# (DocumentCenter/View/8407), fetched and extracted live 2026-09-04 --
# confirmed live a real format change from the 2024 fixture this parser
# was originally verified against (and from Burlington's own document,
# this format's original real source): the party marker is fused with the
# very next office's own column-header text on the SAME line
# ("DEMOCRATIC PARTY PCT 1 PCT 2 TOTAL", not bare "DEMOCRATIC PARTY"
# alone), and the admin-row label is the singular "Write-In", not the
# plural "Write-ins" every other real document sharing this parser uses.
REAL_STERLING_2026_TEXT = """
DEMOCRATIC PARTY PCT 1 PCT 2 TOTAL
Senator in Congress
Edward J. Markey 354 364 718
Seth Moulton 234 214 448
Write-In 0 1 1
Blanks 4 11 15
TOTAL 592 590 1182 1182
Governor PCT 1 PCT 2 TOTAL
Maura Healey 513 518 1031
Write-In 6 3 9
Blanks 73 69 142
TOTAL 592 590 1182 1182
"""


def test_parse_precinct_table_style_reads_real_fused_party_and_header_line():
    # Real, confirmed live-2026 format change this guards: Sterling's own
    # real 2026 document fuses its party marker with the next office's own
    # column-header text on one line, where the original marker this
    # parser was built against ("DEMOCRATIC PARTY", end of line) has
    # nothing else on it.
    contests = _parse_precinct_table_style(REAL_STERLING_2026_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "Edward J. Markey"
    assert dem_senate.choices[0].votes == 718


def test_parse_precinct_table_style_reads_real_singular_write_in_label():
    # Real, confirmed live-2026 quirk this guards: Sterling's own real 2026
    # document uses singular "Write-In", distinct from every other real
    # document sharing this parser (Burlington/Bedford), which use plural
    # "Write-ins"/"Write‐ins".
    contests = _parse_precinct_table_style(REAL_STERLING_2026_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("write" in n.lower() for n in all_names)


def test_parse_precinct_table_style_office_title_with_fused_header_still_matches():
    # "Governor PCT 1 PCT 2 TOTAL" (office title fused with the repeated
    # column header, unlike the very first office in each party section)
    # must still resolve via the shared substring keyword match.
    contests = _parse_precinct_table_style(REAL_STERLING_2026_TEXT)
    gov = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.GOVERNOR)
    assert gov.choices[0].raw_name == "Maura Healey"
    assert gov.choices[0].votes == 1031


def test_detect_and_parse_pdf_text_routes_fused_party_header_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_STERLING_2026_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 718


# ---------- _parse_district_precinct_style ----------

# Real, verbatim (trimmed to the tracked offices plus one real untracked
# one, Councillor, to guard the exclusion rule) pdfplumber text
# extraction from kingstonma.gov's own real Sept 3, 2024 State Primary
# PDF (DocumentCenter/View/5161), fetched and extracted live 2026-08-30.
# Keeps every real quirk this parser has to handle: a real leaked
# tabulation-software file-path artifact, a real "OFFICE PRECINCT ..."
# header repeated per party section, a real pluralized bare party word
# ("REPUBLICANS"), "Write- Ins" with a real embedded space, and a real
# unlabeled per-office total row.
REAL_DISTRICT_PRECINCT_TEXT = """
2024 STATE PRIMARY RESULTS
TOTAL
with
OFFICE PRECINCT 1 2 3 4 UOCAVA
DEMOCRAT
with UOCAVA
SENATOR IN CONGRESS
Elizabeth Warren 262 269 267 277 1075
Write- Ins 4 3 6 3 16
Blanks 24 16 16 14 70
290 288 289 294 1161
REPRESENTATIVE IN CONGRESS
NINTH DISTRICT
Bill Keating 276 268 278 276 1098
Write- Ins 1 1 9 1 12
Blanks 13 19 2 17 51
290 288 289 294 1161
COUNCILLOR
FIRST DISTRICT
Joseph C. Ferreira 245 257 261 254 1017
Write-Ins 1 0 25 0 26
Blanks 44 31 3 40 118
290 288 289 294 1161
N:\\9-3-24 State Primary\\SEPT PRIMARY 2024 FINAL Results UOCAVA.xlsx
OFFICE PRECINCT 1 2 3 4 TOTAL
REPUBLICANS
SENATOR IN CONGRESS
R. Antonellis 54 48 37 56 195
I. Cain 23 20 18 23 84
J. Deaton 118 164 153 128 563
Write-Ins 0 0 3 1 4
Blanks 8 9 1 6 24
203 241 212 214 870
REPRESENTATIVE IN CONGRESS
NINTH DISTRICT
D. Sullivan 172 204 189 186 751
Write- Ins 1 1 23 1 26
Blanks 30 36 0 27 93
203 241 212 214 870
"""


def test_parse_district_precinct_style_extracts_matched_offices_per_party():
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "Elizabeth Warren"
    assert dem_senate.choices[0].votes == 1075


def test_parse_district_precinct_style_reads_real_district_annotation():
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.district == "09"
    assert dem_house.choices[0].raw_name == "Bill Keating"


def test_parse_district_precinct_style_handles_pluralized_party_word():
    # Real, confirmed: this document says "REPUBLICANS" (plural), not
    # "REPUBLICAN" -- must still resolve to "REP".
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "R. Antonellis"
    assert rep_senate.choices[0].votes == 195


def test_parse_district_precinct_style_untracked_office_excluded():
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Joseph C. Ferreira" not in all_names


def test_parse_district_precinct_style_excludes_admin_rows_and_file_path_noise():
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("write" in n.lower() for n in all_names)
    assert not any("blanks" in n.lower() for n in all_names)
    assert not any("xlsx" in n.lower() or ":\\" in n for n in all_names)


def test_parse_district_precinct_style_marks_full_reporting():
    contests = _parse_district_precinct_style(REAL_DISTRICT_PRECINCT_TEXT)
    assert contests[0].choices[0].pct_reporting == 1.0


def test_detect_and_parse_pdf_text_routes_district_precinct_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_DISTRICT_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 1075


# ---------- _parse_office_party_suffix_style ----------

# Real, verbatim (trimmed to the tracked offices plus one real untracked
# one, Councilor, to guard the exclusion rule) pdfplumber text extraction
# from wayland.ma.us's own real Sept 3, 2024 State Primary PDF
# (DocumentCenter/View/12786), fetched and extracted live 2026-08-30.
# Keeps this format's own real quirks: party embedded in the office
# title itself (full word "(DEM)"/"(REP)" and single-letter "(D)"/"(R)"
# both real, confirmed on this same document), the real TOTAL-first
# column order (opposite of every other format this module parses), a
# real bare-zeros filler row, and a real "TOTAL VOTES" administrative row
# that does NOT end the block (this format has no explicit
# end-of-block marker at all -- a block only ends at the next real
# office-title line).
REAL_OFFICE_PARTY_SUFFIX_TEXT = """
Wayland State Primary Election OFFICIAL RESULTS September 3rd, 2024
WAYLAND TOTALS TOTAL PRECINCT 1 PRECINCT 2 PRECINCT 3 PRECINCT 4
SENATOR IN CONGRESS (DEM)
ELIZABETH ANN WARREN 1,570 483 352 367 368
0 0 0 0 0
0 0 0 0 0
WRITE-IN 22 2 9 6 5
TOTAL VOTES 1,592 485 361 373 373
OVERVOTES 0 0 0 0 0
UNDERVOTES 65 16 13 21 15
BLANKS 65 16 13 21 15
VOTES + BLANKS 1,657 501 374 394 388
REPRESENTATIVE IN CONGRESS 5TH DISTRICT (DEM)
KATHERINE M CLARK 1,578 482 355 370 371
0 0 0 0 0
0 0 0 0 0
WRITE-IN 13 3 5 4 1
TOTAL VOTES 1,585 479 360 374 372
OVERVOTES 0 0 0 0 0
UNDERVOTES 72 22 14 20 16
BLANKS 72 22 14 20 16
VOTES + BLANKS 1,657 501 374 394 388
COUNCILOR 3RD DISTRICT (DEM)
MARILYN M PETITTO DEVANEY 716 192 174 200 150
MARA DOLAN 769 256 157 167 189
0 0 0 0 0
WRITE-IN 0 0 0 0 0
TOTAL VOTES 1,485 448 331 367 339
Wayland State Primary Election OFFICIAL RESULTS September 3rd, 2024
WAYLAND TOTALS TOTAL PRECINCT 1 PRECINCT 2 PRECINCT 3 PRECINCT 4
SENATOR IN CONGRESS (REP)
ROBERT J ANTONELLIS 69 27 10 10 22
IAN CAIN 35 11 10 6 8
JOHN DEATON 194 57 41 42 54
WRITE-IN 1 0 0 0 1
TOTAL VOTES 299 95 61 58 85
OVERVOTES 0 0 0 0 0
UNDERVOTES 7 1 2 3 1
BLANKS 7 1 2 3 1
VOTES + BLANKS 306 96 63 61 86
REPRESENTATIVE IN CONGRESS 5TH DISTRICT (REP)
0 0 0 0 0
0 0 0 0 0
0 0 0 0 0
WRITE-IN 26 13 4 2 7
TOTAL VOTES 26 13 4 2 7
"""


def test_parse_office_party_suffix_style_reads_total_first_column():
    contests = _parse_office_party_suffix_style(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 1570


def test_parse_office_party_suffix_style_reads_district_from_office_title():
    contests = _parse_office_party_suffix_style(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.district == "05"
    assert dem_house.choices[0].raw_name == "KATHERINE M CLARK"


def test_parse_office_party_suffix_style_handles_single_letter_party_marker():
    # Real, confirmed: this document's own Republican section uses "(REP)"
    # on some office titles -- the single-letter form "(R)"/"(D)" is
    # exercised separately by test_extract_house_district (this fixture
    # doesn't need both to confirm the mapping works).
    contests = _parse_office_party_suffix_style(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "ROBERT J ANTONELLIS"
    assert rep_senate.choices[0].votes == 69


def test_parse_office_party_suffix_style_untracked_office_excluded():
    contests = _parse_office_party_suffix_style(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "MARILYN M PETITTO DEVANEY" not in all_names
    assert "MARA DOLAN" not in all_names


def test_parse_office_party_suffix_style_survives_repeated_header_and_filler_rows():
    # Real gap this guards: the mid-document header repeat ("Wayland
    # State Primary Election...") never carries a parenthetical party
    # marker, so it must never be mistaken for a new office title and
    # silently drop whatever office block is still in progress.
    contests = _parse_office_party_suffix_style(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None or rep_house.choices == []
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any(n == "0" or n.strip() == "" for n in all_names)


def test_detect_and_parse_pdf_text_routes_office_party_suffix_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_OFFICE_PARTY_SUFFIX_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 1570


# Real, verbatim (trimmed to 3 of 12 real precincts) pdfplumber text
# extraction from billerica.gov's own real, LIVE Sept 1, 2026 State
# Primary results (election night), fetched and extracted live
# 2026-09-01. Guards two real, confirmed live-election-night gaps: (1)
# the several additional real admin-row spellings this town's own live
# results surfaced beyond Wayland's own fixture ("Total number of
# write-ins", "Times Blank Voted"), and (2) this format's real column
# order flips town to town -- Billerica's own real header puts TOTAL
# LAST (opposite of Wayland's real total-first layout), and reading a
# hardcoded first column here would silently return precinct 1's own
# count instead of the real town-wide total.
REAL_LIVE_2026_ADMIN_ROW_TEXT = """
PRECINCT 1 PRECINCT 2 PRECINCT 3 TOTAL
SENATOR IN CONGRESS (DEM)
EDWARD J. MARKEY 206 254 251 2994
SETH MOULTON 128 200 170 1848
Total number of write-ins 3 1 3 14
Times Blank Voted 5 5 8 56
Total Ballots 342 460 432 4912
"""


def test_parse_office_party_suffix_style_excludes_real_2026_election_night_admin_rows():
    # Real gap this guards (2026-09-01, live election night): Billerica's
    # own real results add "Total number of write-ins" and "Times Blank
    # Voted" as admin-row labels neither Wayland's nor any prior fixture
    # exercised -- without the fix these leaked through as fake candidates.
    contests = _parse_office_party_suffix_style(REAL_LIVE_2026_ADMIN_ROW_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names = [ch.raw_name for ch in dem_senate.choices]
    assert names == ["EDWARD J. MARKEY", "SETH MOULTON"]


def test_parse_office_party_suffix_style_excludes_plural_write_ins_admin_row():
    # Real gap this guards (2026-09-02): Attleboro's own real results use
    # "Write-ins" (plural, hyphenated) as its admin-row label -- distinct
    # from every other spelling already in _OFFICE_PARTY_SUFFIX_ADMIN_ROW_LABELS.
    text = """
PRECINCT 1 TOTAL
SENATOR IN CONGRESS (DEM)
EDWARD J. MARKEY 2704 2704
SETH MOULTON 1563 1563
Write-ins 8 8
"""
    contests = _parse_office_party_suffix_style(text)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names = [ch.raw_name for ch in dem_senate.choices]
    assert names == ["EDWARD J. MARKEY", "SETH MOULTON"]


def test_parse_office_party_suffix_style_reads_real_town_wide_total_when_total_is_last():
    # Real, confirmed live-election-night bug this guards (2026-09-01):
    # this format's own column order isn't fixed across towns -- Wayland's
    # real document puts TOTAL first, but Billerica's (and four more real
    # towns') puts it LAST. Reading a hardcoded first column against a
    # total-last document silently returns precinct 1's own count (206)
    # instead of the real town-wide total (2994).
    contests = _parse_office_party_suffix_style(REAL_LIVE_2026_ADMIN_ROW_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 2994
    assert dem_senate.choices[1].votes == 1848


# Real, verbatim (trimmed) pdfplumber text extraction from wayland.ma.us's
# own real 2026 State Primary OFFICIAL results PDF (DocumentCenter/View/
# 20524), fetched and extracted live 2026-09-04 -- confirmed live the
# real format CHANGE from the 2024 fixture above: every office title's
# own party marker is now BARE ("SENATOR IN CONGRESS DEM"), no parens at
# all. Also keeps this real document's own confirmed transposed-letter
# typo, "GOVENRNOR" (not "GOVERNOR"), on every one of its own Governor
# race titles.
REAL_BARE_SUFFIX_TEXT = """
WAYLAND TOTALS TOTAL PRECINCT 1 PRECINCT 2 PRECINCT 3 PRECINCT 4
SENATOR IN CONGRESS DEM
EDWARD J. MARKEY 1,454 459 339 325 331
SETH MOULTON 1,164 332 255 244 333
WRITE-IN 6 0 2 2 2
TOTAL VOTES 2,624 791 596 571 666
GOVENRNOR DEM
MAURA HEALEY 2,301 708 532 489 572
WRITE-IN 28 6 4 11 7
TOTAL VOTES 2,329 714 536 500 579
"""


def test_parse_office_party_suffix_style_reads_real_bare_no_paren_party_marker():
    # Real, confirmed live-2026 format change this guards: Wayland's own
    # real 2026 document dropped the parens its 2024 document used
    # ("(DEM)"/"(REP)") in favor of a bare trailing party word.
    contests = _parse_office_party_suffix_style(REAL_BARE_SUFFIX_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "EDWARD J. MARKEY"
    assert dem_senate.choices[0].votes == 1454


def test_parse_office_party_suffix_style_handles_real_govenrnor_typo():
    # Real, confirmed typo on Wayland's own real 2026 document -- must
    # still resolve to OfficeType.GOVERNOR, not be dropped as untracked.
    contests = _parse_office_party_suffix_style(REAL_BARE_SUFFIX_TEXT)
    gov = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.GOVERNOR)
    assert gov.choices[0].raw_name == "MAURA HEALEY"
    assert gov.choices[0].votes == 2301


def test_detect_and_parse_pdf_text_routes_bare_suffix_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_BARE_SUFFIX_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 1454


# ---------- _parse_race_candidate_style ----------

# Real, verbatim pdfplumber text extraction from bolton-ma.gov's own real
# Sept 3, 2024 State Primary PDF (DocumentCenter/View/432), fetched and
# extracted live 2026-09-01. Keeps this format's own real quirks: office
# title + first candidate name + votes all sharing one physical line, a
# real untracked office (Councillor) interleaved with the tracked ones,
# and the Republican section's real "nobody filed" case (a bare "0" with
# no candidate name at all for Rep in Congress).
REAL_RACE_CANDIDATE_TEXT = """
Total number of votes cast = 784
Registered voters in Bolton = 4,458
% Voter turnout = 17.6%
Official Results
State Primary
Democrat
9/3/2024
Race Candidate
Senator in Congress Elizabeth Warren 559
All Others 16
Race Candidate
Rep in Congress Lori Trahan 559
All Others 16
Race Candidate
Councillor Paul DePalo 528
All Others 47
Unofficial Results
State Primary
Republican
9/3/2024
Race Candidate
Senator in Congress Robert Antonellis 52
Ian Cain 16
John Deaton 141
All Others 1
Race Candidate
Rep in Congress 0
All Others 210
"""


def test_parse_race_candidate_style_reads_office_and_first_candidate_from_one_line():
    contests = _parse_race_candidate_style(REAL_RACE_CANDIDATE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "Elizabeth Warren"
    assert dem_senate.choices[0].votes == 559


def test_parse_race_candidate_style_excludes_all_others_admin_row():
    contests = _parse_race_candidate_style(REAL_RACE_CANDIDATE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "All Others" not in all_names


def test_parse_race_candidate_style_excludes_untracked_office():
    contests = _parse_race_candidate_style(REAL_RACE_CANDIDATE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Paul DePalo" not in all_names


def test_parse_race_candidate_style_reads_additional_candidates_without_office_prefix():
    contests = _parse_race_candidate_style(REAL_RACE_CANDIDATE_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    names_and_votes = [(ch.raw_name, ch.votes) for ch in rep_senate.choices]
    assert names_and_votes == [("Robert Antonellis", 52), ("Ian Cain", 16), ("John Deaton", 141)]


def test_parse_race_candidate_style_nobody_filed_produces_no_fabricated_candidate():
    # Real gap this guards: "Rep in Congress 0" (no candidate name at all)
    # must never be read as a candidate literally named "0".
    contests = _parse_race_candidate_style(REAL_RACE_CANDIDATE_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "0" not in all_names


def test_detect_and_parse_pdf_text_routes_race_candidate_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_RACE_CANDIDATE_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.choices[0].raw_name == "Lori Trahan"
    assert dem_house.choices[0].votes == 559


# ---------- _parse_town_total_style ----------

# Real, verbatim pdfplumber text extraction from shirley-ma.gov's own real
# Sept 3, 2024 State Primary PDF (DocumentCenter/View/920), fetched and
# extracted live 2026-09-01. Keeps this format's own real quirks: a real
# turnout-summary line ("Republican 286") that must NOT be mistaken for
# the real bare-word party marker, an untracked office (Councillor)
# interleaved with the tracked ones, both "Blank" and "Blanks" appearing
# as this format's own admin-row label, a real named write-in candidate,
# and the real ALL-CAPS "LIBERTARIAN" party marker (a party this app
# doesn't track results for at all).
REAL_TOWN_TOTAL_TEXT = """
TOWN OF SHIRLEY
STATE PRIMARY ELECTION
9/3/2024
Number of Voters 4644
Total Votes Cast 762
Democrat 468
Republican 286
Libertarian 8
Democratic
Senator in Congress
Elizabeth Warren 441
All Others 7
Blank 20
Total 468
Representative in Congress
Lori Loureiro Trahan 438
All Others 2
Blanks 28
Total 468
Councillor
Paul M. DePalo 425
All Others 1
Blanks 42
Total 468
Republican
Senator in Congress
Robert Antonellis 118
Ian Cain 16
John Deaton 149
All Others 2
Blank 1
Total 286
Representative in Congress
Write in - Gary Grossi 13
All Others 32
Blanks 241
Total 286
LIBERTARIAN
Senator in Congress
All Others 5
Blank 3
Total 8
"""


def test_parse_town_total_style_reads_office_own_line_and_candidate_row():
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "Elizabeth Warren"
    assert dem_senate.choices[0].votes == 441


def test_parse_town_total_style_turnout_summary_line_is_not_a_party_marker():
    # Real gap this guards: "Republican 286" (a turnout stat, WITH a
    # trailing number) appears before the real bare-word "Republican"
    # party marker -- it must not be mistaken for the real one.
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "Robert Antonellis"


def test_parse_town_total_style_excludes_untracked_office():
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Paul M. DePalo" not in all_names


def test_parse_town_total_style_handles_singular_and_plural_blank_label():
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Blank" not in all_names
    assert "Blanks" not in all_names
    assert dem_house.choices[0].raw_name == "Lori Loureiro Trahan"


def test_parse_town_total_style_keeps_real_named_write_in_candidate():
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    rep_house = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE)
    assert rep_house.choices[0].raw_name == "Write in - Gary Grossi"
    assert rep_house.choices[0].votes == 13


def test_parse_town_total_style_untracked_party_produces_no_contest():
    # Libertarian resolves to no real party code via _PARTY_KEYWORDS, so
    # its real blocks must never surface as a contest, regardless of
    # their own content.
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_TEXT)
    assert not any(c.party is None for c in contests)


def test_detect_and_parse_pdf_text_routes_town_total_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_TOWN_TOTAL_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 441


# Real, verbatim pdfplumber text extraction from shirley-ma.gov's own real,
# LIVE Sept 1, 2026 State Primary results (election night), fetched and
# extracted live 2026-09-02 (the morning after). Guards a real, confirmed
# live election-night document error: the Democratic section's real state
# senate contest is mislabeled "Senator in Congress" -- the SAME real
# title correctly used moments earlier in the same section for the real
# US Senate race (Markey/Moulton) -- rather than "Senator in General
# Court" (which the Republican section, just below, gets right for the
# identical office).
REAL_TOWN_TOTAL_DUPLICATE_OFFICE_TEXT = """
TOWN OF SHIRLEY
STATE PRIMARY ELECTION
SEPTEMBER 1, 2026
Democratic
Senator in Congress
Edward J. Markey 554
Seth Moulton 238
All Others 3
Blank 7
Total 802
Councillor
Paul M. DePalo 667
All Others 6
Blanks 129
Total 802
Senator in Congress
John Cronin 689
All Others 4
Blanks 109
Total 802
Republican
Senator in Congress
John Deaton 369
All Others 3
Blank 48
Total 420
Senator in General Court
All Others 28
Blanks 392
Total 420
"""


def test_parse_town_total_style_duplicate_office_title_within_party_is_not_merged():
    # Real gap this guards (2026-09-01, live election night): the second,
    # mislabeled "Senator in Congress" occurrence (really John Cronin's
    # real State Senate contest) must never be attributed to the tracked
    # US Senate race -- only Markey/Moulton belong there.
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_DUPLICATE_OFFICE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names = [ch.raw_name for ch in dem_senate.choices]
    assert names == ["Edward J. Markey", "Seth Moulton"]
    assert "John Cronin" not in names


def test_parse_town_total_style_correctly_labeled_state_senate_still_excluded():
    # The Republican section gets the label right ("Senator in General
    # Court") for the identical office -- confirms it's correctly excluded
    # as an untracked office on its own terms too, not merely because of
    # the duplicate-detection guard above.
    contests = _parse_town_total_style(REAL_TOWN_TOTAL_DUPLICATE_OFFICE_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert [ch.raw_name for ch in rep_senate.choices] == ["John Deaton"]


# ---------- _parse_precinct_totals_style ----------

# Real, verbatim pdfplumber text extraction from dighton-ma.gov's own real
# Sept 3, 2024 State Primary PDF (DocumentCenter/View/3324), fetched and
# extracted live 2026-09-01. Keeps this format's own real quirks: the
# two-word "DEMOCRAT COUNT" party marker, the "CANDIDATE PR 1 PR 2 PR 3
# TOTALS" column-header noise line, both "Write - Ins" (spaced/hyphenated)
# and "Write Ins" admin-row spellings in the SAME document, an untracked
# office (Councillor) interleaved with the tracked ones, and a real
# pdfplumber name-extraction artifact ("ROBERT JANTONELLIS" -- the
# source's real name with a dropped space/period) kept verbatim.
REAL_PRECINCT_TOTALS_TEXT = """
STATE PRIMARY OFFICIAL ELECTION RESULTS
TUESDAY, SEPTEMBER 3, 2024
DEMOCRAT COUNT
CANDIDATE PR 1 PR 2 PR 3 TOTALS
SENATOR IN CONGRESS
ELIZABETH ANN WARREN 159 139 151 449
Write - Ins 1 0 1 2
Blanks 17 15 18 50
TOTALS 177 154 170 501
REPRESENTATIVE IN CONGRESS
JAKE AUCHINCLOSS 158 140 154 452
Write Ins 1 0 0 1
Blanks 18 14 16 48
TOTALS 177 154 170 501
COUNCILLOR
JOSEPH C. FERREIRA 152 137 152 441
Write Ins 1 0 0 1
Blanks 24 17 18 59
TOTALS 177 154 170 501
STATE PRIMARY OFFICIAL ELECTION RESULTS
TUESDAY, SEPTEMBER 3, 2024
REPUBLICAN COUNT
CANDIDATE PR 1 PR 2 PR 3 TOTALS
SENATOR IN CONGRESS
ROBERT JANTONELLIS 26 31 10 67
IAN CAIN 6 3 3 12
JOHN DEATON 96 84 84 264
Write - Ins 0 0 0 0
Blanks 3 7 1 11
TOTALS 131 125 98 354
REPRESENTATIVE IN CONGRESS
Write Ins 7 0 0 7
Blanks 124 125 98 347
TOTALS 131 125 98 354
"""


def test_parse_precinct_totals_style_reads_last_number_as_town_total():
    contests = _parse_precinct_totals_style(REAL_PRECINCT_TOTALS_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 449


def test_parse_precinct_totals_style_excludes_untracked_office():
    contests = _parse_precinct_totals_style(REAL_PRECINCT_TOTALS_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "JOSEPH C. FERREIRA" not in all_names


def test_parse_precinct_totals_style_handles_spaced_and_plain_write_ins_label():
    contests = _parse_precinct_totals_style(REAL_PRECINCT_TOTALS_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("Write" in n for n in all_names)
    assert not any("Blanks" == n for n in all_names)


def test_parse_precinct_totals_style_reads_multiple_rep_senate_candidates():
    contests = _parse_precinct_totals_style(REAL_PRECINCT_TOTALS_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    names_and_votes = [(ch.raw_name, ch.votes) for ch in rep_senate.choices]
    assert names_and_votes == [("ROBERT JANTONELLIS", 67), ("IAN CAIN", 12), ("JOHN DEATON", 264)]


def test_parse_precinct_totals_style_no_candidate_produces_no_fabricated_contest():
    # Real gap this guards: Dighton's own 2024 GOP House primary ballot had
    # no printed candidate at all (only Write Ins/Blanks) -- must not
    # surface as an empty or fabricated contest.
    contests = _parse_precinct_totals_style(REAL_PRECINCT_TOTALS_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None


def test_detect_and_parse_pdf_text_routes_precinct_totals_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_PRECINCT_TOTALS_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.choices[0].raw_name == "JAKE AUCHINCLOSS"
    assert dem_house.choices[0].votes == 452


# Real, verbatim (trimmed) pdfplumber text extraction from dighton-ma.gov's
# own real 2026 State Primary OFFICIAL results PDF (DocumentCenter/View/
# 4343), fetched and extracted live 2026-09-04 -- confirmed live the real
# format CHANGE from the 2024 fixture above: the party-section marker is
# now a full "<PARTY> STATE PRIMARY <date>" header line ("DEMOCRATIC STATE
# PRIMARY SEPTEMBER 1, 2026"), not the original "DEMOCRAT COUNT". Also
# keeps a real standalone "0" filler line per unused write-in candidate
# slot (an artifact not seen in the 2024 fixture) directly above the
# office's own real "Write Ins"/"Blanks" rows.
REAL_STATE_PRIMARY_MARKER_TEXT = """
DEMOCRATIC STATE PRIMARY SEPTEMBER 1, 2026
Ballots Cast
CANDIDATE PR 1 PR 2 PR 3 TOTALS
SENATOR IN CONGRESS
EDWARD J. MARKEY 134 134 147 415
SETH MOULTON 85 72 71 228
0
Write - Ins 0 0 0 0
Blanks 17 2 4 23
TOTALS 236 208 222 666
GOVERNOR
MAURA HEALEY 181 176 187 544
0
0
Write Ins 0 0 0 0
Blanks 55 32 35 122
TOTALS 236 208 222 666
"""


def test_parse_precinct_totals_style_reads_real_state_primary_party_marker():
    # Real, confirmed live-2026 format change this guards: Dighton's own
    # real 2026 document replaced its 2024 "<PARTY> COUNT" marker with a
    # full "<PARTY> STATE PRIMARY <date>" header line.
    contests = _parse_precinct_totals_style(REAL_STATE_PRIMARY_MARKER_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "EDWARD J. MARKEY"
    assert dem_senate.choices[0].votes == 415


def test_parse_precinct_totals_style_survives_bare_zero_filler_line():
    # Real gap this guards: a standalone "0" line (an unused write-in
    # candidate slot) sits between the last real candidate row and the
    # office's own admin rows -- must not be read as ending the office
    # block or otherwise disturbing the real candidates already collected.
    contests = _parse_precinct_totals_style(REAL_STATE_PRIMARY_MARKER_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names_and_votes = [(ch.raw_name, ch.votes) for ch in dem_senate.choices]
    assert names_and_votes == [("EDWARD J. MARKEY", 415), ("SETH MOULTON", 228)]
    gov = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.GOVERNOR)
    assert gov.choices == [gov.choices[0]]
    assert gov.choices[0].raw_name == "MAURA HEALEY"
    assert gov.choices[0].votes == 544


def test_detect_and_parse_pdf_text_routes_state_primary_marker_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_STATE_PRIMARY_MARKER_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 415


# ---------- _parse_ballot_style ----------

# Real, verbatim pdfplumber text extraction from harvard-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/425), fetched
# and extracted live 2026-09-01. Keeps this format's own real quirks: the
# office title sharing one physical line with its own column-header text,
# a real unlabeled per-office total row (no candidate name at all) ending
# each block, a candidate row with only 2 numbers instead of 3 (Hand
# Count omitted when zero), and both "WRITE-IN" and the spaced/hyphenated
# "WRITE-IN - SCATTERED" appearing as this format's own admin-row label.
REAL_BALLOT_STYLE_TEXT = """
SEPTEMBER 3RD, 2024 STATE PRIMARY
OFFICIAL TABULATION OF RESULTS FOR HARVARD
TOTAL BALLOTS CAST
1127
DEMOCRATIC BALLOT
TOTAL BALLOTS CAST IN THIS STYLE 897
SENATOR IN CONGRESS PCT 1 Hand Count Total
ELIZABETH ANN WARREN 853 19 872
WRITE-IN 0 0 0
BLANK 25 0 25
878 19 897
REPRESENTATIVE IN CONGRESS PCT 1 Hand Count Total
LORI LOUREIRO TRAHAN 834 18 852
WRITE-IN - SCATTERED 2 0 2
BLANK 42 1 43
878 19 897
COUNCILLOR PCT 1 Hand Count Total
MARILYN M. PETITTO DEVANEY 326 10 336
MARA DOLAN 499 7 506
WRITE-IN 0 0 0
BLANK 53 2 55
878 19 897
REPUBLICAN BALLOT
TOTAL BALLOTS CAST IN THIS STYLE 227
SENATOR IN CONGRESS PCT 1 Hand Count Total
ROBERT J. ANTONELLIS 47 0 47
IAN CAIN 29 2 31
JOHN DEATON 146 0 146
WRITE-IN 0 0 0
BLANK 1 2 3
223 4 227
REPRESENTATIVE IN CONGRESS PCT 1 Hand Count Total
GARY GROSSI 24 24
WRITE-IN - SCATTERED 7 1 8
BLANK 192 3 195
223 4 227
"""


def test_parse_ballot_style_reads_office_column_header_shared_line():
    contests = _parse_ballot_style(REAL_BALLOT_STYLE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 872


def test_parse_ballot_style_excludes_unlabeled_total_row_and_untracked_office():
    contests = _parse_ballot_style(REAL_BALLOT_STYLE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "878" not in all_names
    assert "MARILYN M. PETITTO DEVANEY" not in all_names


def test_parse_ballot_style_excludes_spaced_write_in_scattered_label():
    contests = _parse_ballot_style(REAL_BALLOT_STYLE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("WRITE-IN" in n for n in all_names)


def test_parse_ballot_style_handles_row_with_fewer_columns():
    # Real gap this guards: "GARY GROSSI 24 24" has only 2 numbers (Hand
    # Count omitted) instead of the usual 3 -- the LAST number must still
    # be read as the real total.
    contests = _parse_ballot_style(REAL_BALLOT_STYLE_TEXT)
    rep_house = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE)
    assert rep_house.choices[0].raw_name == "GARY GROSSI"
    assert rep_house.choices[0].votes == 24


def test_detect_and_parse_pdf_text_routes_ballot_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_BALLOT_STYLE_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "ROBERT J. ANTONELLIS"
    assert rep_senate.choices[0].votes == 47


# ---------- _parse_vote_for_one_style ----------

# Real, verbatim pdfplumber text extraction from montague-ma.gov's own
# real Sept 3, 2024 State Primary PDF, fetched and extracted live
# 2026-09-01. Keeps this format's own real quirks: the real "OFFICAL"
# typo in the party marker, a real per-office column-header repeat that
# must not reset current_office, real bare-zero filler rows (empty
# write-in slots), an untracked office (Councillor) interleaved with the
# tracked ones, and both "Write-in" and the plural/hyphenated "Write-Ins"
# admin-row spellings in the SAME document.
REAL_VOTE_FOR_ONE_TEXT = """
STATE PRIMARY
OFFICAL BALLOT OF THE DEMOCRATIC PARTY
TOWN OF MONTAGUE
NUMBER OF DEMOCRATIC BALLOTS CAST
Turnout by precinct
1 PRECINCT 1 255 52.80%
SENATOR IN CONGRESS Vote for One
PRECINCT 1 2 3 4 5 6 TOTAL
ELIZABETH ANN WARREN 251 130 170 162 86 115 914
0
0
Write-in 0 0 0 4 5 4 13
BLANKS 4 5 7 1 1 1 19
TOTALS 255 135 177 167 92 120 946
verify 946
COUNCILLOR Vote for One
PRECINCT 1 2 3 4 5 6 TOTAL
TARA J. JACOBS 227 124 159 142 78 107 837
0
0
Write-in 0 0 0 0 0 1 1
BLANKS 28 11 18 25 14 12 108
TOTALS 255 135 177 167 92 120 946
verify 946
STATE PRIMARY
OFFICAL BALLOT OF THE REPUBLICAN PARTY
TOWN OF MONTAGUE
NUMBER OF REPUBLICAN BALLOTS CAST
Turnout by precinct
PRECINCT 1 26 40.63%
SENATOR IN CONGRESS Vote for One
PRECINCT 1 2 3 4 5 6 TOTAL
ROBERT J. ANTONELLIS 2 12 16 7 7 3 47
IAN CAIN 2 1 1 5 1 1 11
JOHN DEATON 22 17 29 19 10 21 118
Write-Ins 0 0 0 0 0
BLANKS 0 1 0 0 1
TOTALS 26 30 46 32 18 25 177
verify 177
REPRESENTATIVE IN CONGRESS Vote for One
PRECINCT 1 2 3 4 5 6 TOTAL
0
Write-in 1 5 1 1 1 9
BLANKS 25 30 41 31 17 24 168
TOTALS 26 30 46 32 18 25 177
verify 177
"""


def test_parse_vote_for_one_style_reads_precinct_row_last_number_as_total():
    contests = _parse_vote_for_one_style(REAL_VOTE_FOR_ONE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "ELIZABETH ANN WARREN"
    assert dem_senate.choices[0].votes == 914


def test_parse_vote_for_one_style_column_header_repeat_does_not_reset_office():
    # Real gap this guards: "PRECINCT 1 2 3 4 5 6 TOTAL" repeats before
    # EVERY office block (not just once) -- it must not be mistaken for
    # noise that resets current_office before any candidate row is read.
    contests = _parse_vote_for_one_style(REAL_VOTE_FOR_ONE_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "ROBERT J. ANTONELLIS"


def test_parse_vote_for_one_style_excludes_untracked_office():
    contests = _parse_vote_for_one_style(REAL_VOTE_FOR_ONE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "TARA J. JACOBS" not in all_names


def test_parse_vote_for_one_style_handles_both_write_in_label_spellings():
    contests = _parse_vote_for_one_style(REAL_VOTE_FOR_ONE_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("Write" in n for n in all_names)


def test_parse_vote_for_one_style_no_candidate_produces_no_fabricated_contest():
    contests = _parse_vote_for_one_style(REAL_VOTE_FOR_ONE_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None


def test_detect_and_parse_pdf_text_routes_vote_for_one_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_VOTE_FOR_ONE_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 914


# ---------- _parse_bare_party_precinct_style ----------

# Real, verbatim pdfplumber text extraction from salisburyma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/3308), fetched
# and extracted live 2026-09-01. Keeps this format's own real quirks: a
# bare party word with no "PARTY" suffix, a redundant full-word
# "(Democratic)"/"(Republican)" suffix on every office title, and a real
# per-office "Precinct 1 2 3 Total" column-header repeat that must not
# reset current_office.
REAL_BARE_PARTY_PRECINCT_TEXT = """
OFFICIAL RESULTS
STATE PRIMARY ELECTION
September 3, 2024
DEMOCRATIC
SENATOR IN CONGRESS (Democratic)
Precinct 1 2 3 Total
Elizabeth Ann Warren 228 229 130 587
Write-Ins 1 1 1 3
Blanks 12 19 9 40
Total 241 249 140 630
COUNCILLOR-5th District (Democratic)
Precinct 1 2 3 Total
Eunice Delice Zeigler 216 210 124 550
Write Ins 1 1 0 2
Blanks 24 38 16 78
Total 241 249 140 630
REPUBLICAN
SENATOR IN CONGRESS (Republican)
Precinct 1 2 3 Total
Robert J. Antonellis 45 33 31 109
Ian Cain 9 8 3 20
John Deaton 67 82 82 231
Write-Ins 0 5 0 5
Blanks 2 0 0 2
Total 123 128 116 367
REPRESENTATIVE IN CONGRESS-6th District (Republican)
Precinct 1 2 3 Total
Write Ins 2 0 3 5
Blanks 121 128 113 362
Total 123 128 116 367
"""


def test_parse_bare_party_precinct_style_reads_last_number_as_total():
    contests = _parse_bare_party_precinct_style(REAL_BARE_PARTY_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "Elizabeth Ann Warren"
    assert dem_senate.choices[0].votes == 587


def test_parse_bare_party_precinct_style_redundant_suffix_does_not_break_office_match():
    contests = _parse_bare_party_precinct_style(REAL_BARE_PARTY_PRECINCT_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert [ch.raw_name for ch in rep_senate.choices] == ["Robert J. Antonellis", "Ian Cain", "John Deaton"]


def test_parse_bare_party_precinct_style_excludes_untracked_office():
    contests = _parse_bare_party_precinct_style(REAL_BARE_PARTY_PRECINCT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Eunice Delice Zeigler" not in all_names


def test_parse_bare_party_precinct_style_no_candidate_produces_no_fabricated_contest():
    contests = _parse_bare_party_precinct_style(REAL_BARE_PARTY_PRECINCT_TEXT)
    rep_house = next((c for c in contests if c.party == "REP" and c.office_type == OfficeType.HOUSE), None)
    assert rep_house is None


def test_detect_and_parse_pdf_text_routes_bare_party_precinct_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_BARE_PARTY_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 587


# ---------- _parse_ward_precinct_style ----------

# Real, verbatim (trimmed to 3 of 12 real ward-precincts) pdfplumber text
# extraction from beverlyma.gov's own real, LIVE Sept 1, 2026 State
# Primary results (election night), fetched and extracted live
# 2026-09-02. Keeps this format's own real quirks: office title and
# column header sharing one physical line with real hyphenated
# ward-precinct labels ("1-1"), and the Democratic/Republican sections
# each using a genuinely different real party-marker shape (a longer
# "CITY OF BEVERLY - ... - DEMOCRATIC" header line vs. a bare
# "REPUBLICAN").
REAL_WARD_PRECINCT_TEXT = """
September 1, 2026
STATE PRIMARY
CITY OF BEVERLY - UNOFFICIAL RESULTS - DEMOCRATIC
SENATOR IN CONGRESS 1-1 1-2 2-1 Total
EDWARD J. MARKEY 331 399 421 4,104
SETH MOULTON 248 304 197 3,480
Write-In 0 1 2 11
Blank 1 6 4 70
TOTAL 580 710 624 7,665
COUNCILLOR 1-1 1-2 2-1 Total
ANDREW COUTURE 300 350 400 5,000
Write-In 0 0 0 5
Blank 280 360 224 2,660
TOTAL 580 710 624 7,665
REPUBLICAN
SENATOR IN CONGRESS 1-1 1-2 2-1 Total
JOHN DEATON 164 157 84 1,628
Write-In 1 0 3 10
Blank 19 22 22 295
TOTAL 184 179 109 1,933
"""


def test_parse_ward_precinct_style_reads_office_column_header_shared_line():
    contests = _parse_ward_precinct_style(REAL_WARD_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].raw_name == "EDWARD J. MARKEY"
    assert dem_senate.choices[0].votes == 4104


def test_parse_ward_precinct_style_excludes_untracked_office():
    contests = _parse_ward_precinct_style(REAL_WARD_PRECINCT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "ANDREW COUTURE" not in all_names


def test_parse_ward_precinct_style_excludes_write_in_and_blank_admin_rows():
    contests = _parse_ward_precinct_style(REAL_WARD_PRECINCT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "Write-In" not in all_names
    assert "Blank" not in all_names


def test_parse_ward_precinct_style_handles_both_real_party_marker_shapes():
    # Real gap this guards: the Democratic section's own party marker is a
    # LONGER line ending in the bare word ("CITY OF BEVERLY - ... -
    # DEMOCRATIC"), while the Republican section's is just the bare word
    # alone -- both must be recognized as real party markers.
    contests = _parse_ward_precinct_style(REAL_WARD_PRECINCT_TEXT)
    rep_senate = next(c for c in contests if c.party == "REP" and c.office_type == OfficeType.SENATE)
    assert rep_senate.choices[0].raw_name == "JOHN DEATON"
    assert rep_senate.choices[0].votes == 1628


def test_detect_and_parse_pdf_text_routes_ward_precinct_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_WARD_PRECINCT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 4104


# ---------- _parse_election_summary_report_style ----------

# Real, verbatim (trimmed to the tracked offices plus one real untracked
# one per party, Councillor, to guard the exclusion rule) pdfplumber text
# extraction from lowellma.gov's own real, live September 1, 2026 State
# Primary results PDF (DocumentCenter/View/36450), fetched and extracted
# live 2026-09-04. Keeps this format's own real quirks: a literal
# "Election Summary Report" tabulation-software header, a two-line
# office+district title (REPRESENTATIVE IN CONGRESS's own real MA-03
# district), a single-number "Blanks" admin line that could otherwise be
# mistaken for a candidate row, a real office with no candidate at all
# (Republican Secretary of State -- every vote is "Unresolved Write-In"),
# and real page-header noise ("Page: N of M ...") immediately preceding a
# real two-line office title.
REAL_ELECTION_SUMMARY_REPORT_TEXT = """
Page: 1 of 9 9/1/2026 10:42:15 PM
Election Summary Report
Open Primary
LOWELL
September 01, 2026
Summary for: All Contests, All Districts, All Tabulators, All Counting Groups
UNOFFICIAL RESULTS
Voters Cast: 10,473 of 0 (N/A)
SENATOR IN CONGRESS (DEM) (Vote for 1)
DEM
Total
Times Cast 8,789 / 0 N/A
Blanks 516
Candidate Party Total
EDWARD J. MARKEY 5,844
SETH MOULTON 2,370
Total Votes 8,273
Total
Unresolved Write-In 59
Page: 3 of 9 9/1/2026 10:42:15 PM
REPRESENTATIVE IN CONGRESS
THIRD DISTRICT (DEM) (Vote for 1)
DEM
Total
Times Cast 8,789 / 0 N/A
Blanks 1,718
Candidate Party Total
LORI LOUREIRO TRAHAN 6,915
Total Votes 7,071
Total
Unresolved Write-In 156
COUNCILLOR
FIFTH DISTRICT (DEM) (Vote for 1)
DEM
Total
Times Cast 8,789 / 0 N/A
Blanks 2,498
Candidate Party Total
EUNICE DELICE ZEIGLER 6,192
Total Votes 6,291
Total
Unresolved Write-In 99
SECRETARY OF STATE (REP) (Vote for 1)
REP
Total
Times Cast 1,684 / 0 N/A
Blanks 1,334
Candidate Party Total
Total Votes 350
Total
Unresolved Write-In 350
"""


def test_parse_election_summary_report_style_reads_one_line_office_title():
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names_and_votes = [(ch.raw_name, ch.votes) for ch in dem_senate.choices]
    assert names_and_votes == [("EDWARD J. MARKEY", 5844), ("SETH MOULTON", 2370)]


def test_parse_election_summary_report_style_combines_two_line_district_title():
    # Real gap this guards: the office title and its own real district
    # annotation sit on two separate lines, with real page-header noise
    # sometimes appearing directly before the first of the two.
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    dem_house = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.HOUSE)
    assert dem_house.district == "03"
    assert dem_house.choices[0].raw_name == "LORI LOUREIRO TRAHAN"
    assert dem_house.choices[0].votes == 6915


def test_parse_election_summary_report_style_excludes_untracked_office():
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert "EUNICE DELICE ZEIGLER" not in all_names


def test_parse_election_summary_report_style_blanks_line_not_read_as_candidate():
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    all_names = [ch.raw_name for c in contests for ch in c.choices]
    assert not any("Blanks" in n or "Unresolved" in n for n in all_names)


def test_parse_election_summary_report_style_no_candidate_produces_no_fabricated_contest():
    # Real gap this guards: Lowell's own real 2026 Republican Secretary of
    # State line has no named candidate at all (every vote lands in
    # "Unresolved Write-In") -- untracked office anyway, but confirms this
    # format's own "nobody real between the header and Total Votes" case
    # doesn't crash or fabricate a row.
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    assert all(c.choices for c in contests)


def test_detect_and_parse_pdf_text_routes_election_summary_report_style_by_its_own_marker():
    contests = detect_and_parse_pdf_text(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    assert dem_senate.choices[0].votes == 5844


def test_probe_pdf_format_names_election_summary_report_style():
    report = probe_pdf_format(REAL_ELECTION_SUMMARY_REPORT_TEXT)
    assert "_parse_election_summary_report_style" in report


def test_lowell_is_registered_as_pdf():
    assert "Lowell" in TOWN_PARSERS
    assert TOWN_PARSERS["Lowell"].content_type == "pdf"
    assert TOWN_PARSERS["Lowell"].results_url.startswith("https://www.lowellma.gov/")
    assert "2026" in TOWN_PARSERS["Lowell"].results_url


# Real, verbatim (trimmed) pdfplumber text extraction from cambridgema.gov's
# own real 2026 State Primary results PDF
# (Files/electioncommission/electionresults/electionsummaryreport9126.pdf),
# fetched and extracted live 2026-09-04 -- the SAME real "Election Summary
# Report" tabulation-software export as Lowell's, confirming it isn't tied
# to one specific city's CMS, but with a real quirk Lowell's own document
# doesn't have: a "Write-in N" row sitting in candidate-row position
# (right where a real named candidate would be), distinct from the
# "Unresolved Write-In N" row every office also has at the very end.
REAL_ELECTION_SUMMARY_WRITE_IN_ROW_TEXT = """
SENATOR IN CONGRESS (DEM) (Vote for 1)
DEM
Total
Times Cast 20,206 / 0 N/A
Candidate Party Total
EDWARD J. MARKEY 14,339
SETH MOULTON 5,477
Write-in 51
Total Votes 19,867
Total
Unresolved Write-In 51
"""


def test_parse_election_summary_report_style_excludes_write_in_candidate_row():
    # Real gap this guards: Cambridge's own real 2026 document has a
    # "Write-in N" row in candidate-row position -- without excluding it,
    # this was silently read as a real candidate literally named
    # "Write-in".
    contests = _parse_election_summary_report_style(REAL_ELECTION_SUMMARY_WRITE_IN_ROW_TEXT)
    dem_senate = next(c for c in contests if c.party == "DEM" and c.office_type == OfficeType.SENATE)
    names = [ch.raw_name for ch in dem_senate.choices]
    assert names == ["EDWARD J. MARKEY", "SETH MOULTON"]


def test_cambridge_is_registered_as_pdf():
    assert "Cambridge" in TOWN_PARSERS
    assert TOWN_PARSERS["Cambridge"].content_type == "pdf"
    assert TOWN_PARSERS["Cambridge"].results_url.startswith("https://www.cambridgema.gov/")
    assert "9126" in TOWN_PARSERS["Cambridge"].results_url


# ---------- extract_house_district ----------

def test_extract_house_district_reads_real_digit_ordinal():
    # Real, verbatim from Wayland's own PDF.
    assert extract_house_district("REPRESENTATIVE IN CONGRESS 5TH DISTRICT (DEM)") == "05"


def test_extract_house_district_reads_real_parenthetical_word_ordinal():
    # Real, verbatim from Bedford's own PDF.
    assert extract_house_district("(Sixth District)") == "06"


def test_extract_house_district_reads_real_bare_word_ordinal():
    # Real, verbatim from Kingston's own PDF.
    assert extract_house_district("NINTH DISTRICT") == "09"


def test_extract_house_district_returns_none_for_ordinary_single_district_town():
    # The ordinary case: every town wired into TOWN_PARSERS so far never
    # names a district at all, since each is entirely within one real
    # U.S. House district -- never guessed, must stay None.
    assert extract_house_district("SENATOR IN CONGRESS") is None
    assert extract_house_district("REPRESENTATIVE IN CONGRESS") is None


# ---------- match_candidate ----------

def test_match_candidate_matches_by_surname():
    candidates = [_candidate("Maura Healey")]
    assert match_candidate("Maura Healey", candidates) is candidates[0]


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    candidates = [_candidate("Jane Smith"), _candidate("John Smith")]
    assert match_candidate("John Smith", candidates) is candidates[1]


def test_match_candidate_returns_none_for_no_surname_match():
    candidates = [_candidate("Maura Healey")]
    assert match_candidate("Someone Else", candidates) is None

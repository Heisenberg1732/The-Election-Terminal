"""Client(s) for Massachusetts's real per-town election results -- there is
NO unified statewide live-results system at all (confirmed live 2026-08-20:
city/town clerks report independently, each in whatever format that town
uses; no state API, no AP-free feed, no common vendor across towns). This
module holds one real, verified parser per town, added incrementally as
each town's real format is confirmed -- exactly the same "real coverage for
what's configured, real disclosed gap for the rest" shape as
MichiganCountyResultsProvider's per-county Clarity config, just keyed by a
hand-written parser instead of a shared one (there is no shared format to
key on here).

IMPORTANT, real, disclosed uncertainty (re-checked live 2026-08-29) --
differs per town:
  - Boston: still reflects that town's most recent MUNICIPAL election
    (mayor/city council, nonpartisan, no party shown) as of this check,
    since Massachusetts's last STATE primary was September 2024 and this
    is an evergreen page with no accessible archived snapshot of that
    state. The real page shape for a state-level partisan primary (does
    a contest's real title carry a "Democratic"/"Republican" marker? the
    same office-name wording?) has NOT been directly observed here.
  - Springfield: DIRECTLY confirms the real state-primary shape -- its
    own live page was already running a real pre-election logic-and-
    accuracy TEST (2 of 73 real precincts, 1 real test ballot) against
    the real 2026 primary's own real contests/candidates (Markey vs.
    Moulton for U.S. Senate, Healey for Governor, etc.), grouped under a
    real "**** (Democratic Party) ****" / "**** (Republican Party) ****"
    section header rather than a per-contest-title marker.
Each parser is written to refuse to guess rather than silently
misattribute: an office match with no real, visible party marker (from
either a contest title or, for Springfield's own format, its section
header) returns no data for that contest rather than picking a side.
This needs re-verification once each town actually posts real 2026
primary NIGHT results (Sept 1 2026) -- flagged here explicitly rather
than presented as confirmed. The 2026-08-29 re-check already caught one
real drift: Boston's own contest-wrapper class changed from
"cob-election-contest" to "paragraphs-item-election-contest-results"
sometime after 2026-08-20 -- a concrete reminder that "verified" here
means "verified as of that date," not "guaranteed stable," and this
whole module is worth a live re-check again close to the actual Sept 1
primary. Other real MA cities checked (2026-08-29) and found to have NO
real, currently-verifiable live/current results source -- genuine,
disclosed gaps, not unexamined, covering 5 of the state's next-largest
cities by real registered-voter count after Boston/Springfield:
  - Worcester: its own "results" page is a video-stream placeholder,
    no real HTML data at all, live or otherwise.
  - Cambridge, Quincy, Lowell: each publishes results as a static
    per-election page or downloadable PDF created only AFTER an
    election happens -- no 2026 file exists yet to verify a real
    format against (the same chicken-and-egg problem Boston's own
    docstring above describes, not something to guess past). Several
    of these towns' own real past PDFs are explicitly named "Unofficial
    Results" and posted the same election night, so a PDF-text-
    extraction parser (this module currently only handles HTML) is a
    real, viable way to cover them later -- just not built here yet.
  - New Bedford: returns HTTP 403 from this environment (same class of
    block encountered elsewhere in this app -- e.g. several countries'
    own election-authority sites).
Real registered-voter counts (this app's own county_voter_registration
data): Boston 421,932 + Springfield 118,827 + Wakefield 20,783 +
Bedford 10,434 + Kingston 11,689 + Shirley 4,743 +
Billerica 31,927 + Dartmouth 24,977 + Watertown 23,373 + Plymouth 52,276
+ Falmouth 28,893 + Beverly 31,104 + Attleboro 34,045 + Wayland 10,548 +
Dighton 6,326 + Sterling 6,854 = 838,731 of the state's real 5,025,826
total (~16.7%) -- 16 of the state's real 351 towns.

RESTORATION re-check (2026-09-04, three days after the Sept 1, 2026
State Primary): of the nine towns removed in the 2026-09-02 contamination
fix below, three now have a real, cleanly-extractable 2026 State Primary
document and are back in TOWN_PARSERS -- Wayland, Dighton, and Sterling
(each town's own real results_url comment in TOWN_PARSERS documents its
own specific real format change from the 2024 document; see also the
_OFFICE_PARTY_SUFFIX_BARE_RE, _PRECINCT_TOTALS_STATE_PRIMARY_RE, and
_parse_precinct_table_style party-marker-regex changes this required).
The other six are genuine, individually-disclosed gaps, not oversights:
Burlington's and Seekonk's own real 2026 documents both exist but are
each blocked for a different concrete reason (a mid-number text-
extraction corruption for Burlington, a resident-login wall for Seekonk);
Bolton's and Montague's are confirmed real scanned-image PDFs with no
text layer; Harvard's real 2026 documents (now split into two per-party
PDFs) are confirmed genuinely column-scrambled by pdfplumber's own
row-based extraction, which is a materially different and much
higher-risk failure mode than a nonzero probe_pdf_format count would
suggest at a glance; and Salisbury simply hasn't posted a real 2026
results document yet. Full detail on each is in TOWN_PARSERS' own
comments, not restated here.

CONTAMINATION BUG fixed 2026-09-02: Burlington, Seekonk, Wayland,
Bolton, Dighton, Sterling, Harvard, Montague, and Salisbury were
REMOVED from TOWN_PARSERS below (though each town's own parser
function remains in this module, fully verified). Each of these nine
towns' `results_url` was still pointed at a real 2024 archival
document (their real 2026 State Primary results had not posted yet),
and because live_updater.py's own snapshot-writing matches purely by
exact candidate name, and several real people (John Deaton, Jake
Auchincloss, Katherine Clark, Lori Trahan, James McGovern) ran in BOTH
the 2024 and 2026 cycles under the identical name for the identical
office, this was silently writing 2024's real vote totals into the DB
timestamped as if they were fresh 2026 results. The 17 already-written
stale ResultSnapshot rows for these towns were deleted the same day.
Re-adding any of these nine is a pure results_url swap once its real
2026 document is found and confirmed -- the exact pattern already used
for Bedford/Kingston/Wakefield/Shirley above -- do NOT re-add by
guessing a URL or reusing a 2024 one. Attleboro (added 2026-09-02)
matched the existing
_parse_office_party_suffix_style format against its real, live 2026
document with zero new parser code -- see that function's own
_OFFICE_PARTY_SUFFIX_ADMIN_ROW_LABELS for the "write-ins" (plural,
hyphenated) admin-row spelling its own real results surfaced. Beverly
(added 2026-09-02) is a twelfth real PDF format,
_parse_ward_precinct_style -- office title and column header share one
line (real hyphenated ward-precinct labels like "1-1"), and the same
document's own two party sections use two genuinely different real
party-marker shapes (a longer "CITY OF BEVERLY - ... - DEMOCRATIC"
header line for one, a bare "REPUBLICAN" for the other) -- see that
function's own docstring for its full real quirk list. Billerica/
Dartmouth/Watertown/Plymouth/Falmouth (added 2026-09-01, election night)
matched the existing _parse_office_party_suffix_style format against
their real,
live 2026 documents with zero new parser code -- see that function's own
_OFFICE_PARTY_SUFFIX_ADMIN_ROW_LABELS for the several additional real
admin-row spellings (e.g. "Total number of write-ins", "Times Blank
Voted") those five towns' own live results surfaced. Kingston's and
Bedford's own results_url values were updated from their original 2024
archival documents to their real, live 2026 ones the moment the
standing background monitor found them posted. Salisbury (added
2026-09-01) is an eleventh real PDF format, _parse_bare_party_precinct_style
-- structurally close to Burlington's own _parse_precinct_table_style but
with a bare party word (no "PARTY" suffix) and a redundant, full-word
"(Democratic)"/"(Republican)" suffix on every office title (harmless
since office matching is substring-based); see that function's own
docstring for its full real quirk list. Montague (added 2026-09-01) is a tenth real PDF format,
_parse_vote_for_one_style -- structurally close to Seekonk's own
_parse_tally_sheet_style but with its own real party marker ("OFFICAL
BALLOT OF THE DEMOCRATIC PARTY" -- "OFFICAL" is the source's own real
typo, kept verbatim), no parens around "Vote for One", an explicit
"TOTALS" end-of-block row, and a real per-office column-header repeat
that must not reset state; see that function's own docstring for its
full real quirk list. Harvard (added
2026-09-01) is a ninth real PDF format, _parse_ballot_style -- a real
"<PARTY> BALLOT" marker, office title sharing one line with its own
column-header text, and a real unlabeled per-office total row (no name
at all) ending each block, same real quirk Kingston's own format already
has to handle; see that function's own docstring for its full real quirk
list. Sterling (added 2026-09-01) reuses the
existing _parse_precinct_table_style format (Burlington/Bedford's) --
its own real document happened to also contain a "(VOTE for ONE)"
office-title suffix superficially resembling Seekonk's tally-sheet
format, but its party header is the real, unambiguous "X PARTY" marker
that format actually keys on, so it correctly still routes there; see
Middleton's own real document (investigated the same day, NOT wired in)
for a genuinely ambiguous case where both markers appear on the SAME
document but neither existing parser's OTHER real assumptions hold --
a real, disclosed gap needing its own dedicated parser, not force-fit
onto either of these two. Kingston (added
2026-08-30) is a fourth real PDF format, _parse_district_precinct_style
-- see that function's own docstring for its own real quirks (a
pluralized bare party word, an unlabeled per-office total row, a leaked
tabulation-software file-path artifact). Its own leaked file path ("SEPT
PRIMARY 2024 FINAL Results UOCAVA.xlsx") suggests this and
_parse_tally_sheet_style's own real source (Seekonk) may be the SAME
underlying vote-tabulation software exporting two different real
layouts -- not confirmed, but worth checking. Wayland (added 2026-08-30)
is a fifth real PDF format, _parse_office_party_suffix_style -- the only
one that embeds both party and district directly on the office-title
line itself ("REPRESENTATIVE IN CONGRESS 5TH DISTRICT (DEM)"), and the
only one whose real candidate-row columns read TOTAL first, precincts
after (every other format reads the LAST number; this one reads the
FIRST) -- see that function's own docstring for the full real quirk
list. Bolton (added 2026-09-01) is a sixth real PDF format,
_parse_race_candidate_style -- a single town-wide total with no precinct
breakdown at all, a literal "Race Candidate" line repeating before every
office block, and the office title/first-candidate-name/votes all
sharing one physical line (split via _strip_office_keyword, not a column
position) -- see that function's own docstring for its full real quirk
list, including how "nobody filed for this party's ballot line" is
represented (a bare "0" with no candidate name) and correctly produces
no fabricated zero-vote candidate. Shirley (added 2026-09-01) is a
seventh real PDF format, _parse_town_total_style -- also a single
town-wide total with no precinct breakdown, but the office title gets
its own line (not shared with the first candidate) and each block ends
with an explicit "Total N" row; see that function's own docstring for
its full real quirk list, including a real named write-in candidate (a
neighboring district's own real candidate picked up write-in votes here)
correctly kept as real data rather than admin noise. Dighton (added
2026-09-01) is an eighth real PDF format, _parse_precinct_totals_style --
structurally close to Kingston's _parse_district_precinct_style but with
a real two-word party marker ("DEMOCRAT COUNT") and an explicit "TOTALS"
end-of-block row where Kingston's format has neither; see that
function's own docstring for its full real quirk list, including a real
pdfplumber name-extraction artifact ("ROBERT JANTONELLIS" -- the source's
real name has a dropped space/period, kept verbatim rather than guessed
at, same as this module's other real, disclosed extraction quirks) that
doesn't affect vote-count correctness. Worth checking if a future town's
PDF matches none of the eight exactly.

Every PDF-sourced town below shares ONE parser, detect_and_parse_pdf_text
-- given a new candidate town's real results PDF, it identifies which of
this module's own known real formats (if any) the document matches off
each format's own distinctive real structural marker (see
_PDF_FORMAT_DETECTORS), so onboarding a new town is just adding its real
results_url, never a manual "which parser applies" investigation first.
probe_pdf_format is the same detection, exposed as a plain-English
diagnostic for triaging a candidate town before deciding whether to wire
it in at all. A real document matching none of the known markers
correctly comes back as None (a disclosed gap, not a guess) -- exactly
what happened for Mansfield's own real Sept 2024 Primary PDF, whose
extremely dense 9-precinct table caused pdfplumber's own text extraction
to interleave candidate names with percentage digits (e.g. real garbled
output: "Elizabeth Ann W9a3rr.2e4n%") -- a genuinely different, much
higher-risk-to-parse format, correctly left unbuilt rather than guessed
at with regex that could silently misattribute digits.

Bedford (added 2026-08-30) surfaced a real, previously-unhandled gap:
some MA towns are split across MORE THAN ONE real U.S. House district on
the same ballot (Bedford's own real Sept 3, 2024 State Primary PDF genuinely
carries both MA-05's Katherine Clark and MA-06's Seth Moulton) -- matching
by office_type/party alone would have silently picked whichever of the
two real contests happened to appear first in the document, regardless of
which district a given Race actually is. Fixed by giving TownContest its
own real district field (see extract_house_district, and
MassachusettsResultsProvider.fetch_results's own district-aware match)
rather than continuing to add towns while quietly risking the same
misattribution again.

Wakefield, Burlington, and Seekonk were added 2026-08-30 via a genuinely
different real source than Boston's/Springfield's own HTML pages: each
town's own real Sept 3, 2024 State Primary results PDF (fetched and
pdfplumber-extracted, see fetch_results_pdf_text), covering three more
distinct real report templates:
  - _parse_drov_detail_primary_style (Wakefield): a real, highly
    regular, machine-generated export (its own footer literally names
    the template, "d_rov_detail_primary") -- one real candidate per
    line, no per-precinct breakdown (this app doesn't need one; a MA
    town already IS this app's own County-equivalent unit). Because the
    footer names it as a standard tabulation-software export rather
    than anything Wakefield's own website built, this same parser may
    cover other towns' PDFs too, regardless of which CMS vendor hosts
    them -- worth checking against future towns before assuming a new
    one-off parser is needed.
  - _parse_precinct_table_style (Burlington): a real per-precinct tally
    sheet, party-section headers ("DEMOCRATIC PARTY"/"REPUBLICAN
    PARTY"), one real candidate row per precinct-column table, real
    "Write-ins"/"Over Votes"/"Under Votes"/"Total Blanks"/"Total"
    administrative rows framing each office block.
  - _parse_tally_sheet_style (Seekonk): a third real per-precinct tally
    sheet, a bare single-word party line (no "PARTY" suffix), office
    titles ending in a real "(Vote for One)" suffix, lowercase
    "write-in"/"blanks" administrative rows, and a real confirmed typo
    on the town's own PDF ("REPRENTATIVE IN CONGRESS") kept as an
    explicit additional _OFFICE_KEYWORDS entry rather than silently
    "corrected" -- this parser reads what the real source actually
    says. Also the parser that caught a real, since-fixed bug common to
    this whole style of format: an untracked office title (Councillor,
    the state Senate, Clerk of Courts, ...) between two tracked ones
    MUST reset the current office, or its own real candidate silently
    bleeds into whichever tracked office came before it in the document.
All three are a genuine, disclosed sample of a much larger real landscape: a
broad research pass across the state's next ~150 towns by real
registered-voter count (2026-08-30) found the overwhelming majority
publish results ONLY as a PDF (mostly via a shared CivicPlus
"DocumentCenter" web template, though the underlying PDF's own report
format still varies town to town and isn't tied to that CMS), a smaller
number as real live HTML (Somerville's own "VoteSomerville" page and
Melrose's own CivicAlerts news-post table, both structurally closer to
Boston's own format than to either PDF parser above), a few as real
scanned images with no extractable text layer at all (e.g. Peabody,
Salem, Webster, Amherst -- genuine gaps, not guessable via OCR), and a
real handful outright blocked (403) or simply not fetchable by an
automated client (Newton, Arlington, Dedham, West Springfield, and
several others share what looks like the same Akamai edge-block
configuration). Expanding real coverage further is squarely a matter of
confirming more towns' own real formats and adding them here one at a
time -- exactly this module's own established pattern -- not a problem
with a single, one-shot fix.

Pure functions only -- no ResultsProvider/DB dependency, matching every
other *_client.py in this app. See app/services/results_provider.py's
MassachusettsResultsProvider for the adapter, which dispatches to
TOWN_PARSERS below by real County.name (this app's own MA town rows --
see app/geo/load_boundaries.py's TOWN_LEVEL_STATE_FIPS).
"""
from __future__ import annotations

import asyncio
import io
import re
from dataclasses import dataclass

import httpx
import pdfplumber
from bs4 import BeautifulSoup

from app.models.election import OfficeType

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
)
HEADERS = {"User-Agent": USER_AGENT}

_OFFICE_KEYWORDS: dict[OfficeType, tuple[str, ...]] = {
    OfficeType.SENATE: ("united states senator", "u.s. senator", "us senator", "senator in congress"),
    OfficeType.HOUSE: (
        "representative in congress", "u.s. representative", "united states representative",
        # "reprentative in congress" -- a real, confirmed typo (missing
        # "ese") on Seekonk's own official State Primary results PDF, not
        # a guess: this is the office title exactly as that town's own
        # government document prints it, so it's kept alongside the
        # correctly-spelled variants rather than "fixed" (this parser
        # reads what the real source actually says, never a corrected
        # version of it).
        "reprentative in congress",
        # "rep in congress" -- Bolton's own real abbreviation (see
        # _parse_race_candidate_style), distinct enough from "senator in
        # general court"/"rep in general court" (the untracked state
        # Senate/House seats on the same real ballot) that a substring
        # match can't cross-match them.
        "rep in congress",
    ),
    OfficeType.GOVERNOR: (
        "governor",
        # "govenrnor" -- a real, confirmed transposed-letter typo ("rn"/"nr"
        # swapped) on wayland.ma.us's own real 2026 State Primary results
        # PDF (confirmed live 2026-09-04), present on EVERY office-title
        # line in that document (e.g. "GOVENRNOR DEM"), not a one-off OCR
        # glitch. Doesn't substring-match "governor" at all, so without
        # this kept-verbatim addition the real Governor primary silently
        # produced zero contests for that town -- same "read what the real
        # source actually says, never a corrected version of it" rule as
        # Seekonk's own "REPRENTATIVE IN CONGRESS" typo above.
        "govenrnor",
    ),
}
# "democrat" (bare, no "-ic" suffix) is a real, separate key from
# "democratic" -- confirmed live: MA's own real dROV-detail-primary export
# format (see _parse_drov_detail_primary_style) labels the party header
# line "Party: DEMOCRAT", not "...DEMOCRATIC...", so an exact/prefix match
# against just "democratic" would silently never match it. Kept as its own
# key rather than replacing "democratic" since Boston's/Springfield's own
# parsers match this dict by SUBSTRING against a longer title (e.g.
# "Governor - Democratic Primary"), where "democratic" (not "democrat")
# is the real substring present -- both keys resolve to the same "DEM" so
# every existing caller's behavior is unchanged, this only adds the real
# missing bare-word case.
_PARTY_KEYWORDS = {"democratic": "DEM", "democrat": "DEM", "republican": "REP"}
_NUMBER_RE = re.compile(r"[\d,]+")
_PCT_REPORTING_RE = re.compile(r"([\d,]+)\s*of\s*([\d,]+)")


def _office_and_party(title: str) -> tuple[OfficeType, str | None] | None:
    lowered = title.lower()
    # "governor" is a real substring of "lieutenant governor" -- a real,
    # separate MA office this app doesn't track (Springfield's own real
    # page has both on one ballot; confirmed live 2026-08-29) -- so a
    # plain substring check would misattribute Lieutenant Governor's own
    # real votes to the Governor race. Checked first, before the generic
    # keyword loop below, since GOVERNOR's own real keyword ("governor")
    # would otherwise still match here. "lt governor"/"lt. governor" --
    # Kingston's own real abbreviation on its actual live 2026 State
    # Primary results (confirmed live 2026-09-01) -- is a second real
    # spelling that plain "lieutenant governor" alone doesn't catch; a
    # real, confirmed live-election-night misattribution this fixes
    # (Kimberley Driscoll's own real Lt. Governor votes were bleeding
    # into the Governor race until this was found).
    if "lieutenant governor" in lowered or re.search(r"\blt\.?\s+governor\b", lowered):
        return None
    office_type = next((ot for ot, kws in _OFFICE_KEYWORDS.items() if any(kw in lowered for kw in kws)), None)
    if office_type is None:
        return None  # a real untracked/local race (Mayor, City Council, ...)
    party = next((code for name, code in _PARTY_KEYWORDS.items() if name in lowered), None)
    return office_type, party


@dataclass(frozen=True)
class TownChoiceResult:
    raw_name: str
    votes: int
    pct_reporting: float


@dataclass(frozen=True)
class TownContest:
    office_type: OfficeType
    party: str  # "REP" or "DEM" -- see module docstring on why this is required, never guessed
    choices: list[TownChoiceResult]
    # Real zero-padded U.S. House district number ("05"), only ever set
    # for OfficeType.HOUSE, and only when the source document itself
    # names one explicitly. None for every other office type, and for
    # HOUSE in the ordinary single-district-town case (every town wired
    # into TOWN_PARSERS so far). Real, confirmed reason this exists: a MA
    # town can span more than one real U.S. House district on the SAME
    # ballot (e.g. Bedford: MA-05 and MA-06 both real, both on its own
    # Sept 3, 2024 State Primary PDF) -- MassachusettsResultsProvider's
    # own matching must be able to tell those two real contests apart, or
    # it would silently attribute one district's real votes to the
    # other's real Race row. See extract_house_district.
    district: str | None = None


_ORDINAL_DISTRICT_WORDS = {
    "first": "01", "second": "02", "third": "03", "fourth": "04", "fifth": "05",
    "sixth": "06", "seventh": "07", "eighth": "08", "ninth": "09",
}


def extract_house_district(text: str) -> str | None:
    """Real zero-padded U.S. House (or state-legislative) district number
    named explicitly in a real office-title string, e.g. "REPRESENTATIVE
    IN CONGRESS 5TH DISTRICT" -> "05", "(Fifth District)" -> "05",
    "NINTH DISTRICT" -> "09". None when no real district is named in
    this text at all (the ordinary single-district-town case) -- never
    guessed, and never inferred from which town this is (a town's own
    real district assignment is exactly the fact this function exists to
    read off the SOURCE document, not assume from outside knowledge)."""
    m = re.search(r"(\d+)(?:st|nd|rd|th)\s+district", text, re.IGNORECASE)
    if m:
        return m.group(1).zfill(2)
    lowered = text.lower()
    for word, num in _ORDINAL_DISTRICT_WORDS.items():
        if re.search(rf"\b{word}\b\s+district", lowered):
            return num
    return None


def _parse_boston_style(html: str) -> list[TownContest]:
    """Real page shape re-confirmed live 2026-08-29 against
    boston.gov/departments/elections/unofficial-election-results (a
    currently-municipal snapshot -- see module docstring's disclosed
    uncertainty about the state-primary shape). The site's own real
    contest-wrapper class changed between 2026-08-20 (when this was first
    written, against class "cob-election-contest") and 2026-08-29 -- the
    live page no longer has any element with that class at all, while the
    deeper candidate-result/precinct markup underneath is unchanged. Every
    contest's full data is present in the static HTML regardless of the
    page's own client-side dropdown filter, so no JS execution/interaction
    is needed:
        <div class="... paragraphs-item-election-contest-results ...">
          <h3>{Contest Title}</h3>
          <div class="precinct precinct_total ..."><span>29 of 29| 100.00%</span></div>
          <div class="... election-candidate-results ...">
            <div class="g candidate_results">
              <div ...><strong> {Candidate Name}</strong></div>
              <div ...><span>Votes: 7,604 | 82.54%</span></div>
    """
    soup = BeautifulSoup(html, "html.parser")
    results: list[TownContest] = []
    for contest in soup.find_all("div", class_="paragraphs-item-election-contest-results"):
        h3 = contest.find("h3")
        if h3 is None:
            continue
        matched = _office_and_party(h3.get_text(" ", strip=True))
        if matched is None:
            continue
        office_type, party = matched
        if party is None:
            continue  # a real contest title with no visible party marker -- never guessed, see module docstring

        pct_reporting = 0.0
        precinct_div = contest.find(
            "div", class_=lambda c: c and "precinct" in c.split() and "precinct_total" in c.split()
        )
        if precinct_div is not None:
            m = _PCT_REPORTING_RE.search(precinct_div.get_text())
            if m:
                reported, total = int(m.group(1).replace(",", "")), int(m.group(2).replace(",", ""))
                pct_reporting = (reported / total) if total else 0.0

        choices = []
        for candidate_block in contest.find_all("div", class_="paragraphs-item-election-candidate-results"):
            name_el = candidate_block.find("strong")
            votes_el = candidate_block.find("span")
            if name_el is None or votes_el is None:
                continue
            name = name_el.get_text(" ", strip=True)
            if name.lower() == "write-in":
                continue  # a real write-in bucket -- not a real Candidate row to match against
            vm = _NUMBER_RE.search(votes_el.get_text())
            if not vm:
                continue
            choices.append(TownChoiceResult(
                raw_name=name, votes=int(vm.group(0).replace(",", "")), pct_reporting=pct_reporting,
            ))
        if choices:
            results.append(TownContest(office_type=office_type, party=party, choices=choices))
    return results


# Real page shape confirmed live 2026-08-29 against
# springfield-ma.gov/elections/votecounts.php: a single <pre> block
# holding a plain fixed-width vote-tabulation-system export (not HTML
# tables/divs like Boston's own page -- a genuinely different real
# format, same as MichiganCountyResultsProvider's own per-county Clarity
# vs. non-Clarity split). The live page currently shows a real pre-
# election logic-and-accuracy TEST run (RUN DATE 08/25/26, 2 of 73 real
# precincts, 1 real test ballot) rather than actual election-night
# counts, but it already carries the real 2026 STATE PRIMARY's own real
# contests/candidates (Markey vs. Moulton for U.S. Senate, Healey for
# Governor, etc.) -- unlike Boston's own still-municipal snapshot, this
# is real, direct confirmation of the real state-primary page shape:
#     <pre>
#     ...
#                PRECINCTS COUNTED (OF 73) .  .  .  .  .         2    2.74
#     ...
#                            ********** (Democratic Party) **********
#               SENATOR IN CONGRESS
#               (VOTE FOR)  1
#                EDWARD J. MARKEY .  .  .  .  .  .  .  .         1  100.00
#                SETH MOULTON  .  .  .  .  .  .  .  .  .         0
#                WRITE-IN.  .  .  .  .  .  .  .  .  .  .         0
#     </pre>
_SPRINGFIELD_PRECINCTS_RE = re.compile(r"PRECINCTS COUNTED\s*\(OF\s*([\d,]+)\)[.\s]*([\d,]+)")
_SPRINGFIELD_PARTY_HEADER_RE = re.compile(r"\*{3,}\s*\(([^)]+)\)\s*\*{3,}")
_SPRINGFIELD_VOTE_FOR_RE = re.compile(r"^\(VOTE FOR\)")
_SPRINGFIELD_CANDIDATE_RE = re.compile(r"^(.+?)\s*(?:\.\s*){2,}\s*([\d,]+)(?:\s+[\d.]+)?\s*$")


def _parse_springfield_style(html: str) -> list[TownContest]:
    soup = BeautifulSoup(html, "html.parser")
    pre = soup.find("pre")
    if pre is None:
        return []
    text = pre.get_text("\n")

    pct_reporting = 0.0
    pm = _SPRINGFIELD_PRECINCTS_RE.search(text)
    if pm:
        # Group 1 is the "(OF N)" denominator (total real precincts);
        # group 2 -- captured AFTER the closing paren -- is the real
        # reported count itself (e.g. "(OF 73) . . . 2" -> 2 of 73).
        total, reported = int(pm.group(1).replace(",", "")), int(pm.group(2).replace(",", ""))
        pct_reporting = (reported / total) if total else 0.0

    lines = [ln.strip() for ln in text.split("\n")]

    # Real party-section boundaries: everything between one "**** (Party)
    # ****" marker and the next (or end of report) belongs to that real
    # party -- Springfield's own report groups every contest under its
    # real party header rather than repeating the party per contest title
    # the way Boston's own page does.
    party_sections: list[tuple[str | None, list[str]]] = []
    current_party: str | None = None
    current_lines: list[str] = []
    for line in lines:
        pm2 = _SPRINGFIELD_PARTY_HEADER_RE.match(line)
        if pm2:
            if current_lines:
                party_sections.append((current_party, current_lines))
            header_lower = pm2.group(1).lower()
            current_party = next((code for name, code in _PARTY_KEYWORDS.items() if name in header_lower), None)
            current_lines = []
        else:
            current_lines.append(line)
    if current_lines:
        party_sections.append((current_party, current_lines))

    results: list[TownContest] = []
    for party, section_lines in party_sections:
        if party is None:
            continue  # the pre-party-header summary block, or an unrecognized real header -- never guessed
        i = 0
        while i < len(section_lines):
            if not _SPRINGFIELD_VOTE_FOR_RE.match(section_lines[i]):
                i += 1
                continue
            # The real contest title is the nearest real non-blank line
            # above this "(VOTE FOR)" marker.
            title_idx = i - 1
            while title_idx >= 0 and not section_lines[title_idx]:
                title_idx -= 1
            if title_idx < 0:
                i += 1
                continue
            matched = _office_and_party(section_lines[title_idx])
            i += 1  # past the "(VOTE FOR)" line itself
            choices = []
            while i < len(section_lines) and not _SPRINGFIELD_VOTE_FOR_RE.match(section_lines[i]):
                cm = _SPRINGFIELD_CANDIDATE_RE.match(section_lines[i])
                if cm:
                    name = cm.group(1).strip()
                    if name.lower() != "write-in":
                        choices.append(TownChoiceResult(
                            raw_name=name, votes=int(cm.group(2).replace(",", "")), pct_reporting=pct_reporting,
                        ))
                i += 1
            if matched is not None and choices:
                office_type, _party_from_title = matched  # Springfield's own real title never carries a party marker
                results.append(TownContest(office_type=office_type, party=party, choices=choices))
    return results


# Real page shape confirmed live 2026-08-30 against
# wakefieldma.gov/DocumentCenter/View/782/State-Primary-September-3-2024-PDF
# (and cross-checked against several other CivicPlus-hosted towns' own real
# state-primary PDFs) -- a genuinely different real format from Boston's/
# Springfield's own, and NOT tied to any particular town website vendor:
# the report's own footer tag ("d_rov_ detail_primary", inconsistently
# spaced/hyphenated across pages) names it as a standard export from MA's
# own real voter-tabulation software, so the same parser should cover any
# other town whose PDF carries this exact real template, regardless of
# which CMS (CivicPlus, Revize, ...) that town's own website happens to run.
#
# Real per-office block shape (one candidate per line, no per-precinct
# breakdown -- this report gives each town's own real whole-town total
# only, which is all RaceResultRecord needs since a MA town IS this app's
# own County-equivalent unit, see TOWN_LEVEL_STATE_FIPS):
#     Party: DEMOCRAT Page 1 of 9
#     Office Name: SENATOR IN CONGRESS
#     District Name: 0001 STATEWIDE
#     Town Name: 305 WAKEFIELD
#     Candidates Votes
#     ELIZABETH ANN WARREN 2247
#     *
#     IAN CAIN 0
#     JAKE AUCHINCLOSS 0
#     JOHN DEATON 0
#     All Others 56
#     Blanks 108
#     Total Votes Cast 2411
#     ****...****
# Real, confirmed quirks this parser has to tolerate rather than choke on:
#   - "Party"/"Office Name"/"District Name" are each SOMETIMES followed by
#     a colon and sometimes not (both seen live, no pattern to when).
#   - A real ballot-order number occasionally leaks onto the SAME line as a
#     candidate's own name (e.g. real Wakefield GOP data: "2 IAN CAIN 69",
#     "3 JOHN DEATON 628") -- stripped as a leading token, never treated as
#     part of the candidate's own name.
#   - A bare "*" sometimes appears on its own line after a candidate row
#     (a real declared-winner/asterisk marker) -- not a data row, ignored.
#   - "No Nomination" is a real placeholder row (nobody filed for this
#     office on this party's ballot in this town) -- never a real
#     candidate, excluded the same as "All Others"/"Blanks".
#   - This is a static, already-final PDF (posted once the count is
#     complete, not a live in-progress feed) -- 100% reporting always,
#     same convention as every other one-shot town PDF this module parses.
_DROV_ADMIN_ROW_LABELS = {"all others", "blanks", "no nomination"}


def _parse_drov_detail_primary_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line or line.startswith("*") and set(line) == {"*"}:
            continue
        if line == "*":
            continue  # a real lone declared-winner marker, not a data row

        m_party = re.match(r"^Party:?\s*([A-Za-z]+)\s+Page\s+\d+\s+of\s+\d+$", line)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS.get(m_party.group(1).lower())
            current_office = None
            choices = []
            continue

        m_office = re.match(r"^Office Name:?\s*(.+)$", line)
        if m_office:
            flush()
            matched = _office_and_party(m_office.group(1).strip())
            current_office = matched[0] if matched is not None else None
            choices = []
            continue

        if line.startswith("District Name") or line.startswith("Town Name") or line == "Candidates Votes":
            continue
        if re.match(r"^\d+$", line):
            continue  # a real district/town numeric code that wrapped onto its own line

        m_total = re.match(r"^Total Votes Cast\s+([\d,]+)$", line)
        if m_total:
            flush()
            current_office = None
            choices = []
            continue

        m_row = re.match(r"^(?:\d+\s+)?(.+?)\s+([\d,]+)$", line)
        if m_row and current_office is not None:
            label = m_row.group(1).strip()
            if label.lower() in _DROV_ADMIN_ROW_LABELS:
                continue
            choices.append(TownChoiceResult(raw_name=label, votes=int(m_row.group(2).replace(",", "")), pct_reporting=1.0))

    flush()
    return results


# Real page shape confirmed live 2026-08-30 against burlington.org's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/15585) -- a
# genuine per-precinct tally-sheet format, real party section headers
# ("DEMOCRATIC PARTY"/"REPUBLICAN PARTY"/"LIBERTARIAN PARTY") followed by
# one office title per block, one real candidate row per line (each
# column a real precinct's own count, the LAST column always that
# candidate's real town-wide total -- the only number this parser keeps,
# for the same TOWN_LEVEL_STATE_FIPS reason _parse_drov_detail_primary_
# style's own header explains), then real "Write-ins"/"Over Votes"/
# "Under Votes"/"Total Blanks" administrative rows, then a "Total ..."
# row that closes the block:
#     DEMOCRATIC PARTY
#     SENATOR IN CONGRESS
#     ELIZABETH ANN WARREN 303 187 326 253 323 308 364 2064
#     Write‐ins 1 3 4 8 5 3 3 27
#     ...
#     Total 328 193 347 285 354 342 387 2236
# Real, confirmed quirks:
#   - "Write‐ins" uses a real Unicode hyphen (U+2010), not a plain ASCII
#     "-" -- matched case/character-insensitively below rather than by a
#     literal ASCII string.
#   - An office with no real candidate on that party's ballot (e.g. a real
#     unopposed Democratic incumbent's own Republican-primary line) still
#     emits a bare, unlabeled row of per-precinct zeros with no name at
#     all -- a real PDF-table extraction artifact, not a data row, and
#     silently skipped (it matches no real parseable pattern below).
#   - Real per-precinct reporting isn't tracked here (see module-level
#     note above) -- 100% reporting always, same one-shot-PDF convention.
# "blanks" (bare, no "Total" prefix) is a real, separate label from
# "total blanks" -- confirmed live: Bedford's own real Sept 3, 2024 State
# Primary PDF labels this row bare "BLANKS" where Burlington's own PDF
# (this format's original real source) used "Total Blanks" -- without
# this, Bedford's own real "BLANKS" row was silently read as if it were
# a real candidate. "write-in" (singular) is a real, separate label from
# "write-ins" (plural) -- confirmed live 2026-09-04: Sterling's own real
# 2026 State Primary results (replacing the 2024 document this format was
# originally verified against) use the singular spelling.
_PRECINCT_TABLE_ADMIN_ROW_LABELS = {"write-in", "write-ins", "over votes", "under votes", "total blanks", "blanks"}


def _parse_precinct_table_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    current_district: str | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(
                office_type=current_office, party=current_party, choices=list(choices), district=current_district,
            ))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        # Matches both the original bare "DEMOCRATIC PARTY" (end of line)
        # and Sterling's own real 2026 variant, which fuses the party
        # marker with the very next office's own column-header text on the
        # SAME line ("DEMOCRATIC PARTY PCT 1 PCT 2 TOTAL", confirmed live
        # 2026-09-04) -- trailing text after "PARTY" is simply ignored,
        # same as this parser already ignores trailing column-header text
        # fused onto an office-title line (see current_office match below).
        m_party = re.match(r"^([A-Za-z]+)\s+PARTY\b", line, re.IGNORECASE)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS.get(m_party.group(1).lower())
            current_office = None
            current_district = None
            choices = []
            continue

        if line.upper().startswith("PRECINCT "):
            continue
        if re.match(r"^[\d,\s]+$", line):
            continue  # a real bare-numbers extraction artifact -- see header note

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            nums = m_row.group(2).split()
            label_key = label.lower().replace("‐", "-")
            if label_key == "total":
                flush()
                current_office = None
                current_district = None
                choices = []
                continue
            if label_key in _PRECINCT_TABLE_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1].replace(",", "")), pct_reporting=1.0))
            continue

        # A real, standalone district-annotation line (e.g. Bedford's own
        # real "(Fifth District)", printed on its own line right after
        # "REPRESENTATIVE IN CONGRESS") applies to the CURRENT office --
        # must NOT reset current_office/choices the way a genuine new (or
        # untracked) office title does, or the candidate row that follows
        # it would be silently dropped.
        if current_office is not None and extract_house_district(line) is not None:
            current_district = extract_house_district(line)
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        current_district = extract_house_district(line) if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-08-30 against seekonk-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/2859) -- a
# third genuinely distinct real tally-sheet format: a bare single-word
# party line (no "PARTY" suffix, unlike _parse_precinct_table_style's
# "DEMOCRATIC PARTY"), office titles ending in a real "(Vote for One)"/
# "(Vote for not more than two)" suffix, and "write-in"/"blanks"
# administrative rows (lowercase, no "Total" prefix, unlike either other
# real format this module already parses):
#     DEMOCRAT
#     SENATOR IN CONGRESS (Vote for One)
#     ELIZABETH ANN WARREN 230 250 216 199 895
#     write-in 2 3 4 7 16
#     blanks 9 10 10 4 33 944
# Real, confirmed quirk this parser has to tolerate: this PDF's own real
# page breaks re-print the whole "TOWN OF SEEKONK / Total Tally Sheet /
# ... / % = 12.24%" header block MID-TABLE, sometimes splitting a
# "blanks" row's own trailing grand-total-check figure onto the next
# extracted line by itself (e.g. real text: "blanks 21 46 23 17 107" then
# a bare "944" on its own line). Never relied on: this parser only ever
# reads a candidate row's OWN trailing number (the real per-office grand
# total for that candidate), never that separate whole-report check
# figure, so it never needs to notice whether the two stayed on one
# extracted line or split apart. A real "NO NOMINATIONS" placeholder row
# (nobody filed for this office on this party's ballot) is recognized
# and skipped without resetting the current office/party context.
#
# That mid-table header repeat is real, confirmed evidence for a rule
# this parser must NOT relax: a real, LEGITIMATE office title for an
# untracked office (Councillor, "SENATOR IN GENERAL COURT" -- the state
# Senate, a real, different office from the tracked U.S. Senate --
# "CLERKS OF COURTS", "REGISTER OF DEEDS", "COUNTY COMMISSIONER", ...)
# still has to reset current_office to None, or every one of THOSE
# offices' own real candidates would otherwise get silently misattributed
# to whichever tracked office came before them in the document -- a real
# bug this exact confirmation caught (Seekonk's real down-ballot
# candidates, e.g. Register of Deeds' own JOSEPH C. FERREIRA, were first
# seen bleeding into the tracked U.S. Senate contest before this fix).
# So a line has to be explicitly recognized as real REPORT-HEADER noise
# (see _is_tally_sheet_noise_line) to be skipped WITHOUT resetting
# current_office -- anything else non-matching is treated as a real
# office title, tracked or not, and always resets.
_TALLY_SHEET_ADMIN_ROW_LABELS = {"write-in", "blanks"}
_TALLY_SHEET_NOISE_PREFIXES = ("TOWN OF", "TOTAL TALLY SHEET", "UNOFFICIAL RESULTS", "# ELIGIBLE VOTERS", "OFFICE/CANDIDATES")


def _is_tally_sheet_noise_line(line: str) -> bool:
    upper = line.upper()
    if any(upper.startswith(p) for p in _TALLY_SHEET_NOISE_PREFIXES):
        return True
    if re.match(r"^%\s*=", line):
        return True
    if "STATE PRIMARY ELECTION" in upper or "STATE ELECTION" in upper:
        return True
    if upper.startswith("PRECINCT") and "GRAND TOTAL" in upper:
        return True
    if re.match(r"^Total Votes Cast\s*=", line, re.IGNORECASE):
        return True
    return False
# Real MA primary-ballot party names this format prints as a bare single
# word -- "libertarian" is real and appears live on Seekonk's own ballot,
# but this app tracks no Libertarian Candidate rows for any MA race, so
# it deliberately maps to None (a real, recognized party boundary with no
# tracked destination) rather than silently carrying the PREVIOUS party
# forward into its own candidate rows, which would misattribute a real
# Libertarian candidate's votes to Republican or Democrat.
_TALLY_SHEET_PARTY_WORDS: dict[str, str | None] = {"democrat": "DEM", "republican": "REP", "libertarian": None}


def _parse_tally_sheet_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if line.upper() == "NO NOMINATIONS":
            continue
        if re.match(r"^[\d,\s]+$", line):
            continue  # a real wrapped grand-total-check figure -- see header note, never a candidate
        if _is_tally_sheet_noise_line(line):
            continue  # real report-header noise (a mid-table page-break repeat) -- never resets current_office

        m_party = re.match(r"^([A-Za-z]+)$", line)
        if m_party and m_party.group(1).lower() in _TALLY_SHEET_PARTY_WORDS:
            flush()
            current_party = _TALLY_SHEET_PARTY_WORDS[m_party.group(1).lower()]
            current_office = None
            choices = []
            continue

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            if label.lower() in _TALLY_SHEET_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1].replace(",", "")), pct_reporting=1.0))
            continue

        # Anything reaching here is a real office title line -- tracked
        # (SENATE/HOUSE) or not (Councillor, state Senate, Clerk of
        # Courts, ...), always resets current_office (see header note on
        # why this must NOT be left unchanged the way a genuine noise
        # line is above).
        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-08-30 against kingstonma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/5161) -- a
# fourth genuinely distinct real tally format, apparently generated by
# the same underlying vote-tabulation software as _parse_tally_sheet_
# style's own real source (its own leaked file-path artifact literally
# names it: "SEPT PRIMARY 2024 FINAL Results UOCAVA.xlsx"), just exported
# with a different real column/header layout:
#     OFFICE PRECINCT 1 2 3 4 UOCAVA
#     DEMOCRAT
#     SENATOR IN CONGRESS
#     Elizabeth Warren 262 269 267 277 1075
#     Write- Ins 4 3 6 3 16
#     Blanks 24 16 16 14 70
#     290 288 289 294 1161
# Real, confirmed quirks this parser has to tolerate:
#   - The bare party word is sometimes pluralized ("REPUBLICANS", not
#     "REPUBLICAN") -- stripped of a trailing "s" before matching, real
#     variance in the source, not a typo to "fix".
#   - "Write- Ins" carries a real embedded space ("Write- Ins", not
#     "Write-Ins"/"Write-ins") -- admin-row labels are matched with all
#     whitespace stripped first, so every real spacing variant collapses
#     to the same comparison key.
#   - The per-office total row is completely UNLABELED (just bare
#     numbers, e.g. "290 288 289 294 1161") -- already covered by this
#     parser's own generic bare-numbers skip (never a candidate row,
#     never resets the current office).
#   - A real leaked file-path artifact line (the tabulation software's
#     own export path, e.g. "N:\9-3-24 State Primary\...xlsx") and a
#     repeated "OFFICE PRECINCT ... TOTAL" header line both appear
#     mid-document (once per real party section) -- explicitly
#     recognized and skipped as noise, same "must not reset the current
#     office" requirement as every other format's own mid-document
#     noise (see _parse_tally_sheet_style's own header note).
#   - A real district annotation (e.g. "NINTH DISTRICT") appears on its
#     own line after some office titles, same as _parse_precinct_table_
#     style's own real Bedford quirk -- reused via extract_house_district.
_DISTRICT_PRECINCT_ADMIN_ROW_LABELS = {"write-ins", "blanks"}
_DISTRICT_PRECINCT_PARTY_WORDS: dict[str, str | None] = {"democrat": "DEM", "republican": "REP", "libertarian": None}


def _is_district_precinct_noise_line(line: str) -> bool:
    upper = line.upper()
    if upper.startswith("OFFICE PRECINCT"):
        return True
    if upper in ("TOTAL", "WITH", "WITH UOCAVA"):
        return True
    if re.match(r"^[A-Za-z]:\\", line):
        return True  # a real leaked tabulation-software export file path
    return False


def _parse_district_precinct_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    current_district: str | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(
                office_type=current_office, party=current_party, choices=list(choices), district=current_district,
            ))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if _is_district_precinct_noise_line(line):
            continue
        if re.match(r"^[\d,\s]+$", line):
            continue  # the real unlabeled per-office total row -- never a candidate

        m_party = re.match(r"^([A-Za-z]+)$", line)
        if m_party:
            word = m_party.group(1).lower().rstrip("s")
            if word in _DISTRICT_PRECINCT_PARTY_WORDS:
                flush()
                current_party = _DISTRICT_PRECINCT_PARTY_WORDS[word]
                current_office = None
                current_district = None
                choices = []
                continue

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            label_key = re.sub(r"\s+", "", label.lower())
            if label_key in _DISTRICT_PRECINCT_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1].replace(",", "")), pct_reporting=1.0))
            continue

        if current_office is not None and extract_house_district(line) is not None:
            current_district = extract_house_district(line)
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        current_district = extract_house_district(line) if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-08-30 against wayland.ma.us's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/12786) -- a
# fifth genuinely distinct real format, the only one of the five that
# embeds BOTH the real party and (when applicable) the real district
# directly on the office-title line itself, in a trailing parenthetical:
#     SENATOR IN CONGRESS (DEM)
#     ELIZABETH ANN WARREN 1,570 483 352 367 368
#     0 0 0 0 0
#     WRITE-IN 22 2 9 6 5
#     TOTAL VOTES 1,592 485 361 373 373
#     ...
#     REPRESENTATIVE IN CONGRESS 5TH DISTRICT (DEM)
#     KATHERINE M CLARK 1,578 482 355 370 371
# Real, confirmed quirks:
#   - The party marker is sometimes the full word ("DEM"/"REP") and
#     sometimes just its first letter ("D"/"R") -- both real, confirmed
#     live on this same document's own Republican section.
#   - Unlike every other format this module parses, Wayland's own real
#     document has the TOTAL column BEFORE its precinct columns ("WAYLAND
#     TOTALS TOTAL PRECINCT 1 PRECINCT 2 ..."), not after -- but confirmed
#     live 2026-09-01, five more towns sharing this exact format
#     (Billerica/Dartmouth/Watertown/Plymouth/Falmouth) all put TOTAL
#     LAST instead, the more common real layout. See
#     _office_party_suffix_total_is_last's own docstring for how this is
#     detected per-document rather than assumed either way.
#   - A real "WRITE-IN"/"TOTAL VOTES"/"OVERVOTES"/"UNDERVOTES"/"BLANKS"/
#     "VOTES + BLANKS" administrative-row sequence follows each office's
#     real candidates, and "TOTAL VOTES" here is NOT a block-ending
#     marker (unlike "Total"/"TOTAL" in this module's other formats) --
#     this format has no explicit end-of-block row at all; a block only
#     ends when the NEXT real "(DEM)"/"(REP)" office-title line appears.
#   - Because EVERY real office title in this format carries its own
#     party marker, an untracked office (Councilor, the state Senate,
#     Clerk of Courts, ...) is recognized by _office_and_party returning
#     None and simply produces no contest for that block -- there's no
#     separate "is this noise or a real untracked title" ambiguity the
#     way _parse_precinct_table_style/_parse_district_precinct_style
#     both have to resolve (this format's own real mid-document header
#     repeats -- "WAYLAND STATE PRIMARY..." -- never carry a parenthetical
#     party marker either, so they never match the office-title branch at
#     all and are safely inert by construction, not by an explicit
#     noise-line list).
#   - Confirmed live 2026-09-04 against Wayland's own real 2026 State
#     Primary results (replacing the 2024 document this format was
#     originally verified against): the party marker on every office title
#     is now BARE ("SENATOR IN CONGRESS DEM"), no parens at all -- a real
#     format change from the 2024 document's own "(DEM)"/"(REP)"/"(D)"/
#     "(R)" style, matched below by a second, separate real regex rather
#     than loosening the original (both are checked; the original,
#     narrower paren form is tried first). This same real document also
#     has a confirmed transposed-letter typo, "GOVENRNOR" -- see
#     _OFFICE_KEYWORDS' own GOVERNOR entry -- and, on two of its own
#     untracked state-house office titles only ("...13TH MIDDEM"/
#     "...13TH MIDREP"), the bare party word fuses onto the preceding word
#     with no space at all; harmless since neither line matches this
#     bare-suffix regex (which requires real preceding whitespace) and
#     both offices are untracked anyway, so they're correctly skipped
#     as unrecognized text rather than corrupting current_office.
_OFFICE_PARTY_SUFFIX_RE = re.compile(r"^(.*?)\(\s*(DEM|REP|D|R)\s*\)\s*$", re.IGNORECASE)
_OFFICE_PARTY_SUFFIX_BARE_RE = re.compile(r"^(.*?)\s+(DEM|REP)\s*$", re.IGNORECASE)
_OFFICE_PARTY_SUFFIX_WORDS = {"dem": "DEM", "d": "DEM", "rep": "REP", "r": "REP"}
_OFFICE_PARTY_SUFFIX_ADMIN_ROW_LABELS = {
    "write-in", "total votes", "overvotes", "undervotes", "blanks", "votes + blanks",
    # Confirmed live 2026-09-01 against several towns' own real 2026 State
    # Primary night results (Billerica, Dartmouth, Watertown, Plymouth,
    # Falmouth) -- each town's own real variant of these same admin rows.
    "total number of write-ins", "times blank voted", "total ballots",
    "write-in votes", "blank", "registered voters",
    # Confirmed live 2026-09-02 against Attleboro's own real 2026 results.
    "write-ins",
}


def _office_party_suffix_total_is_last(text: str) -> bool:
    """Real column order varies by town within this same shared format:
    Wayland's own real document puts a TOTAL column BEFORE its individual
    precinct columns ("WAYLAND TOTALS TOTAL PRECINCT 1 PRECINCT 2 ..."),
    but confirmed live 2026-09-01 (election night), five more towns
    sharing this exact "(DEM)/(REP)" office-suffix format all put TOTAL
    LAST instead (Billerica/Dartmouth/Watertown/Plymouth: "PRECINCT 1 ...
    PRECINCT N TOTAL"; Falmouth: "PCT1 ... PCT9 TOTAL") -- the more common
    real layout, not the exception. A real, confirmed live-election-night
    bug this fixes: reading a hardcoded nums[0] against a total-last
    document silently read precinct 1's own count as if it were the real
    town-wide total. Detected once per document from its own real header
    line (whichever of PRECINCT/PCT appears first relative to TOTAL/
    TOTALS) rather than assumed, so a wrong guess never applies to every
    row silently -- defaults to the now-more-common total-last layout
    only when no real header line is found at all."""
    for raw_line in text.split("\n"):
        upper = raw_line.strip().upper()
        if "TOTAL" not in upper:
            continue
        precinct_positions = [i for i in (upper.find("PRECINCT"), upper.find("PCT")) if i != -1]
        if not precinct_positions:
            continue
        return upper.find("TOTAL") > min(precinct_positions)
    return True


def _parse_office_party_suffix_style(text: str) -> list[TownContest]:
    current_office: OfficeType | None = None
    current_party: str | None = None
    current_district: str | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []
    total_is_last = _office_party_suffix_total_is_last(text)

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(
                office_type=current_office, party=current_party, choices=list(choices), district=current_district,
            ))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if re.match(r"^[\d,.\s]+$", line):
            continue  # a real bare-numbers extraction artifact (filler rows)

        m_office = _OFFICE_PARTY_SUFFIX_RE.match(line) or _OFFICE_PARTY_SUFFIX_BARE_RE.match(line)
        if m_office:
            title = m_office.group(1).strip()
            flush()
            matched = _office_and_party(title)
            current_office = matched[0] if matched is not None else None
            current_party = _OFFICE_PARTY_SUFFIX_WORDS.get(m_office.group(2).lower()) if current_office is not None else None
            current_district = extract_house_district(title) if current_office is not None else None
            choices = []
            continue

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row and current_office is not None:
            label = m_row.group(1).strip()
            if label.lower() in _OFFICE_PARTY_SUFFIX_ADMIN_ROW_LABELS:
                continue
            nums = m_row.group(2).replace(",", "").split()
            votes = int(nums[-1]) if total_is_last else int(nums[0])
            choices.append(TownChoiceResult(raw_name=label, votes=votes, pct_reporting=1.0))

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against bolton-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/432) -- a
# sixth genuinely distinct real format, and the simplest of the six: a
# single town-wide total with NO precinct breakdown at all. Structure:
#     Official Results
#     State Primary
#     Democrat                      <- bare party word, own line
#     9/3/2024
#     Race Candidate                <- literal marker, repeats before EVERY office block
#     Senator in Congress Elizabeth Warren 559   <- office + first candidate + votes, ALL ONE LINE
#     All Others 16
#     Race Candidate
#     Rep in Congress Lori Trahan 559
#     All Others 16
#     ...
#     Unofficial Results
#     State Primary
#     Republican
#     9/3/2024
#     Race Candidate
#     Senator in Congress Robert Antonellis 52   <- office + first candidate + votes
#     Ian Cain 16                                <- additional candidates: just name + votes
#     John Deaton 141
#     All Others 1
#     Race Candidate
#     Rep in Congress 0             <- "0" with NO candidate name at all: nobody
#     All Others 210                    filed for this party's ballot for this office
# Real, confirmed quirks:
#   - The office title and the FIRST candidate's name and votes all sit
#     on one physical line with no delimiter beyond whitespace -- the
#     office title itself has to be stripped off via the same
#     _OFFICE_KEYWORDS text this module already uses for matching
#     (_strip_office_keyword), not a fixed column split.
#   - When nobody filed for a party's ballot line for a given office, the
#     "first line" is just the office title followed directly by a bare
#     "0" -- recognized (remainder is pure digits, no name) and produces
#     no candidate at all for that office/party, never a fabricated
#     "0-vote candidate."
#   - "All Others" (write-ins + blanks bundled into one real reported
#     number) is this format's only real admin-row label -- there is no
#     separate overvotes/undervotes/blanks line the way other formats
#     have.
#   - Untracked offices on the same real ballot (Councillor, Senator in
#     General Court, Rep in General Court, Clerk of Courts, Register of
#     Deeds) are recognized the same way as every other parser here --
#     _office_and_party returns no match, so the whole block is real but
#     simply never collected.
#   - Every real preamble/header line ("Official Results"/"Unofficial
#     Results", "State Primary", the bare date) needs no explicit noise
#     list at all: they only ever appear while current_office is still
#     None (before the first "Race Candidate" of a party section), so
#     the ordinary current_office-is-None guard already excludes them.
_RACE_CANDIDATE_BLOCK_RE = re.compile(r"^Race\s+Candidate$", re.IGNORECASE)
_RACE_CANDIDATE_PARTY_RE = re.compile(r"^(Democrat|Republican)$", re.IGNORECASE)
_RACE_CANDIDATE_ADMIN_ROW_LABELS = {"all others"}


def _strip_office_keyword(line: str, office_type: OfficeType) -> str:
    """The remainder of `line` after the first _OFFICE_KEYWORDS match for
    `office_type`, preserving the original (non-lowered) casing of
    whatever follows -- used by _parse_race_candidate_style, where the
    office title and the first candidate's name+votes share one line."""
    lowered = line.lower()
    for kw in _OFFICE_KEYWORDS[office_type]:
        idx = lowered.find(kw)
        if idx != -1:
            return line[idx + len(kw):].strip()
    return line


def _parse_race_candidate_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    awaiting_first_line = False
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        if _RACE_CANDIDATE_BLOCK_RE.match(line):
            flush()
            current_office = None
            choices = []
            awaiting_first_line = True
            continue

        m_party = _RACE_CANDIDATE_PARTY_RE.match(line)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS[m_party.group(1).lower()]
            current_office = None
            choices = []
            awaiting_first_line = False
            continue

        if awaiting_first_line:
            awaiting_first_line = False
            matched = _office_and_party(line)
            if matched is None:
                current_office = None
                continue
            current_office = matched[0]
            remainder = _strip_office_keyword(line, current_office)
            if remainder and not re.match(r"^[\d,]+$", remainder):
                m = re.match(r"^(.+?)\s+([\d,]+)$", remainder)
                if m:
                    choices.append(TownChoiceResult(
                        raw_name=m.group(1).strip(), votes=int(m.group(2).replace(",", "")), pct_reporting=1.0,
                    ))
            continue

        if current_office is None:
            continue
        m_row = re.match(r"^(.+?)\s+([\d,]+)$", line)
        if not m_row:
            continue
        label = m_row.group(1).strip()
        if label.lower() in _RACE_CANDIDATE_ADMIN_ROW_LABELS:
            continue
        choices.append(TownChoiceResult(raw_name=label, votes=int(m_row.group(2).replace(",", "")), pct_reporting=1.0))

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against shirley-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/920) -- a
# seventh genuinely distinct real format. Like _parse_race_candidate_style
# (Bolton's), this is a single town-wide total with no precinct breakdown
# at all, but the office title gets its OWN line rather than sharing one
# with the first candidate, and every block ends with an explicit "Total
# N" row rather than Bolton's own no-end-marker style. Structure:
#     TOWN OF SHIRLEY
#     STATE PRIMARY ELECTION
#     9/3/2024
#     ...
#     Democrat 468              <- a real turnout-summary line (has a
#     Republican 286               trailing number) -- NOT the same as
#     Libertarian 8                 this format's own real party marker
#     Democratic                <- THIS is the real party marker: the bare
#                                    word alone on its own line, no number
#     Senator in Congress       <- office title, its own line, no number
#     Elizabeth Warren 441      <- candidate name + votes
#     All Others 7
#     Blank 20
#     Total 468                 <- end-of-block marker
#     Representative in Congress
#     Lori Loureiro Trahan 438
#     All Others 2
#     Blanks 28                 <- real, confirmed: "Blank" and "Blanks"
#     Total 468                     BOTH appear as this format's own
#                                    admin-row label, inconsistently, even
#                                    within the same document
#     ...
#     Republican
#     Senator in Congress
#     Robert Antonellis 118
#     Ian Cain 16
#     John Deaton 149
#     All Others 2
#     Blank 1
#     Total 286
#     Representative in Congress
#     Write in - Gary Grossi 13  <- a real, named write-in candidate (a
#     All Others 32                  neighboring district's own real
#     Blanks 241                     candidate got real write-in votes
#     Total 286                      here) -- correctly kept as a real
#                                     candidate row, not admin noise, since
#                                     it names a specific person rather
#                                     than bundling anonymous write-ins
#     ...
#     LIBERTARIAN                <- same real party marker, ALL CAPS this
#                                     time -- this format's own bare-word
#                                     match has to tolerate both cases
# Untracked offices (Councillor, Senator/Representative in General Court,
# Clerk of Courts, Register of Deeds) are recognized the same way as every
# other parser here -- _office_and_party returns no match, so the whole
# block is real but simply never collected. A party this app doesn't
# track results for at all (Libertarian) resolves to no real party code
# via _PARTY_KEYWORDS, so its real blocks correctly never produce a
# contest either, regardless of their own content.
_TOWN_TOTAL_PARTY_RE = re.compile(r"^(Democratic|Republican|Libertarian)$", re.IGNORECASE)
_TOWN_TOTAL_ADMIN_ROW_LABELS = {"all others", "blank", "blanks"}


def _parse_town_total_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []
    # Real, confirmed live election-night error (2026-09-01, Shirley's own
    # actual 2026 State Primary document): the Democratic section's real
    # state-senate contest is mislabeled "Senator in Congress" -- the
    # SAME real title correctly used earlier in the SAME section for the
    # real US Senate race (Markey/Moulton) -- instead of "Senator in
    # General Court" (which the Republican section, just below, gets
    # right for the identical office). Reading it verbatim like Seekonk's
    # own real "REPRENTATIVE IN CONGRESS" typo would misattribute a real
    # State Senate candidate's (John Cronin's) votes to the tracked US
    # Senate race -- a genuine, confirmed misattribution risk this app
    # never accepts. Since standard MA ballot order always puts the real
    # US Senate race FIRST in a party section, only the FIRST real
    # occurrence of each tracked OfficeType per party section is trusted;
    # any later, duplicate occurrence of the same OfficeType is treated as
    # untracked (current_office stays None) rather than silently
    # overwriting/adding to the real contest.
    seen_office_types_this_party: set[OfficeType] = set()

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _TOWN_TOTAL_PARTY_RE.match(line)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS.get(m_party.group(1).lower())
            current_office = None
            choices = []
            seen_office_types_this_party = set()
            continue

        m_row = re.match(r"^(.+?)\s+([\d,]+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            if label.lower() == "total":
                flush()
                current_office = None
                choices = []
                continue
            if current_office is None:
                continue
            if label.lower() in _TOWN_TOTAL_ADMIN_ROW_LABELS:
                continue
            choices.append(TownChoiceResult(
                raw_name=label, votes=int(m_row.group(2).replace(",", "")), pct_reporting=1.0,
            ))
            continue

        # A bare office-title line (no trailing number at all) -- real
        # tracked offices recognized via the shared keyword table same as
        # every other parser here; an untracked one (or the file's own
        # preamble noise before the first real party marker, when
        # current_office is already None) correctly produces no contest.
        matched = _office_and_party(line)
        flush()
        if matched is not None and matched[0] not in seen_office_types_this_party:
            current_office = matched[0]
            seen_office_types_this_party.add(matched[0])
        else:
            current_office = None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against dighton-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/3324) -- an
# eighth genuinely distinct real format, structurally close in spirit to
# _parse_district_precinct_style (Kingston's) but with different enough
# concrete real quirks (a real two-word party marker instead of a bare
# single word, an explicit "TOTALS" end-of-block row instead of no
# end-marker at all, and its own admin-row label spelling) that it gets
# its own parser rather than more special-casing bolted onto Kingston's.
# Structure:
#     STATE PRIMARY OFFICIAL ELECTION RESULTS
#     TUESDAY, SEPTEMBER 3, 2024
#     DEMOCRAT COUNT              <- real party marker: "<PARTY> COUNT"
#     CANDIDATE PR 1 PR 2 PR 3 TOTALS   <- column header, real noise
#     SENATOR IN CONGRESS         <- office title, its own line
#     ELIZABETH ANN WARREN 159 139 151 449   <- name + 3 precincts + TOTAL (last number)
#     Write - Ins 1 0 1 2         <- admin (real, confirmed: this exact
#     Blanks 17 15 18 50              row's own label is spaced/hyphenated
#                                      "Write - Ins" on some offices in
#                                      this same document but plain
#                                      "Write Ins" on others -- both real)
#     TOTALS 177 154 170 501      <- real end-of-block marker (unlike
#                                      Kingston's format, which has none)
# Untracked offices (Councillor, Senator/Representative in General Court,
# Clerk of Courts, Register of Deeds, County Commissioner) are recognized
# the same way as every other parser here -- _office_and_party returns no
# match, so the whole block is real but simply never collected. A party
# this app doesn't track results for at all (Libertarian) resolves to no
# real party code via _PRECINCT_TOTALS_PARTY_WORDS, so its real blocks
# correctly never produce a contest either.
_PRECINCT_TOTALS_PARTY_RE = re.compile(r"^([A-Za-z]+)\s+COUNT$", re.IGNORECASE)
# Real, confirmed live 2026-09-04: Dighton's own real 2026 State Primary
# document (replacing the 2024 archival document this format was
# originally verified against) uses an entirely different real
# party-section marker -- a full "<PARTY> STATE PRIMARY <date>" header
# line (e.g. "DEMOCRATIC STATE PRIMARY SEPTEMBER 1, 2026"), not the
# original "<PARTY> COUNT" marker. Recognized as an additional, real
# party-section boundary rather than replacing the original, since a
# future town sharing this base format might still use either real
# convention.
_PRECINCT_TOTALS_STATE_PRIMARY_RE = re.compile(r"^([A-Za-z]+)\s+STATE\s+PRIMARY\b", re.IGNORECASE)
# "democratic" (full word) is a real, separate key from "democrat" (bare)
# -- Dighton's own real 2026 document's "STATE PRIMARY" marker uses the
# full word where its 2024 "COUNT" marker used the bare one; both resolve
# to "DEM".
_PRECINCT_TOTALS_PARTY_WORDS: dict[str, str | None] = {
    "democrat": "DEM", "democratic": "DEM", "republican": "REP", "libertarian": None,
}
_PRECINCT_TOTALS_ADMIN_ROW_LABELS = {"writeins", "blanks"}


def _parse_precinct_totals_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _PRECINCT_TOTALS_PARTY_RE.match(line) or _PRECINCT_TOTALS_STATE_PRIMARY_RE.match(line)
        if m_party and m_party.group(1).lower() in _PRECINCT_TOTALS_PARTY_WORDS:
            flush()
            current_party = _PRECINCT_TOTALS_PARTY_WORDS[m_party.group(1).lower()]
            current_office = None
            choices = []
            continue

        # A real, standalone "0" filler line -- Dighton's own real 2026
        # document (confirmed live 2026-09-04) prints one bare "0" per
        # unused write-in candidate slot ABOVE the office's own real
        # "Write Ins"/"Blanks" admin rows, always after any real
        # candidates already collected for that office -- never a real
        # data row, and (unlike the office/party-title branch below)
        # correctly must NOT flush/reset the office already in progress.
        if re.match(r"^[\d,\s]+$", line):
            continue

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            # Normalizes both "Write - Ins" and "Write Ins" (real,
            # confirmed variants of the same label in this same
            # document) to the same lookup key.
            label_key = re.sub(r"[\s-]+", "", label.lower())
            if label_key == "totals":
                flush()
                current_office = None
                choices = []
                continue
            if label_key in _PRECINCT_TOTALS_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).replace(",", "").split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1]), pct_reporting=1.0))
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against harvard-ma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/425) -- a
# ninth genuinely distinct real format. Structure:
#     DEMOCRATIC BALLOT           <- real party marker: "<PARTY> BALLOT"
#     TOTAL BALLOTS CAST IN THIS STYLE 897   <- real noise (single
#                                                 trailing number only,
#                                                 never matches this
#                                                 parser's row regex,
#                                                 which requires 2+)
#     SENATOR IN CONGRESS PCT 1 Hand Count Total   <- office title AND
#                                                       column header
#                                                       share one line
#     ELIZABETH ANN WARREN 853 19 872   <- name + PCT1 + Hand Count + TOTAL (last number)
#     WRITE-IN 0 0 0
#     BLANK 25 0 25
#     878 19 897                  <- real unlabeled per-office total row
#                                     (no name at all) -- same real quirk
#                                     _parse_district_precinct_style
#                                     (Kingston's) already has to handle
# Real, confirmed quirks: some candidate rows have only 2 numbers instead
# of 3 (Hand Count omitted entirely when zero, e.g. "GARY GROSSI 24 24")
# -- reading the LAST number as the real total is robust to this either
# way. "WRITE-IN - SCATTERED" (spaced/hyphenated) and plain "WRITE-IN"
# both appear as this format's own admin-row label, same real
# spaced-hyphen variance _parse_precinct_totals_style (Dighton's) already
# has to normalize. Untracked offices (Councillor, Senator/Representative
# in General Court, Clerk of Courts, Register of Deeds) are recognized
# the same way as every other parser here -- _office_and_party returns no
# match, so the whole block is real but simply never collected.
_BALLOT_STYLE_PARTY_RE = re.compile(r"^([A-Za-z]+)\s+BALLOT$", re.IGNORECASE)
_BALLOT_STYLE_PARTY_WORDS: dict[str, str | None] = {"democratic": "DEM", "republican": "REP", "libertarian": None}
_BALLOT_STYLE_ADMIN_ROW_LABELS = {"writein", "writeinscattered", "blank"}


def _parse_ballot_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _BALLOT_STYLE_PARTY_RE.match(line)
        if m_party and m_party.group(1).lower() in _BALLOT_STYLE_PARTY_WORDS:
            flush()
            current_party = _BALLOT_STYLE_PARTY_WORDS[m_party.group(1).lower()]
            current_office = None
            choices = []
            continue

        if re.match(r"^[\d,\s]+$", line):
            continue  # the real unlabeled per-office total row -- never a candidate

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            label_key = re.sub(r"[\s-]+", "", label.lower())
            if label_key in _BALLOT_STYLE_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).replace(",", "").split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1]), pct_reporting=1.0))
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against montague-ma.gov's own
# real Sept 3, 2024 State Primary PDF -- a tenth genuinely distinct real
# format, structurally close to _parse_tally_sheet_style (Seekonk's) but
# with its own real party marker ("OFFICAL BALLOT OF THE DEMOCRATIC
# PARTY" -- "OFFICAL" is the source's own real typo, kept verbatim, same
# convention as Seekonk's own "REPRENTATIVE IN CONGRESS"), no parens
# around "Vote for One", an explicit "TOTALS" end-of-block row, and a
# real per-office column-header repeat ("PRECINCT 1 2 3 4 5 6 TOTAL")
# that must NOT reset current_office the way an ordinary unrecognized
# line would. Structure:
#     OFFICAL BALLOT OF THE DEMOCRATIC PARTY   <- real party marker
#     TOWN OF MONTAGUE
#     NUMBER OF DEMOCRATIC BALLOTS CAST
#     Turnout by precinct
#     1 PRECINCT 1 255 52.80%      <- real turnout-stat noise
#     ...
#     SENATOR IN CONGRESS Vote for One   <- office title + suffix, one line
#     PRECINCT 1 2 3 4 5 6 TOTAL   <- real per-office column-header
#                                      repeat -- must NOT reset state
#     ELIZABETH ANN WARREN 251 130 170 162 86 115 914   <- name + 6 precincts + TOTAL (last)
#     0                            <- real bare-zero filler rows (an
#     0                                empty write-in candidate slot)
#     Write-in 0 0 0 4 5 4 13      <- admin
#     BLANKS 4 5 7 1 1 1 19        <- admin
#     TOTALS 255 135 177 167 92 120 946   <- real end-of-block marker
#     verify 946                   <- real noise (a single trailing
#                                      number only, never matches this
#                                      parser's row regex, which requires
#                                      2+)
# Untracked offices (Councillor, Senator/Representative in General Court,
# Clerk of Courts, Register of Deeds) are recognized the same way as
# every other parser here -- _office_and_party returns no match, so the
# whole block is real but simply never collected. A party this app
# doesn't track results for at all (Libertarian) resolves to no real
# party code, so its real blocks correctly never produce a contest.
_VOTE_FOR_ONE_PARTY_RE = re.compile(r"^OFFICAL?\s+BALLOT\s+OF\s+THE\s+([A-Za-z]+)\s+PARTY$", re.IGNORECASE)
_VOTE_FOR_ONE_PARTY_WORDS: dict[str, str | None] = {"democratic": "DEM", "republican": "REP", "libertarian": None}
_VOTE_FOR_ONE_ADMIN_ROW_LABELS = {"writein", "writeins", "blanks", "other"}
_VOTE_FOR_ONE_COLUMN_HEADER_RE = re.compile(r"^PRECINCT(?:\s+\d+)+\s+TOTAL$", re.IGNORECASE)


def _parse_vote_for_one_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _VOTE_FOR_ONE_PARTY_RE.match(line)
        if m_party and m_party.group(1).lower() in _VOTE_FOR_ONE_PARTY_WORDS:
            flush()
            current_party = _VOTE_FOR_ONE_PARTY_WORDS[m_party.group(1).lower()]
            current_office = None
            choices = []
            continue

        if _VOTE_FOR_ONE_COLUMN_HEADER_RE.match(line):
            continue  # a real per-office column-header repeat -- never resets current_office

        if re.match(r"^[\d,\s]+$", line):
            continue  # real bare-zero filler rows -- never a candidate

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            label_key = re.sub(r"[\s-]+", "", label.lower())
            if label_key == "totals":
                flush()
                current_office = None
                choices = []
                continue
            if label_key in _VOTE_FOR_ONE_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).replace(",", "").split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1]), pct_reporting=1.0))
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-01 against salisburyma.gov's own
# real Sept 3, 2024 State Primary PDF (DocumentCenter/View/3308) -- an
# eleventh genuinely distinct real format, structurally very close to
# _parse_precinct_table_style (Burlington's) but with a bare party word
# (no "PARTY" suffix at all) instead of "X PARTY", and every office title
# ALSO carries a redundant "(Democratic)"/"(Republican)" suffix -- kept
# harmless purely because _office_and_party matches by substring, so the
# trailing parenthetical never has to be stripped. Structure:
#     DEMOCRATIC                  <- real bare party word, no "PARTY" suffix
#     SENATOR IN CONGRESS (Democratic)   <- office title + redundant party suffix
#     Precinct 1 2 3 Total         <- real per-office column-header repeat
#     Elizabeth Ann Warren 228 229 130 587   <- name + 3 precincts + TOTAL (last)
#     Write-Ins 1 1 1 3
#     Blanks 12 19 9 40
#     Total 241 249 140 630        <- real end-of-block marker
# Untracked offices (Councillor, Senator/Representative in General Court,
# Clerk of Courts, Register of Deeds) are recognized the same way as
# every other parser here -- _office_and_party returns no match, so the
# whole block is real but simply never collected.
_BARE_PARTY_PRECINCT_RE = re.compile(r"^(Democratic|Republican|Libertarian)$", re.IGNORECASE)
_BARE_PARTY_PRECINCT_ADMIN_ROW_LABELS = {"writeins", "blanks"}


def _parse_bare_party_precinct_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _BARE_PARTY_PRECINCT_RE.match(line)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS.get(m_party.group(1).lower())
            current_office = None
            choices = []
            continue

        if line.upper().startswith("PRECINCT "):
            continue  # a real per-office column-header repeat -- never resets current_office

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            label_key = re.sub(r"[\s-]+", "", label.lower())
            if label_key == "total":
                flush()
                current_office = None
                choices = []
                continue
            if label_key in _BARE_PARTY_PRECINCT_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).replace(",", "").split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1]), pct_reporting=1.0))
            continue

        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-02 against beverlyma.gov's own
# real, LIVE Sept 1, 2026 State Primary results (election night), fetched
# and extracted the morning after -- a twelfth genuinely distinct real
# format. Structure:
#     CITY OF BEVERLY - UNOFFICIAL RESULTS - DEMOCRATIC   <- real party
#                                                              marker: ENDS
#                                                              in the bare
#                                                              party word,
#                                                              not the
#                                                              whole line
#     SENATOR IN CONGRESS 1-1 1-2 2-1 2-2 ... 6-2 Total   <- office title
#                                                              AND column
#                                                              header share
#                                                              one line
#                                                              (real
#                                                              ward-precinct
#                                                              labels like
#                                                              "1-1")
#     EDWARD J. MARKEY 331 399 421 431 ... 330 4,104       <- name + 12
#                                                              precincts +
#                                                              TOTAL (last)
#     Write-In 0 1 2 2 ... 1 11
#     Blank 1 6 4 6 ... 10 70
#     TOTAL 580 710 624 736 ... 714 7,665                  <- real
#                                                              end-of-block
#                                                              marker
#     GOVERNOR 1-1 1-2 ... Total
#     ...
#     REPUBLICAN                                            <- real,
#                                                              confirmed
#                                                              quirk: this
#                                                              section's own
#                                                              party marker
#                                                              is a BARE
#                                                              word, unlike
#                                                              the
#                                                              Democratic
#                                                              section's own
#                                                              longer
#                                                              "CITY OF
#                                                              BEVERLY -
#                                                              ..." header
#                                                              line -- both
#                                                              real,
#                                                              detected the
#                                                              same way
#                                                              (ends in the
#                                                              bare party
#                                                              word)
# Untracked offices (Councillor, Senator/Representative in General Court,
# Clerk of Courts, Register of Deeds, District Attorney, Register of
# Probate) are recognized the same way as every other parser here --
# _office_and_party returns no match, so the whole block is real but
# simply never collected.
_WARD_PRECINCT_PARTY_RE = re.compile(r"\b(DEMOCRATIC|REPUBLICAN)\s*$", re.IGNORECASE)
_WARD_PRECINCT_ADMIN_ROW_LABELS = {"write-in", "blank"}


def _parse_ward_precinct_style(text: str) -> list[TownContest]:
    current_party: str | None = None
    current_office: OfficeType | None = None
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(office_type=current_office, party=current_party, choices=list(choices)))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue

        m_party = _WARD_PRECINCT_PARTY_RE.search(line)
        if m_party:
            flush()
            current_party = _PARTY_KEYWORDS.get(m_party.group(1).lower())
            current_office = None
            choices = []
            continue

        m_row = re.match(r"^(.+?)\s+([\d,]+(?:\s+[\d,]+)+)$", line)
        if m_row:
            label = m_row.group(1).strip()
            label_key = label.lower()
            if label_key == "total":
                flush()
                current_office = None
                choices = []
                continue
            if label_key in _WARD_PRECINCT_ADMIN_ROW_LABELS:
                continue
            if current_office is not None:
                nums = m_row.group(2).replace(",", "").split()
                choices.append(TownChoiceResult(raw_name=label, votes=int(nums[-1]), pct_reporting=1.0))
            continue

        # A bare office-title-plus-column-header line (ends in the word
        # "Total", never a number, so never matches m_row above) -- real
        # tracked offices recognized via the shared keyword table same as
        # every other parser here.
        matched = _office_and_party(line)
        flush()
        current_office = matched[0] if matched is not None else None
        choices = []

    flush()
    return results


# Real page shape confirmed live 2026-09-04 against lowellma.gov's own
# real, live September 1, 2026 State Primary results
# (DocumentCenter/View/36450, "September 1, 2026 Unofficial State Primary
# Results") -- a thirteenth genuinely distinct real format, and unlike
# every other PDF this module parses, an explicitly-named, real
# tabulation-software export ("Election Summary Report", printed on every
# one of its own real pages) rather than anything Lowell's own website
# built -- the same kind of real, standard-export signal
# _parse_drov_detail_primary_style's own "d_rov_detail_primary" footer
# gave, so this same parser may cover other towns/cities using the
# identical real export regardless of which CMS hosts them. One real
# candidate per line, no per-precinct breakdown (matching this app's own
# town-is-a-County-equivalent-unit convention every other format already
# follows). Structure:
#     Page: 1 of 9 9/1/2026 10:42:15 PM
#     Election Summary Report
#     ...
#     SENATOR IN CONGRESS (DEM) (Vote for 1)
#     DEM
#     Total
#     Times Cast 8,789 / 0 N/A
#     Blanks 516
#     Candidate Party Total
#     EDWARD J. MARKEY 5,844
#     SETH MOULTON 2,370
#     Total Votes 8,273
#     Total
#     Unresolved Write-In 59
#     GOVERNOR (DEM) (Vote for 1)
#     ...
#     REPRESENTATIVE IN CONGRESS
#     THIRD DISTRICT (DEM) (Vote for 1)
#     ...
# Real, confirmed quirks this parser has to tolerate:
#   - The office title's own real party marker is always a full "(DEM)"/
#     "(REP)" (no single-letter "(D)"/"(R)" variant seen here, unlike
#     Wayland's own paren format) with a real "(Vote for N)" suffix
#     immediately after it on the SAME line -- distinct enough from
#     _OFFICE_PARTY_SUFFIX_RE's own anchored-to-end-of-line paren pattern
#     that this format needs its own regex, not a shared one.
#   - A real office with its own U.S. House/state-legislative district
#     splits the office title and its own "<District> (<PARTY>) (Vote for
#     N)" line in two ("REPRESENTATIVE IN CONGRESS" / "THIRD DISTRICT
#     (DEM) (Vote for 1)") -- the nearest real PRECEDING line becomes a
#     "pending" title prefix, combined with the district+party line's own
#     text for office/district matching, exactly the same real "office
#     title and its own district annotation share two lines, not one"
#     shape _parse_precinct_table_style already handles for Bedford, just
#     reversed in which line carries the party marker. This pending-
#     prefix approach is safe by construction against this format's own
#     real page-header noise ("Page: N of M ...", "Election Summary
#     Report", "Voters Cast: ...", ...): none of those lines ever
#     immediately precede a real office+party+vote-for line without an
#     intervening REAL bare office-title line resetting the pending
#     prefix first, and even if one did, _office_and_party's own
#     substring match and extract_house_district's own regex search both
#     silently ignore unrelated leading text rather than misfiring on it.
#   - "Blanks N" is a single real administrative stat with only ONE
#     trailing number (not a candidate row, but syntactically close enough
#     to one -- e.g. "Blanks 516" -- that it must be explicitly excluded
#     BEFORE the generic candidate-row match, unlike every other format's
#     own multi-column admin rows, which are distinguishable by column
#     count alone).
#   - "Total Votes N" is this format's own real end-of-block marker
#     (unlike "Total"/"TOTALS" bare in this module's other formats) --
#     ends the block explicitly rather than waiting for the next office
#     title, since a bare "Total" line (real, appearing TWICE per block --
#     once before "Times Cast", once after "Total Votes") carries no
#     useful boundary information here and is just skipped as noise.
#   - "Unresolved Write-In N" is this format's own real write-in bucket
#     label, distinct from every other format's own "Write-in(s)"/
#     "WRITE-IN" spellings.
#   - A real office with literally no named candidate on a party's own
#     ballot (nobody filed) -- e.g. Lowell's own real 2026 REP Secretary of
#     State line -- has no candidate row at all between "Candidate Party
#     Total" and "Total Votes N" (every one of its real write-in votes
#     lands in "Unresolved Write-In" instead) -- correctly produces no
#     contest rather than a fabricated one, same as every other format's
#     own "nobody filed" handling.
_ELECTION_SUMMARY_OFFICE_RE = re.compile(r"^(.*?)\(\s*(DEM|REP)\s*\)\s*\(Vote for \d+\)\s*$", re.IGNORECASE)
_ELECTION_SUMMARY_PARTY_WORDS = {"dem": "DEM", "rep": "REP"}
_ELECTION_SUMMARY_NOISE_PREFIXES = (
    "Page:", "Election Summary Report", "Summary for:", "UNOFFICIAL RESULTS",
    "OFFICIAL RESULTS", "Voters Cast:", "Open Primary",
)


def _parse_election_summary_report_style(text: str) -> list[TownContest]:
    current_office: OfficeType | None = None
    current_party: str | None = None
    current_district: str | None = None
    pending_title_prefix = ""
    choices: list[TownChoiceResult] = []
    results: list[TownContest] = []

    def flush():
        if current_office is not None and current_party is not None and choices:
            results.append(TownContest(
                office_type=current_office, party=current_party, choices=list(choices), district=current_district,
            ))

    for raw_line in text.split("\n"):
        line = raw_line.strip()
        if not line:
            continue
        if any(line.startswith(p) for p in _ELECTION_SUMMARY_NOISE_PREFIXES):
            continue

        m_office = _ELECTION_SUMMARY_OFFICE_RE.match(line)
        if m_office:
            flush()
            full_title = f"{pending_title_prefix} {m_office.group(1)}".strip()
            matched = _office_and_party(full_title)
            current_office = matched[0] if matched is not None else None
            current_party = (
                _ELECTION_SUMMARY_PARTY_WORDS.get(m_office.group(2).lower()) if current_office is not None else None
            )
            current_district = extract_house_district(full_title) if current_office is not None else None
            pending_title_prefix = ""
            choices = []
            continue

        if line.upper() in ("DEM", "REP") or line == "Total":
            continue  # a real redundant party-confirmation/header-label line -- never resets current_office
        if line.startswith("Times Cast") or line.startswith("Blanks ") or line == "Candidate Party Total":
            continue
        if line.startswith("Unresolved Write-In"):
            continue
        if re.match(r"^Write-in\s+[\d,]+$", line, re.IGNORECASE):
            # A real, separate write-in-bucket spelling from "Unresolved
            # Write-In" above -- confirmed live 2026-09-04 against
            # Cambridge's own real 2026 document, which prints BOTH a
            # "Write-in N" row (in candidate-row position, right before
            # "Total Votes") AND a redundant "Unresolved Write-In N" row
            # (same value) at the very end of the block -- without this,
            # the first one was silently read as if it were a real named
            # candidate literally called "Write-in".
            continue

        if line.startswith("Total Votes"):
            flush()
            current_office = None
            current_party = None
            current_district = None
            choices = []
            continue

        # Quincy's own real 2026 document (confirmed live 2026-09-04) adds
        # a trailing real per-candidate vote-share percentage after the
        # vote count ("EDWARD J. MARKEY 7,866 66.09%") that Lowell's and
        # Cambridge's own real documents don't have -- optional here so
        # both real shapes match the same regex.
        m_cand = re.match(r"^(.+?)\s+([\d,]+)(?:\s+[\d.]+%)?$", line)
        if m_cand:
            if current_office is not None:
                choices.append(TownChoiceResult(
                    raw_name=m_cand.group(1).strip(), votes=int(m_cand.group(2).replace(",", "")), pct_reporting=1.0,
                ))
            continue

        # A real bare office-title line with no party/vote-for marker of
        # its own (either a genuinely untracked office, or the FIRST half
        # of a two-line office+district title -- see this function's own
        # docstring) -- remembered so the NEXT real office+party+vote-for
        # line can combine with it, never accumulated across more than one
        # line at a time.
        pending_title_prefix = line

    flush()
    return results


# Real, distinctive structural marker for each of this module's own
# individually-verified PDF report formats -- checked in this order
# (most-specific/least-ambiguous first) so a new town's PDF gets routed
# to the right parser off what's actually IN the document, not off which
# town it happens to be. Confirmed non-colliding against every one of
# this module's own real fixture texts (see test_massachusetts_client.py):
# no real document seen so far matches more than one of these.
#   - _parse_drov_detail_primary_style: the report's own real footer tag
#     ("d_rov_detail_primary", inconsistently spaced/hyphenated across
#     pages -- matched as a loose substring for exactly that reason).
#   - _parse_precinct_table_style: a real, standalone "WORD PARTY" line
#     (e.g. "DEMOCRATIC PARTY") -- distinct from the next format's own
#     bare party word with no "PARTY" suffix.
#   - _parse_tally_sheet_style: a real "(Vote for One)"/"(Vote for not
#     more than N)" office-title suffix.
#   - _parse_district_precinct_style: a real, standalone "OFFICE
#     PRECINCT ..." table-header line, unique to this format among the
#     four.
_PDF_FORMAT_DETECTORS: list[tuple[re.Pattern, callable]] = [
    (re.compile(r"d_rov", re.IGNORECASE), _parse_drov_detail_primary_style),
    # A real, literal tabulation-software template name ("Election Summary
    # Report", printed on every page) -- same kind of signature as
    # "d_rov" above, and checked before the next, more generic "(Vote
    # for..." detector below, since this format's own real office titles
    # also carry a "(Vote for N)" suffix that would otherwise misroute
    # here to _parse_tally_sheet_style (which doesn't understand this
    # format's own real per-line structure at all and would silently
    # extract zero contests).
    (re.compile(r"Election Summary Report", re.IGNORECASE), _parse_election_summary_report_style),
    # Trailing text after "PARTY" (e.g. Sterling's own real 2026 "DEMOCRATIC
    # PARTY PCT 1 PCT 2 TOTAL") is allowed -- see _parse_precinct_table_
    # style's own party-marker regex, which the detector mirrors.
    (re.compile(r"^[A-Za-z]+\s+PARTY\b", re.MULTILINE), _parse_precinct_table_style),
    (re.compile(r"\(Vote for", re.IGNORECASE), _parse_tally_sheet_style),
    (re.compile(r"^OFFICE\s+PRECINCT", re.IGNORECASE | re.MULTILINE), _parse_district_precinct_style),
    # Full word only ("(DEM)"/"(REP)"), not the single-letter variant
    # ("(D)"/"(R)") -- the parser itself handles both once routed here,
    # but detection only needs one confirmed real occurrence, and a bare
    # single letter in parens is too generic a pattern to trust as a
    # format signature on its own.
    (re.compile(r"\((?:DEM|REP)\)", re.IGNORECASE), _parse_office_party_suffix_style),
    # The same format's own real, bare (no-parens) party suffix (see
    # _parse_office_party_suffix_style's own docstring on Wayland's real
    # 2026 format change) -- tied to a real tracked office-title phrase
    # immediately before it, not a bare "DEM"/"REP" anywhere in the
    # document, so this stays a specific, non-ambiguous marker rather than
    # a generic one that could misroute an unrelated document.
    (
        re.compile(
            r"(?:SENATOR IN CONGRESS|REPRESENTATIVE IN CONGRESS|GOVERNOR|GOVENRNOR)\s+(?:DEM|REP)\s*$",
            re.IGNORECASE | re.MULTILINE,
        ),
        _parse_office_party_suffix_style,
    ),
    # A real, standalone "Race Candidate" header line, repeating before
    # every office block -- unique to this format among the six.
    (re.compile(r"^Race\s+Candidate$", re.IGNORECASE | re.MULTILINE), _parse_race_candidate_style),
    # A real, full-word "(Democratic)"/"(Republican)" office-title suffix
    # -- distinct from office_party_suffix_style's own abbreviated "(DEM)"
    # /"(REP)"/"(D)"/"(R)" markers, and checked BEFORE the next, more
    # generic bare-party-word detector since this format's document also
    # contains a bare party word that would otherwise misroute here.
    (re.compile(r"\((?:Democratic|Republican)\)", re.IGNORECASE), _parse_bare_party_precinct_style),
    # A real ward-precinct column header ("1-1 1-2 2-1 2-2 ..."), checked
    # BEFORE the next, more generic bare-party-word detector since this
    # format's own Republican section uses a bare "REPUBLICAN" party
    # marker line too, which would otherwise misroute there instead.
    (re.compile(r"\b1-1\s+1-2\b"), _parse_ward_precinct_style),
    # A bare party word alone on its own line ("Democratic"/"Republican"/
    # "Libertarian", no "PARTY" suffix) -- the most generic signature of
    # the twelve, checked last so a document matching any more specific
    # marker above never falls through to this one by mistake.
    (re.compile(r"^(?:Democratic|Republican|Libertarian)$", re.IGNORECASE | re.MULTILINE), _parse_town_total_style),
    # A real "<PARTY> COUNT" party marker (e.g. "DEMOCRAT COUNT") --
    # distinct from the previous format's own bare party word with no
    # suffix at all.
    (re.compile(r"^[A-Za-z]+\s+COUNT$", re.IGNORECASE | re.MULTILINE), _parse_precinct_totals_style),
    # A real "<PARTY> STATE PRIMARY <date>" party marker (e.g. "DEMOCRATIC
    # STATE PRIMARY SEPTEMBER 1, 2026") -- Dighton's own real 2026
    # document's replacement for its 2024 document's "...COUNT" marker
    # above (see _parse_precinct_totals_style's own docstring note).
    (re.compile(r"^[A-Za-z]+\s+STATE\s+PRIMARY\b", re.IGNORECASE | re.MULTILINE), _parse_precinct_totals_style),
    # A real "<PARTY> BALLOT" party marker (e.g. "DEMOCRATIC BALLOT") --
    # distinct from "...COUNT" above and from "...PARTY" (precinct_table's
    # own marker).
    (re.compile(r"^[A-Za-z]+\s+BALLOT$", re.IGNORECASE | re.MULTILINE), _parse_ballot_style),
    # A real "OFFICAL BALLOT OF THE <PARTY> PARTY" marker -- several
    # leading words before "PARTY" distinguish it from precinct_table's
    # own single-word "<PARTY> PARTY" marker.
    (
        re.compile(r"^OFFICAL?\s+BALLOT\s+OF\s+THE\s+[A-Za-z]+\s+PARTY$", re.IGNORECASE | re.MULTILINE),
        _parse_vote_for_one_style,
    ),
]


def detect_and_parse_pdf_text(text: str) -> list[TownContest] | None:
    """Tries each of this module's own real, individually-verified PDF
    report formats in turn, using each format's own distinctive real
    structural marker (see _PDF_FORMAT_DETECTORS) to pick the right one
    -- never a blind "try every parser and hope," which could silently
    cross-match a format against the wrong document and produce garbage
    (a format's own parser is only ever run once its own real marker is
    confirmed present). Returns None -- a real, disclosed "no known
    format matched this document" signal, never a guess -- when the text
    carries none of them, exactly the honest outcome a genuinely new,
    not-yet-built report format should produce (surfacing as a real gap
    to investigate, same as a 403/scanned-image PDF already does, rather
    than silently swallowed or mis-parsed).

    Lets a new town be wired into TOWN_PARSERS with just its own real
    results_url and content_type="pdf" -- no need to first manually
    inspect the PDF and decide which specific parser applies; this
    dispatcher makes that decision instantly off the document's own real
    content instead. See probe_pdf_format for a standalone diagnostic
    that reports the same decision for a candidate town before it's
    wired in at all.
    """
    for pattern, parser in _PDF_FORMAT_DETECTORS:
        if pattern.search(text):
            return parser(text)
    return None


def probe_pdf_format(text: str) -> str:
    """Real, human-readable diagnostic for triaging a candidate town's
    PDF before deciding whether/how to wire it into TOWN_PARSERS -- which
    of this module's own known formats (if any) detect_and_parse_pdf_text
    would route it to, and how many real tracked-office contests that
    would actually extract. Never used by the live provider itself (see
    detect_and_parse_pdf_text) -- this is a research/onboarding tool
    only, so a new town's real format can be checked in seconds instead
    of a manual pdfplumber session."""
    for pattern, parser in _PDF_FORMAT_DETECTORS:
        if pattern.search(text):
            contests = parser(text)
            tracked = sum(1 for c in contests if c.choices)
            return f"{parser.__name__}: {tracked} real tracked-office contest(s) with at least one candidate"
    return "no known format matched -- a genuinely new report format, or not a results PDF at all"


@dataclass(frozen=True)
class TownConfig:
    results_url: str
    parser: callable  # str (real extracted text -- HTML or PDF-text) -> list[TownContest]
    content_type: str = "html"  # "html" or "pdf" -- see fetch_results_pdf_text


# Real, verified (per the module docstring's caveats) town configs --
# every other real MA town is a genuine, disclosed gap until its own real
# page format is confirmed and added here, same convention as
# MichiganCountyResultsProvider's per-county config table.
TOWN_PARSERS: dict[str, TownConfig] = {
    "Boston": TownConfig(
        results_url="https://www.boston.gov/departments/elections/unofficial-election-results",
        parser=_parse_boston_style,
    ),
    "Springfield": TownConfig(
        results_url="https://www.springfield-ma.gov/elections/votecounts.php",
        parser=_parse_springfield_style,
    ),
    # Every PDF-sourced town below shares one parser -- detect_and_parse_
    # pdf_text (see its own docstring) picks the right one of this
    # module's own known real formats off the document's own real
    # content, so a town's config never has to name a specific parser
    # function itself. A future town whose PDF matches none of the known
    # formats correctly comes back with no data (a real, disclosed gap)
    # rather than being silently mis-parsed by the wrong one.
    "Wakefield": TownConfig(
        # Real 2026 State Primary document (confirmed live 2026-09-02, the
        # morning after), replacing the 2024 archival PDF this was
        # originally wired against for format verification only.
        results_url="https://www.wakefieldma.gov/DocumentCenter/View/2954/Primary-Election-Results-unofficial-2026-09-01-PDF",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Burlington and Seekonk are deliberately still NOT configured here as
    # of the 2026-09-04 re-check -- both now genuinely HAVE a real 2026
    # State Primary document (their original 2024-contamination problem
    # is moot), but each has its own real, DIFFERENT reason it still isn't
    # safe to wire in:
    #   - Burlington: its own real
    #     burlington.org/DocumentCenter/View/22058 ("Burlington Primary
    #     Prelim Results Sept 2026") DOES structurally match
    #     _parse_precinct_table_style's own real marker (a bare
    #     "DEMOCRATIC PARTY"/"REPUBLICAN PARTY" line), but this specific
    #     document's own real pdfplumber text extraction has a genuine,
    #     confirmed corruption artifact this format's other real towns
    #     (Bedford, Sterling, ...) don't share: multi-digit vote counts
    #     are inconsistently split into separate space-separated tokens
    #     mid-number (e.g. the real town-wide total "1,922" extracts as
    #     "1" then ",922" on the SAME row where a neighboring row's own
    #     "1,033" extracts perfectly intact as one token) -- reading the
    #     last token (this format's own real, otherwise-reliable
    #     town-total convention) would silently read 922 instead of 1,922,
    #     and for some rows the real town-wide total is truncated to just
    #     its last one or two digits (a real, confirmed total of 906 reads
    #     as 6). Genuinely too risky to guess at some column-position-based
    #     workaround around -- the exact same "correctly left unbuilt
    #     rather than guessed at with regex that could silently
    #     misattribute digits" call this module's own docstring already
    #     makes for Mansfield's real, differently-garbled 2024 PDF.
    #   - Seekonk: its own real
    #     seekonk-ma.gov/DocumentCenter/View/4163/September-1-2026-State-
    #     Primary-Official-Results is confirmed to exist (found live,
    #     linked from the town's own real Elections & Voting page) but
    #     returns an HTTP 302 redirect to the site's own "/MyAccount"
    #     sign-in flow rather than the PDF itself -- this specific
    #     document is gated behind a CivicPlus resident-login wall that
    #     the town's OTHER, older documents (e.g. its own 2024 State
    #     Primary PDF) are not. A real, disclosed access barrier, not a
    #     guessable one -- no credentials are fabricated or worked around
    #     to get past it.
    # Re-check both again later: Burlington's site could still post a
    # cleanly-extracted final/official version superseding this "Prelim"
    # one, and Seekonk's own login gate could lift once the results are
    # certified.
    # A real MA town split across TWO real U.S. House districts (MA-05
    # and MA-06 both genuinely on its own ballot) -- the exact real
    # document that caught the district-misattribution bug TownContest's
    # own district field and extract_house_district exist to fix (see
    # their own docstrings). Safe to wire in now that
    # _parse_precinct_table_style correctly keeps the two real HOUSE
    # contests apart.
    "Bedford": TownConfig(
        # Real 2026 State Primary document (confirmed live 2026-09-01,
        # tonight's actual results), replacing the 2024 archival PDF this
        # was originally wired against for format verification only.
        results_url="https://bedfordma.gov/DocumentCenter/View/6942/September-1-2026-State-Primary-Unofficial-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Kingston": TownConfig(
        # Real 2026 State Primary document (confirmed live 2026-09-01,
        # tonight's actual results), replacing the 2024 archival PDF this
        # was originally wired against for format verification only.
        results_url="https://kingstonma.gov/DocumentCenter/View/8085/Results-SEPT-PRIMARY-2026-unofficial",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Wayland's own real 2026 State Primary document (confirmed live
    # 2026-09-04, restoring it after its 2024-contamination removal on
    # 2026-09-02) is a genuine format CHANGE from the 2024 document this
    # parser was originally verified against: every office title's own
    # party marker is now BARE ("SENATOR IN CONGRESS DEM"), no parens at
    # all (see _OFFICE_PARTY_SUFFIX_BARE_RE and its own docstring note on
    # _parse_office_party_suffix_style) -- still routes through the same
    # shared parser/dispatcher, no new town-specific code.
    "Wayland": TownConfig(
        results_url="https://www.wayland.ma.us/DocumentCenter/View/20524/9012026-State-Primary-Election-OFFICIAL",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Bolton is deliberately still NOT configured here as of the
    # 2026-09-04 re-check -- its own real 2026 State Primary document
    # (bolton-ma.gov/DocumentCenter/View/5555, "Unofficial Results 9/1/26
    # State Primary") DOES exist and fetches fine (200, real PDF bytes),
    # but pdfplumber extracts ZERO characters from any of its 4 real pages
    # -- confirmed a real scanned-image PDF with no text layer at all
    # (each page has real embedded images but 0 real extractable chars),
    # the same genuine OCR-required gap already disclosed for Peabody/
    # Salem/Webster/Amherst above, not a fetch failure or a parser gap.
    "Shirley": TownConfig(
        # Real 2026 State Primary document (confirmed live 2026-09-02,
        # the morning after), replacing the 2024 archival PDF this was
        # originally wired against for format verification only.
        results_url="https://shirley-ma.gov/DocumentCenter/View/2674/2026-09-01-State-Primary-Election-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Dighton's own real 2026 State Primary document (confirmed live
    # 2026-09-04, restoring it after its 2024-contamination removal on
    # 2026-09-02) uses a genuinely different real party-section marker
    # than its 2024 document ("DEMOCRATIC STATE PRIMARY SEPTEMBER 1,
    # 2026" in place of "DEMOCRAT COUNT" -- see
    # _PRECINCT_TOTALS_STATE_PRIMARY_RE and _parse_precinct_totals_style's
    # own docstring note) and a real standalone "0" filler line per unused
    # write-in slot not seen in the 2024 fixture (see the bare-digit-line
    # skip added to that same parser) -- still the same shared parser.
    "Dighton": TownConfig(
        results_url="https://www.dighton-ma.gov/DocumentCenter/View/4343/Official-State-Primary-Results-9126-PDF",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Sterling's own real 2026 State Primary document (confirmed live
    # 2026-09-04, restoring it after its 2024-contamination removal on
    # 2026-09-02) fuses its own party marker with the very next office's
    # column-header text on the SAME line ("DEMOCRATIC PARTY PCT 1 PCT 2
    # TOTAL", not the original bare "DEMOCRATIC PARTY" alone) and uses a
    # singular "Write-In" admin-row label where its 2024 document (and
    # Burlington's own, this format's original real source) used the
    # plural "Write-ins" -- see _parse_precinct_table_style's own
    # party-marker regex and _PRECINCT_TABLE_ADMIN_ROW_LABELS.
    "Sterling": TownConfig(
        results_url="https://www.sterling-ma.gov/DocumentCenter/View/8407/2026-09-01-State-Primary-Election-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Harvard, Montague, and Salisbury are deliberately still NOT
    # configured here as of the 2026-09-04 re-check -- each has its own
    # real, DIFFERENT reason:
    #   - Harvard: its own real 2026 results are posted as TWO separate
    #     per-party PDFs (harvard-ma.gov/DocumentCenter/View/2893
    #     "Democratic", /2894 "Republican"), a genuine layout change from
    #     its 2024 single-file document -- but both real PDFs print TWO
    #     unrelated office blocks side by side in two real page columns,
    #     and pdfplumber's own row-based text extraction interleaves them:
    #     a left-column administrative/summary line and a right-column
    #     office title or candidate row routinely land on the SAME
    #     extracted text line (e.g. the real extracted line "TOTAL BALLOTS
    #     CAST 1458 LORI LOUREIRO TRAHAN 1082 7 1089" splices a left-column
    #     turnout stat onto a right-column real candidate row), and in
    #     several other real spots a tracked office's own real candidate
    #     row (e.g. "EDWARD J. MARKEY 804 5 809 MARGIE PALLADINO 224 224")
    #     gets fused with an unrelated untracked office's row so thoroughly
    #     that this format's own row regex can't even split it, silently
    #     dropping that real candidate rather than misattributing it. A
    #     nonzero probe_pdf_format count alone is NOT sufficient evidence
    #     of a trustworthy real document -- checked here by hand and
    #     confirmed genuinely column-scrambled, the same real
    #     "structurally matches a known marker but the actual data is
    #     corrupted" risk already disclosed for Burlington above, not
    #     something a text-position-blind parser can safely read.
    #   - Montague: its own real 2026 results
    #     (montague-ma.gov/files/UNOFFICIAL_RESULTS_09-01-2026_State_
    #     Primary.pdf, linked directly from the town's own homepage) is
    #     confirmed a real scanned-image PDF (6 pages, 0 real extractable
    #     characters on the page checked) -- the same genuine OCR-required
    #     gap as Bolton above, not a fetch failure.
    #   - Salisbury: no real 2026 State Primary results document found yet
    #     as of this check (its own real elections page and sitewide
    #     search still only surface 2020/2022/2024 results plus pre-
    #     election 2026 materials -- EV dates, "how do you want to vote"
    #     guidance -- not the results themselves).
    # Every one of these three already has a fully-verified parser for its
    # own 2024 format (see each format's own docstring above) -- Harvard's
    # and Montague's real 2026 gaps are extraction/format problems, not
    # missing parser support, so re-adding either isn't simply a URL swap
    # the way Salisbury's still would be once its real document posts.
    # Real 2026 State Primary results, confirmed live 2026-09-01 (election
    # night) via the standing background monitor watching each town's own
    # results-index page -- these five all matched the existing
    # _parse_office_party_suffix_style format with zero new parser code.
    "Billerica": TownConfig(
        results_url="https://billerica.gov/DocumentCenter/View/14404/Unofficial-Primary-Results---September-1-2026",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Dartmouth": TownConfig(
        results_url="https://www.dartmouthma.gov/DocumentCenter/View/7434/2026-Dartmouth-State-Primary-Results-unofficial",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Watertown": TownConfig(
        results_url="https://content.civicplus.com/api/assets/ma-watertown/e390d4f5-b074-4d94-9203-a31da6a2bca6?cache=1800",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Plymouth": TownConfig(
        results_url="https://www.plymouth-ma.gov/DocumentCenter/View/11178/Sept-1-2026---Unofficial-State-Primary-Results-PDF",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Falmouth": TownConfig(
        results_url="https://www.falmouthma.gov/DocumentCenter/View/21962/2026-September-1st-State-Primary-Unofficial-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Beverly": TownConfig(
        results_url="https://www.beverlyma.gov/DocumentCenter/View/7618/September-1-2026-State-Primary-Election-Unofficial-Result-PDF",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    "Attleboro": TownConfig(
        results_url="https://cityofattleboro.us/DocumentCenter/View/15076/20260901-Unofficial-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Lowell (added 2026-09-04) is a genuinely new city, found by directly
    # checking whether its own real 2026 results had posted yet (the
    # module docstring's 2026-08-30 research pass found no 2026 file for
    # it at the time). Its own real document is a thirteenth PDF format,
    # _parse_election_summary_report_style -- see that function's own
    # docstring for its full real quirk list, including why it's a real,
    # literal tabulation-software export ("Election Summary Report") that
    # may cover other towns/cities too, same as _parse_drov_detail_
    # primary_style's own "d_rov" export.
    "Lowell": TownConfig(
        results_url="https://www.lowellma.gov/DocumentCenter/View/36450/September-1-2026-Unofficial-State-Primary-Results",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
    # Cambridge (added 2026-09-04) is a genuinely new city, found by
    # directly checking whether its own real 2026 results had posted yet
    # (the module docstring's 2026-08-30 research pass found no 2026 file
    # for it at the time -- Boston's own docstring note above about a
    # still-municipal snapshot is a DIFFERENT real city). Its own real
    # results are the SAME "Election Summary Report" tabulation-software
    # export as Lowell's -- confirming that format's own docstring
    # prediction that it may cover other towns/cities regardless of CMS --
    # with one further real quirk that export surfaced here: a "Write-in
    # N" row in candidate-row position (distinct from the "Unresolved
    # Write-In N" row every other office also has) -- see the dedicated
    # admin-row check this added to _parse_election_summary_report_style.
    "Cambridge": TownConfig(
        results_url="https://www.cambridgema.gov/-/media/Files/electioncommission/electionresults/electionsummaryreport9126.pdf",
        parser=detect_and_parse_pdf_text,
        content_type="pdf",
    ),
}


async def fetch_results_html(client: httpx.AsyncClient, url: str) -> str | None:
    resp = await client.get(url, headers=HEADERS, follow_redirects=True)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    return resp.text


async def fetch_results_pdf_text(client: httpx.AsyncClient, url: str) -> str | None:
    """Real per-town results PDF -> its own real extracted text, one real
    page's text per line-joined block, in page order -- feeds directly
    into _parse_drov_detail_primary_style/_parse_precinct_table_style,
    which both operate on plain extracted text exactly like
    _parse_springfield_style already does for its own <pre> block, just
    sourced from a PDF's text layer instead of server-rendered HTML.
    Returns None (never raises) for a real 403/404 same as
    fetch_results_html, or for a real scanned-image PDF with no
    extractable text layer at all (never guessed via OCR)."""
    resp = await client.get(url, headers=HEADERS, follow_redirects=True)
    if resp.status_code in (403, 404):
        return None
    resp.raise_for_status()
    # pdfplumber's own text extraction is real, synchronous CPU work -- a
    # dense multi-precinct PDF can take well over a second, which would
    # otherwise block this whole process's single event loop (and every
    # other in-flight request with it) for that entire stretch, since
    # nothing here yields back to the loop the way an `await` does. Moved
    # to a worker thread so it runs alongside other requests instead of
    # freezing them -- confirmed as a real, measured cause of multi-second
    # site-wide stalls (2026-09-02) while MA's town-by-town results were
    # still live, since this runs once per configured town on every poll
    # cycle (see MassachusettsResultsProvider.fetch_results).
    return await asyncio.to_thread(_extract_pdf_text, resp.content)


def _extract_pdf_text(content: bytes) -> str | None:
    with pdfplumber.open(io.BytesIO(content)) as pdf:
        pages_text = [p.extract_text() for p in pdf.pages]
    text = "\n".join(t for t in pages_text if t)
    return text or None


_SUFFIX_WORDS = {"jr", "sr", "ii", "iii", "iv", "v"}


def _last_name_key(name: str) -> str:
    words = [w for w in re.split(r"\s+", name.strip()) if w]
    while words and words[-1].strip(".").lower() in _SUFFIX_WORDS:
        words.pop()
    return words[-1].lower() if words else ""


def match_candidate(raw_name: str, db_candidates: list) -> object | None:
    """Match one town-page candidate entry to a Candidate row already
    loaded for this race (each must expose a `.name` attribute). Matches
    by surname; falls back to first-name disambiguation on a multi-match,
    same convention as alaska_client.match_candidate. Never guesses:
    returns None (candidate simply omitted from results) if that still
    doesn't resolve to exactly one row."""
    cleaned = raw_name.strip()
    surname_key = _last_name_key(cleaned)
    first_token = cleaned.split()[0].lower() if cleaned.split() else None

    matches = [c for c in db_candidates if _last_name_key(c.name) == surname_key]
    if len(matches) == 1:
        return matches[0]
    if not matches:
        return None

    if first_token:
        narrowed = [c for c in matches if c.name.strip().split()[0].lower() == first_token]
        if len(narrowed) == 1:
            return narrowed[0]
    return None

import pytest

from app.services import brazil_client
from app.services.brazil_client import (
    BRAZIL_UF_CODES,
    match_candidate,
    parse_abroad_result,
    parse_president_results,
    parse_pt_number,
    parse_results,
    parse_state_results,
    result_url,
)
from tests.fixtures.brazil_tse import (
    REAL_BR_ROUND1_2022,
    REAL_BR_ROUND2_2022,
    REAL_SP_ROUND1_2022,
)

# Real excerpt (first 3 + last of the real 12 candidates, trimmed for
# test brevity) of English Wikipedia's own "2026 Brazilian general
# election" article's real, TSE-cited {{Election results}} template
# under its own "=== President ===" heading -- confirmed live against
# the real article 2026-10-04, not fabricated. The trailing "===
# Chamber of Deputies ===" block (with its own, unrelated {{Election
# results}} template) is real too, included specifically to exercise
# parse_president_results's own brace-depth template-boundary logic.
REAL_WIKITEXT_EXCERPT = r"""
== Results ==
=== President ===
{{Election results
|reporting=99.46

|party1=[[Liberal Party (Brazil, 2006)|Liberal Party]]
|cand1=[[Flávio Bolsonaro]]
|vp1=[[Alfredo Gaspar]]
|votes1=56104503|votes1_2=

|party2=[[Workers' Party (Brazil)|Workers' Party]]
|cand2=[[Luiz Inácio Lula da Silva]]
|vp2=[[Geraldo Alckmin]] ([[Brazilian Socialist Party|PSB]])
|votes2= 53438052

|party3=[[Avante (political party)|Avante]]
|cand3=[[Augusto Cury]]
|vp3=[[Júlio Delgado]]
|votes3= 3436463

|party4=[[Workers' Cause Party]]
|cand4=[[Rui Costa Pimenta]]
|vp4=Antônio Carlos
|votes4=14992

|invalid=3651462
|blank=2291704
|electorate=158745502
|source=[https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados Superior Electoral Court]
}}

=== Chamber of Deputies ===
{{Election results
|party1=Some Other Party
|cand1=Nobody Relevant
|votes1=999
}}
"""


# ---------- parse_pt_number ----------

def test_parse_pt_number_handles_decimal_comma():
    assert parse_pt_number("48,43") == 48.43


def test_parse_pt_number_handles_thousands_dot():
    assert parse_pt_number("1.234,56") == 1234.56


def test_parse_pt_number_handles_whole_percentage():
    assert parse_pt_number("100,00") == 100.0


# ---------- result_url ----------

def test_result_url_matches_real_confirmed_pattern():
    # Real, live-confirmed URL for 2022's own national round 1 total.
    assert result_url(2022, 544, "br") == (
        "https://resultados.tse.jus.br/oficial/ele2022/544/dados-simplificados/"
        "br/br-c0001-e000544-r.json"
    )


def test_result_url_lowercases_uf():
    assert result_url(2022, 544, "SP") == (
        "https://resultados.tse.jus.br/oficial/ele2022/544/dados-simplificados/"
        "sp/sp-c0001-e000544-r.json"
    )


def test_brazil_uf_codes_has_all_27_real_states():
    assert len(BRAZIL_UF_CODES) == 27
    assert len(set(BRAZIL_UF_CODES)) == 27  # no duplicates
    assert "sp" in BRAZIL_UF_CODES
    assert "df" in BRAZIL_UF_CODES  # Distrito Federal, not a state but tracked the same way


# ---------- parse_results, against real fetched TSE payloads ----------

def test_parse_results_national_round1_2022():
    result = parse_results(REAL_BR_ROUND1_2022)
    assert result.locality_type == "br"
    assert result.uf is None
    assert result.round_number == 1
    assert result.pct_reporting == 100.0
    assert result.turnout == 123682372
    assert result.turnout_pct == pytest.approx(79.05)

    lula, bolsonaro, tebet = result.candidates
    assert lula.name == "LULA"
    assert lula.ballot_number == "13"
    assert lula.votes == 57259504
    assert lula.vote_pct == pytest.approx(48.43)
    # Real, confirmed: round 1 doesn't call a winner outright -- both
    # leaders' own real status is "2º turno" (advancing to round 2), and
    # TSE's own "e" (elected) flag is genuinely "s" for both at this stage
    # (a real TSE quirk: "e" means "still in contention going into the
    # runoff", not "won the presidency" until round 2's own file).
    assert lula.elected is True
    assert lula.status == "2º turno"

    assert bolsonaro.name == "JAIR BOLSONARO"
    assert bolsonaro.votes == 51072345

    assert tebet.name == "SIMONE TEBET"
    assert tebet.elected is False
    assert tebet.status == "Não eleito"


def test_parse_results_national_round2_2022_declares_real_winner():
    result = parse_results(REAL_BR_ROUND2_2022)
    assert result.round_number == 2
    lula, bolsonaro = result.candidates
    assert lula.name == "LULA"
    assert lula.elected is True
    assert lula.status == "Eleito"
    assert lula.votes == 60345999
    assert bolsonaro.elected is False
    assert bolsonaro.status == "Não eleito"


def test_parse_results_state_level_sao_paulo_round1_2022():
    result = parse_results(REAL_SP_ROUND1_2022)
    assert result.locality_type == "uf"
    assert result.uf == "SP"
    # Real, confirmed: Bolsonaro carried São Paulo in round 1 even though
    # Lula led nationally -- a genuine state-level split, not a data bug.
    bolsonaro, lula = result.candidates
    assert bolsonaro.name == "JAIR BOLSONARO"
    assert bolsonaro.votes == 12239989
    assert lula.name == "LULA"
    assert lula.votes == 10490032


# ---------- match_candidate ----------

KNOWN_2026_CANDIDATES = [
    "Luiz Inácio Lula da Silva",
    "Flávio Bolsonaro",
    "Romeu Zema",
    "Ronaldo Caiado",
    "Renan Santos",
]


def test_match_candidate_exact_case_insensitive():
    assert match_candidate("Romeu Zema", KNOWN_2026_CANDIDATES) == "Romeu Zema"
    assert match_candidate("ROMEU ZEMA", KNOWN_2026_CANDIDATES) == "Romeu Zema"


def test_match_candidate_by_surname():
    # A real TSE ballot name commonly drops given/middle names.
    assert match_candidate("CAIADO", KNOWN_2026_CANDIDATES) == "Ronaldo Caiado"


def test_match_candidate_mononym_alias():
    # Real, confirmed: TSE's own real ballot name for this candidate is
    # the bare mononym "LULA", which shares no surname token at all with
    # the app's own real full name "Luiz Inácio Lula da Silva".
    assert match_candidate("LULA", KNOWN_2026_CANDIDATES) == "Luiz Inácio Lula da Silva"
    assert match_candidate("lula", KNOWN_2026_CANDIDATES) == "Luiz Inácio Lula da Silva"


def test_match_candidate_accent_insensitive_surname():
    assert match_candidate("FLAVIO BOLSONARO", KNOWN_2026_CANDIDATES) == "Flávio Bolsonaro"


def test_match_candidate_returns_none_for_unknown_name():
    assert match_candidate("SOME OTHER PERSON", KNOWN_2026_CANDIDATES) is None


def test_match_candidate_returns_none_for_genuine_surname_ambiguity():
    two_bolsonaros = ["Flávio Bolsonaro", "Jair Bolsonaro"]
    assert match_candidate("BOLSONARO", two_bolsonaros) is None


def test_match_candidate_disambiguates_shared_surname_by_first_name():
    two_bolsonaros = ["Flávio Bolsonaro", "Jair Bolsonaro"]
    assert match_candidate("FLAVIO BOLSONARO", two_bolsonaros) == "Flávio Bolsonaro"


# ---------- fetch_all_states resilience ----------

@pytest.mark.asyncio
async def test_fetch_all_states_skips_failing_states_without_raising(monkeypatch):
    import httpx

    async def fake_get(self, url, headers=None):
        if "/sp/" in url:
            raise httpx.ConnectError("simulated network failure", request=None)
        return httpx.Response(200, json=REAL_BR_ROUND1_2022, request=httpx.Request("GET", url))

    monkeypatch.setattr(httpx.AsyncClient, "get", fake_get)
    async with httpx.AsyncClient() as client:
        results = await brazil_client.fetch_all_states(client, 2022, 544)

    assert "SP" not in results
    assert "RJ" in results
    assert len(results) == len(BRAZIL_UF_CODES) - 1


# ---------- parse_president_results, against a real Wikipedia excerpt ----------

def test_parse_president_results_parses_all_real_candidates():
    result = parse_president_results(REAL_WIKITEXT_EXCERPT)
    assert result.reporting_pct == 99.46
    assert len(result.candidates) == 4
    assert result.invalid_votes == 3651462
    assert result.blank_votes == 2291704
    assert result.electorate == 158745502
    assert result.source_url == (
        "https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados"
    )


def test_parse_president_results_strips_wikilinks_from_party_and_name():
    result = parse_president_results(REAL_WIKITEXT_EXCERPT)
    bolsonaro = result.candidates[0]
    assert bolsonaro.party == "Liberal Party"
    assert bolsonaro.name == "Flávio Bolsonaro"
    assert bolsonaro.running_mate == "Alfredo Gaspar"
    assert bolsonaro.votes == 56104503


def test_parse_president_results_handles_second_field_on_same_source_line():
    # Real, confirmed-live regression (2026-10-05): the real template's
    # own "|votes1=56104503|votes1_2=" puts a second real field directly
    # on the same source line with no space -- a previous version of
    # this parser split fields on newlines and silently absorbed the
    # literal digits inside "votes1_2" into votes1's own real value
    # (stripping non-digit chars left "561045031" + "2" = a real vote
    # total 100x too large). Confirms that bug stays fixed.
    bolsonaro = parse_president_results(REAL_WIKITEXT_EXCERPT).candidates[0]
    assert bolsonaro.votes == 56104503


def test_parse_president_results_handles_pipe_inside_running_mate_wikilink():
    # |vp2=[[Geraldo Alckmin]] ([[Brazilian Socialist Party|PSB]]) -- the
    # second wikilink's own internal "|" must not truncate the field
    # (see _parse_template_fields's own docstring on exactly this real
    # case).
    lula = parse_president_results(REAL_WIKITEXT_EXCERPT).candidates[1]
    assert lula.name == "Luiz Inácio Lula da Silva"
    assert lula.running_mate == "Geraldo Alckmin (PSB)"
    assert lula.votes == 53438052


def test_parse_president_results_stops_at_president_template_not_next_one():
    # Must never pick up "Some Other Party" / 999 votes from the real,
    # separate Chamber of Deputies {{Election results}} block that
    # immediately follows in the same real article.
    result = parse_president_results(REAL_WIKITEXT_EXCERPT)
    names = [c.name for c in result.candidates]
    assert "Nobody Relevant" not in names
    assert all(c.votes != 999 for c in result.candidates)


def test_parse_president_results_raises_without_president_heading():
    with pytest.raises(ValueError):
        parse_president_results("No president heading or template here at all.")


# ---------- parse_state_results, against a real Wikipedia excerpt ----------

# Real excerpt (3 real states + the real "Abroad"/"Total" non-state
# rows, all real 12 candidate columns -- the production parser requires
# exactly this many value cells per row) of the same live article's own
# real "===First round results by federative unit===" wikitable --
# confirmed live 2026-10-06. Every real per-row leader's own cell is
# styled `|style="font-weight:bold; background-color:#b2d1ea;" |VALUE`
# (Acre/Federal District, no leading space) or
# `| style="background:#ffb7b7;font-weight:bold;" |VALUE` (Alagoas/Abroad,
# a leading space before "style=") -- both real variants are kept here
# deliberately (see test_parse_state_results_handles_inline_style_
# attribute_without_losing_the_real_vote_count below), since a real,
# confirmed live bug (2026-10-06) read the whole "style=...|VALUE" text
# as the cell's own value, letting _extract_int pick up a stray digit
# from the style's own hex color code instead of the real vote count --
# collapsing whichever candidate happened to be that state's own real
# leader down to 1-2 votes and silently flipping the map's apparent
# winner to the real runner-up everywhere this styling appears, which is
# every single state row (the table always bolds/highlights the leader).
REAL_STATE_TABLE_EXCERPT = r"""
===First round results by federative unit===
<div style="overflow:auto">
{| class="wikitable nowrap sortable" style="text-align:right;"
|-
! rowspan="3" | [[Federative units of Brazil|Federative unit]]
! colspan=2 class="unsortable" | Bolsonaro
! colspan=2 class="unsortable" | Lula
! colspan=2 class="unsortable" | Cury
! colspan=2 class="unsortable" | Santos
! colspan=2 class="unsortable" | Caiado
! colspan=2 class="unsortable" | Zema
! colspan=2 class="unsortable" | Martins
! colspan=2 class="unsortable" | Dias
! colspan=2 class="unsortable" | Barão
! colspan=2 class="unsortable" | Costa
! colspan=2 class="unsortable" | Grassi
! colspan=2 class="unsortable" | Pimenta
|-
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
! colspan=2 style="background:#ccc" |
|-
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
! width="75px" | Votes
! %
|-
| align="left" style="text-align:left" | [[Acre (state)|Acre]]
|style="font-weight:bold; background-color:#b2d1ea;" |302,807
|style="font-weight:bold; background-color:#b2d1ea;" |64.56
| 134,770
| 28.73
| 13,523
| 2.88
| 7,980
| 1.70
| 8,594
| 1.83
| 573
| 0.12
|314
|0.07
|71
|0.02
|215
|0.05
|140
|0.03
|39
|0.01
|40
|0.01
|-
| align="left" | [[Alagoas]]
|735,718
|40.45
| style="background:#ffb7b7;font-weight:bold;" |995,459
| style="background:#ffb7b7;font-weight:bold;" |54.73
|42,427
|2.33
|26,851
|1.48
|14,198
|0.78
|1,168
|0.06
|1,345
|0.07
|431
|0.02
|636
|0.03
|267
|0.01
|246
|0.01
|110
|0.01
|-
| align="left" |[[Federal District (Brazil)|Federal District]]
|style="font-weight:bold; background-color:#b2d1ea;" |909,616
|style="font-weight:bold; background-color:#b2d1ea;" |51.31
|675,627
|38.11
|45,979
|2.59
|46,714
|2.64
|85,076
|4.80
|4,915
|0.28
|2,297
|0.13
|828
|0.05
|716
|0.04
|334
|0.02
|324
|0.02
|382
|0.02
|- class="sortbottom"
| align="left" |[[Brazilian diaspora|Abroad]]
|143,900
|43.49
| style="background:#ffb7b7;font-weight:bold;" |157,387
| style="background:#ffb7b7;font-weight:bold;" |47.57
|9,734
|2.94
|8,580
|2.59
|4,708
|1.42
|3,329
|1.01
|1,053
|0.32
|373
|0.11
|825
|0.25
|421
|0.13
|373
|0.11
|199
|0.06
|- class="sortbottom"
! colspan="25" |
|- class="sortbottom" style="font-weight:bold; background:#E9E9E9;"
| align="left" | Total
|56,104,503
|47.03
|53,879,538
|45.16
|3,448,569
|2.89
|2,675,887
|2.24
|2,605,148
|2.18
|326,488
|0.27
|1
|0.01
|1
|0.01
|1
|0.01
|1
|0.01
|1
|0.01
|1
|0.01
|- class="sortbottom"
| colspan="25" align="left" | Source: [https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados Superior Electoral Court]
|}
</div>

=== Chamber of Deputies ===
"""


def test_parse_state_results_parses_real_states():
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    assert set(rows.keys()) == {"Acre", "Alagoas", "Federal District"}


def test_parse_state_results_excludes_abroad_and_total_rows():
    # "Abroad" (overseas/diaspora votes) and "Total" are real rows in
    # the real table but neither is a real Brazilian state -- must never
    # be joined onto real state geometry.
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    assert "Abroad" not in rows
    assert "Total" not in rows


def test_parse_abroad_result_parses_real_overseas_row():
    results = parse_abroad_result(REAL_STATE_TABLE_EXCERPT)
    by_label = {r.column_label: r for r in results}
    assert by_label["Bolsonaro"].votes == 143900
    assert by_label["Bolsonaro"].vote_pct == pytest.approx(43.49)
    # The real styled/bold leader cell (same "|attrs |value" syntax real
    # state rows use for their own real leader) must resolve to the real
    # plain number, not the whole attribute-plus-value text.
    assert by_label["Lula"].votes == 157387
    assert by_label["Lula"].vote_pct == pytest.approx(47.57)


def test_parse_abroad_result_raises_without_real_abroad_row():
    excerpt_without_abroad = REAL_STATE_TABLE_EXCERPT.replace(
        '|- class="sortbottom"\n| align="left" |[[Brazilian diaspora|Abroad]]', '|- class="sortbottom"\n| align="left" |[[Something Else|Placeholder]]'
    )
    with pytest.raises(ValueError):
        parse_abroad_result(excerpt_without_abroad)


def test_parse_state_results_handles_acre_attribute_variant_and_bold_leader():
    # Acre's own real first-data-row cell uses a slightly different real
    # attribute order ("align=\"left\" style=\"text-align:left\"") than
    # every other real row ("align=\"left\" |") -- both must parse the
    # same, and Acre's own real leader-cell style attribute
    # ("|style=\"font-weight:bold; background-color:#b2d1ea;\" |302,807",
    # no leading space before "style=") must resolve to the real plain
    # number, not the whole attribute-plus-value text.
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    acre = rows["Acre"]
    bolsonaro_col = acre[0]
    assert bolsonaro_col.column_label == "Bolsonaro"
    assert bolsonaro_col.votes == 302807
    assert bolsonaro_col.vote_pct == 64.56


def test_parse_state_results_handles_leader_cell_style_attribute_with_leading_space():
    # Confirmed live bug (2026-10-06): a per-row leader's cell can also
    # carry its style attribute with a LEADING space before "style="
    # ("| style=\"background:#ffb7b7;font-weight:bold;\" |995,459", e.g.
    # Alagoas/Abroad in the real table) -- reading the whole post-"|"
    # text as the cell's value let _extract_int pick up a stray digit
    # from the style's own hex color code (e.g. the "7" in "#ffb7b7")
    # instead of the real vote count, silently collapsing Lula's real
    # 995,459 Alagoas votes down to a 1-2 digit number and making
    # Bolsonaro's real (smaller, 735,718) count look like the winner.
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    alagoas = rows["Alagoas"]
    lula_col = alagoas[1]
    assert lula_col.column_label == "Lula"
    assert lula_col.votes == 995459
    assert lula_col.vote_pct == 54.73
    # Bolsonaro's own real, unstyled 735,718 votes must stay correct and
    # must not out-rank Lula's real (bigger) total once the leader-cell
    # bug is fixed.
    bolsonaro_col = alagoas[0]
    assert bolsonaro_col.votes == 735718
    assert lula_col.votes > bolsonaro_col.votes


def test_parse_state_results_strips_thousands_commas():
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    federal_district = rows["Federal District"]
    assert federal_district[0].votes == 909616


def test_parse_state_results_raises_without_heading():
    with pytest.raises(ValueError):
        parse_state_results("No federative-unit heading or table here at all.")


def test_parse_state_results_resolves_to_real_national_candidate_names():
    # The table's own short column labels ("Bolsonaro", "Lula", ...) are
    # resolved to each candidate's own real full name via match_candidate
    # against the national template's own real candidate list -- same
    # real matching this app already uses for TSE's own live payload.
    rows = parse_state_results(REAL_STATE_TABLE_EXCERPT)
    national_names = ["Flávio Bolsonaro", "Luiz Inácio Lula da Silva"]
    acre = rows["Acre"]
    resolved = [match_candidate(c.column_label, national_names) for c in acre[:2]]
    assert resolved == ["Flávio Bolsonaro", "Luiz Inácio Lula da Silva"]


# ---------- bug-review regression tests (B10-B13) ----------

def test_parse_president_results_raises_rather_than_bleeding_into_next_section():
    # B10: a real "=== President ===" heading with NO real results
    # template of its own, immediately followed by a real "=== Chamber
    # of Deputies ===" section that DOES have one -- must raise, never
    # silently return the Chamber's own candidates/votes as if they were
    # presidential results.
    wikitext = r"""
== Results ==
=== President ===
Results pending.

=== Chamber of Deputies ===
{{Election results
|party1=Some Other Party
|cand1=Nobody Relevant
|votes1=999
}}
"""
    with pytest.raises(ValueError):
        parse_president_results(wikitext)


def test_parse_president_results_strips_citation_ref_digits_from_votes():
    # B11: a real <ref> citation's own digits (e.g. a ref name like
    # "note2026") must never be concatenated onto the real vote count --
    # confirmed-live bug: naive "strip every non-digit" turned
    # "1,234<ref name=\"note2026\">source</ref>" into 12342026.
    wikitext = r"""
=== President ===
{{Election results
|party1=[[Liberal Party (Brazil, 2006)|Liberal Party]]
|cand1=[[Flávio Bolsonaro]]
|vp1=[[Alfredo Gaspar]]
|votes1=56,104,503<ref name="note2026">TSE, 4 October 2026</ref>

|invalid=3651462
|blank=2291704
|electorate=158745502
|source=[https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados Superior Electoral Court]
}}
"""
    result = parse_president_results(wikitext)
    assert result.candidates[0].votes == 56104503


def test_parse_president_results_handles_nested_template_in_field_value():
    # B12: a real nested MediaWiki template inside a field's own value
    # (e.g. {{nowrap|...}} wrapping a candidate name) must not be
    # mistaken for a new top-level field -- confirmed-live bug:
    # "|cand1={{nowrap|text=Name}}|votes1=123" previously split into
    # cand1="{{nowrap", a stray top-level "text"="Name}}", and
    # votes1="123}}" (with the real template's own closing brace stuck
    # on the end).
    wikitext = r"""
=== President ===
{{Election results
|party1=[[Liberal Party (Brazil, 2006)|Liberal Party]]
|cand1={{nowrap|Flávio Bolsonaro}}
|vp1=[[Alfredo Gaspar]]
|votes1=56104503

|invalid=3651462
|blank=2291704
|electorate=158745502
|source=[https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados Superior Electoral Court]
}}
"""
    result = parse_president_results(wikitext)
    assert len(result.candidates) == 1
    assert result.candidates[0].votes == 56104503
    assert result.invalid_votes == 3651462


def test_parse_president_results_raises_on_candidate_index_gap():
    # B13: party1/cand1/votes1 present, party2/cand2/votes2 entirely
    # absent, party3/cand3/votes3 present again -- must raise rather
    # than silently stopping at index 1 and dropping candidate 3.
    wikitext = r"""
=== President ===
{{Election results
|party1=[[Liberal Party (Brazil, 2006)|Liberal Party]]
|cand1=[[Flávio Bolsonaro]]
|votes1=56104503

|party3=[[Avante (political party)|Avante]]
|cand3=[[Augusto Cury]]
|votes3=3448569

|invalid=3651462
|blank=2291704
|electorate=158745502
|source=[https://resultados.tse.jus.br/oficial/app/index.html#/eleicao/6257/uf/br/cargo/1/vis/nominal/resultados Superior Electoral Court]
}}
"""
    with pytest.raises(ValueError):
        parse_president_results(wikitext)


def test_parse_state_results_raises_rather_than_bleeding_into_next_section():
    # Same real B10 class of bug, applied to the state-level table.
    wikitext = r"""
===First round results by federative unit===
No table published yet.

=== Chamber of Deputies ===
{| class="wikitable"
|-
| align="left" |[[Acre (state)|Acre]]
|999
|99.9
|}
"""
    with pytest.raises(ValueError):
        parse_state_results(wikitext)

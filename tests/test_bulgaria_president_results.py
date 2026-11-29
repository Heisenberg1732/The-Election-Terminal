"""Bulgaria's presidential results: the CIK page parser, the calls (outright majority; advancing to the runoff) and the updater cadence."""
from datetime import date, timedelta

import pytest

from app.services import bulgaria_pvr_client as cik
from app.services import bulgaria_president_results_updater as updater
from ingestion import batch_log
from ingestion import build_bulgaria_president_results as builder


def _page(votes: dict[int, int], none: int, processed: float = 100.0, as_of: str = "10:00 на 26.10.2026") -> str:
    """A results page in the CIK's layout: header, one row per candidate pair (ballot number, the pair, nominator, votes, share), then the none-of-the-above row."""
    total = sum(votes.values()) + none
    lines = [f"Данни към {as_of} при обработени {processed:.2f}% СИК протоколи в РИК", "Обобщени данни от гласуването", "№\tКАНДИДАТСКА ДВОЙКА\tГЛАСОВЕ\tРАЗПРЕДЕЛЕНИЕ", ""]
    for n, v in sorted(votes.items()):
        lines += [f"{n}\tПърви Кандидат {n} и Втори Кандидат {n}", f"ИК за кандидат {n}\t{v:,}".replace(",", " ") + f"\t{v / total * 100:.3f}%", "", ""]
    lines += ["-\tНе подкрепям никого", f"\t{none:,}".replace(",", " ") + f"\t{none / total * 100:.3f}%"]
    return "\n".join(lines)


def _votes(top: tuple[int, int, int], rest: int = 20_000) -> dict[int, int]:
    first, second, third = top
    out = {n: rest for n in range(1, 28)}
    out[25], out[4], out[11] = first, second, third
    return out


def test_parser_reads_candidates_votes_shares_and_the_processed_share():
    page = cik.parse_page(_page(_votes((500_000, 450_000, 190_000)), 60_000, processed=99.95))
    assert page.processed_pct == 99.95
    assert len(page.candidates) == 27 and page.candidates[25][1] == 500_000 and page.candidates[25][0] == "ИК за кандидат 25"
    assert page.none_votes == 60_000
    assert page.total_valid == sum(v for _, v, _ in page.candidates.values()) + 60_000


def test_parser_refuses_a_page_that_is_not_the_layout_it_knows():
    with pytest.raises(cik.CikFormatError):
        cik.parse_page("404 Not Found")
    with pytest.raises(cik.CikFormatError):
        cik.parse_page("Данни към 10:00 на 26.10.2026 при обработени 50.00% СИК протоколи\nнищо")


def test_the_runoff_site_is_found_from_the_root_page_only_once_it_exists():
    assert cik.discover_runoff_base('<a href="https://results.cik.bg/pvr202610/index.html">x</a>') is None
    assert cik.discover_runoff_base('<a href="https://results.cik.bg/pvr202610/x">a</a><a href="https://results.cik.bg/pvr202611/index.html">b</a>') == "https://results.cik.bg/pvr202611"


def _pages(first: tuple[int, int, int], processed: float = 100.0) -> dict[str, str]:
    pages = {"index": _page({n: v * 30 for n, v in _votes(first).items()}, 60_000 * 30, processed)}
    for name in [*cik.MMC_IDS, cik.ABROAD_PAGE]:
        pages[name] = _page(_votes(first), 60_000 // 3, processed)
    return pages


def _call(pages, tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    return builder.calls_for_round(cik.parse_page(pages["index"]), pages, None)


def test_a_first_round_with_no_majority_sends_the_top_two_to_a_runoff_once_final(tmp_path, monkeypatch):
    out = _call(_pages((300_000, 270_000, 100_000)), tmp_path, monkeypatch)
    assert out["stage"] == "final" and out["winner"] is None and out["advancing"] == [4, 25]


def test_an_outright_majority_is_a_winner_and_nobody_is_sent_to_a_runoff(tmp_path, monkeypatch):
    out = _call(_pages((1_200_000, 100_000, 60_000)), tmp_path, monkeypatch)
    assert out["winner"] == 25 and out["advancing"] == []


def test_a_count_that_is_still_early_calls_nothing(tmp_path, monkeypatch):
    out = _call(_pages((300_000, 270_000, 100_000), processed=20.0), tmp_path, monkeypatch)
    assert out["stage"] == "counting" and out["winner"] is None and out["advancing"] == []
    assert out["callCharacterization"]["state"] == "too_early"


def test_a_race_for_second_place_that_is_too_close_leaves_the_runoff_open(tmp_path, monkeypatch):
    out = _call(_pages((400_000, 200_000, 198_000), processed=90.0), tmp_path, monkeypatch)
    assert 11 not in out["advancing"] or 4 not in out["advancing"]                                # second and third are within the remaining vote's reach
    assert len(out["advancing"]) < 2


def test_the_updater_polls_fast_while_counting_and_slowly_between_elections():
    assert updater.next_interval(True, date(2026, 12, 1)) == updater.FAST
    assert updater.next_interval(False, date(2026, 10, 26)) == updater.ELECTION_WINDOW
    assert updater.next_interval(False, date(2026, 11, 2)) == updater.ELECTION_WINDOW
    assert updater.next_interval(False, date(2026, 11, 5)) == updater.IDLE
    assert updater.next_interval(False, date(2026, 10, 25)) - timedelta(0) == updater.ELECTION_WINDOW


def test_the_ten_largest_cities_are_on_file_with_real_coordinates_and_sofia_as_the_capital():
    import json
    from pathlib import Path
    cities = json.loads((Path(__file__).resolve().parent.parent / "app" / "static" / "data" / "bulgaria_cities.json").read_text(encoding="utf-8"))["cities"]
    assert len(cities) == 10 and cities[0]["name"] == "Sofia" and cities[0]["is_capital"] and sum(c["is_capital"] for c in cities) == 1
    assert {"Plovdiv", "Varna", "Burgas"} <= {c["name"] for c in cities}
    assert all(41.2 < c["lat"] < 44.3 and 22.3 < c["lon"] < 28.7 for c in cities)               # inside Bulgaria
    assert [c["population"] for c in cities] == sorted((c["population"] for c in cities), reverse=True)


def test_the_cities_page_parser_takes_the_ranked_rows_and_the_last_population_column():
    from ingestion import build_bulgaria_cities as cities
    wikitext = (
        '{|class="wikitable sortable"\n|-\n! header\n|-align="center"\n'
        "| 1 ||  [[File:BG Sofia coa.svg|50px]] || '''[[Sofia]]''' ||  [[Sofia City Province]]|| 366,801|| 1,114,925 || 1,091,772 ||  1,204,685 || 1,183,454\n| 1,205,548|| [[File:Sofia 2013.jpg|250px]]\n"
        '|-align="center"\n'
        "| 2 ||  [[File:x.svg|50px]] ||'''[[Plovdiv]]''' ||  [[Plovdiv Province]] ||126,563|| 341,058 || 338,224 ||  338,153 || 319,612\n| 329,489|| [[File:y.jpg|250px]]\n"
    )
    parsed = cities.parse_top_cities(wikitext, limit=5)
    assert [(c["rank"], c["name"], c["population"]) for c in parsed] == [(1, "Sofia", 1_205_548), (2, "Plovdiv", 329_489)]


# ---- municipality results from the section protocols ------------------------------------------------------------------------------------------------------------------
def _protocol_html(votes: dict[int, int], none: int, heading: str = "РАЗПРЕДЕЛЕНИЕ НА ГЛАСОВЕТЕ ПО КАНДИДАТСКИ ЛИСТИ") -> str:
    rows = "".join(f'<tr><td>{n}</td><td>Двойка {n}<br />ИК {n}</td><td style="width:110px; text-align:right;">{v}</td></tr>' for n, v in sorted(votes.items()))
    return f'<h4>{heading}</h4><table><tbody>{rows}</tbody></table><tr><td>Брой на действителните гласове с отбелязан вот „Не подкрепям никого“</td><td style="width:110px; text-align:right;">{none}</td></tr>'


def test_a_section_protocol_gives_each_candidates_votes_and_the_none_votes():
    votes, none = cik.parse_section_protocol(_protocol_html({n: n for n in range(1, 28)}, 7))
    assert votes[25] == 25 and len(votes) == 27 and none == 7
    with pytest.raises(cik.CikFormatError):
        cik.parse_section_protocol("<html>404</html>")


def test_which_protocols_to_read_depends_on_the_forms_a_section_has():
    assert cik.protocol_requests("x", {"1": 24}) == ["1"]                                # paper only
    assert cik.protocol_requests("x", {"0": 37, "1": 25, "2": 32}) == ["0"]              # machine section: the machine summary
    assert cik.protocol_requests("x", {"1": 26, "0": 33, "2": 32}) == ["0"]              # mixed: the summary is the whole count (the paper protocol is a part of it)
    assert cik.protocol_requests("x", {"1": 26, "2": 32}) == ["1"]                       # mixed with no summary: the paper protocol
    assert cik.protocol_requests("x", {"1": 99}) is None                                 # a form it does not read is never guessed at


def test_sofia_sections_belong_to_districts_and_the_rest_to_municipalities():
    assert cik.unit_of("010100004") == "0101" and cik.unit_of("230201005") == "230201"


def _fetched(mmc_votes, section_votes, listed, processed=100.0):
    pages = {mmc: _page(votes, 0, processed) for mmc, votes in mmc_votes.items()}
    sections = {code: {"v": votes, "n": 0} for code, votes in section_votes.items()}
    return builder.Fetched(pages=pages, listed=listed, sections=sections)


def test_municipalities_are_published_when_they_add_up_to_the_constituency_and_not_otherwise(monkeypatch):
    monkeypatch.setattr(cik, "MMC_IDS", ["01"])
    monkeypatch.setattr(builder.cik, "MMC_IDS", ["01"])
    a, b = {n: 10 for n in range(1, 28)}, {n: 20 for n in range(1, 28)}
    total = {n: 30 for n in range(1, 28)}
    listed = {"01": ["010100001", "010200001"]}
    good = builder.unit_blocks(_fetched({"01": total}, {"010100001": a, "010200001": b}, listed), {})
    assert set(good) == {"0101", "0102"} and good["0102"]["totalValid"] == 20 * 27 and good["0101"]["reportingPct"] == 100
    assert good["0102"]["leadingNumber"] is not None and good["0101"]["margin"] == 0.0
    skewed = builder.unit_blocks(_fetched({"01": total}, {"010100001": a, "010200001": {**b, 4: 21}}, listed), {})
    assert skewed == {}                                                                   # one section misread: nothing of the constituency is published
    partial = builder.unit_blocks(_fetched({"01": total}, {"010100001": a}, listed, processed=50.0), {})
    assert partial["0101"]["reportingPct"] == 100 and "0102" not in partial              # still counting: only the protocols published so far, nothing for the rest


def test_every_section_a_constituency_page_lists_is_found_whether_or_not_it_carries_the_sikkp_class():
    html = '<strong>A</strong><span class="sikkp" data-el="256">010100004</span> <strong>B</strong><span data-el="256">010100018</span> <span>x</span>'
    assert cik.listed_sections(html) == ["010100004", "010100018"]


def test_nested_runoff_discovery_and_two_candidate_parsers():
    assert cik.discover_runoff_base('<a href="/pvr202610/tur2/rezultati/index.html">runoff</a>') == cik.BASE_URL + "/tur2"
    assert cik.discover_runoff_base('<a href="https://example.org/pvr202610/tur2/">x</a>') is None
    text = _page({4: 40, 25: 50}, 10)
    assert cik.parse_page(text, round_number=2).total_valid == 100
    assert cik.parse_section_protocol(_protocol_html({4: 40, 25: 50}, 10), round_number=2) == ({4: 40, 25: 50}, 10)
    with pytest.raises(cik.CikFormatError):
        cik.parse_page(text)
    with pytest.raises(cik.CikFormatError):
        cik.parse_section_protocol(_protocol_html({4: 40, 25: 50}, 10))


def test_real_official_runoff_html_normalizes_without_changing_counts():
    from pathlib import Path
    html = (Path(__file__).parent / "fixtures" / "bulgaria_runoff_results.html").read_text(encoding="utf-8")
    result = cik.parse_page(cik.results_html_text(html), round_number=2)
    assert result.candidates[4][1:] == (750_251, 39.483)
    assert result.candidates[25][1:] == (1_093_852, 57.566)
    assert result.none_votes == 56_080 and result.processed_pct == 100


def _runoff_pages(votes=None, none=10, processed=100):
    text = _page(votes or {4: 40, 25: 50}, none, processed)
    return {name: text for name in ["index", *cik.MMC_IDS, cik.ABROAD_PAGE]}


def _certified_pages(handed_in: int = 12_717, national: dict[int, int] | None = None) -> dict[str, str]:
    """The layout the CIK switched to after certifying: no data-time header anywhere; the national page carries the commission's protocol. The 31
    constituencies and the vote abroad have 40/50 votes and 10 for nobody each, so the national figures are 32 times those."""
    body = lambda votes, none: _page(votes, none).split("\n", 1)[1]                                      # noqa: E731 -- the page without its header
    pages = {name: body({4: 40, 25: 50}, 10) for name in [*cik.MMC_IDS, cik.ABROAD_PAGE]}
    protocol = f"\nА. Брой на бюлетините\t6\xa0058\xa0500\nБ. Брой на СИК\t12\xa0717\nВ. Брой на СИК, предали протокол\t{handed_in}"
    pages["index"] = body(national or {4: 1_280, 25: 1_600}, 320) + protocol
    return pages


def test_certified_pages_without_a_header_are_read_as_complete(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    first = {"stage": "final", "advancing": [4, 25]}
    block = builder.build(None, _certified_pages(), {"round1": first})["round2"]
    assert block["stage"] == "final" and block["reportingPct"] == 100 and block["winner"] == 25 and block["votesLeft"] == 0
    assert block["totalValid"] == 3_200 and block["constituencies"]["01"]["totalValid"] == 100 and block["abroad"]["reportingPct"] == 100
    assert block["asOf"] == ""                                                                          # the page states no time and none is invented


def test_certified_pages_keep_the_saved_data_time_only_for_the_same_figures(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    first = {"stage": "final", "advancing": [4, 25]}
    saved = builder.build(None, _certified_pages(), {"round1": first})["round2"]
    saved = {**saved, "asOf": "09:15 02.11.2026"}
    again = builder.build(None, _certified_pages(), {"round1": first, "round2": saved})["round2"]
    assert again["asOf"] == "09:15 02.11.2026"
    corrected = {**saved, "candidates": [{**c, "votes": c["votes"] + 1} for c in saved["candidates"]]}
    assert builder.build(None, _certified_pages(), {"round1": first, "round2": corrected})["round2"]["asOf"] == ""


def test_certified_pages_are_refused_unless_complete_and_consistent():
    with pytest.raises(cik.CikFormatError, match="12716 of 12717"):
        cik.final_pages(_certified_pages(handed_in=12_716), round_number=2)
    with pytest.raises(cik.CikFormatError, match="do not add up"):
        cik.final_pages(_certified_pages(national={4: 1_281, 25: 1_600}), round_number=2)
    pages = _certified_pages()
    pages["index"] = pages["index"].split("\nА. ")[0]                                                   # no protocol: nothing says the count is over
    with pytest.raises(cik.CikFormatError, match="neither"):
        cik.final_pages(pages, round_number=2)
    with pytest.raises(cik.CikFormatError):
        cik.parse_page(_certified_pages()["01"], round_number=2)                                        # one such page alone proves nothing
    counting = _runoff_pages()
    assert cik.final_pages(counting, round_number=2) is counting                                        # pages with the header are left as they are


def test_certified_html_normalizes_with_its_protocol_lines_and_other_pages_are_refused():
    row = lambda number, names, votes, pct: f"<tr><td>{number}</td><td>{names}</td><td>{votes}</td><td>{pct}</td></tr>"     # noqa: E731
    html = ("<h4>втори тур</h4><table class='table-results'>" + row(4, "Двойка А<br>ИК А", "40", "40.000%") + row(25, "Двойка Б<br>ИК Б", "50", "50.000%")
            + row("-", "Не подкрепям никого", "10", "10.000%") + "</table><table><tr><td>Б. Брой на СИК</td><td>12&nbsp;717</td></tr>"
            "<tr><td>В. Брой на СИК, предали протокол</td><td>12&nbsp;717</td></tr></table>")
    text = cik.results_html_text(html)
    assert "Б. Брой на СИК\t12\xa0717" in text and "В. Брой на СИК, предали протокол\t12\xa0717" in text
    assert cik.parse_page("FINAL RESULTS\n" + text, round_number=2).total_valid == 100
    with pytest.raises(cik.CikFormatError):
        cik.results_html_text("<title>Един момент...</title><p>Проверка</p>")                            # the site's browser check, not results


def test_runoff_uses_plurality_and_does_not_treat_none_as_a_candidate(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    pages = _runoff_pages({4: 40, 25: 45}, none=15)
    result = builder.calls_for_round(cik.parse_page(pages["index"], round_number=2), pages, None, round_number=2)
    assert result["winner"] == 25 and result["advancing"] == [] and result["stage"] == "final"
    assert set(result["projection"]) == {"runoff"}
    tied = _runoff_pages({4: 40, 25: 40}, none=20)
    assert builder.calls_for_round(cik.parse_page(tied["index"], round_number=2), tied, None, round_number=2)["winner"] is None


def test_build_preserves_first_round_and_last_good_runoff(tmp_path, monkeypatch):
    monkeypatch.setattr(batch_log, "STATE_DIR", tmp_path)
    first = {"stage": "final", "advancing": [4, 25], "units": {"0101": {"totalValid": 123}}}
    previous = {"round1": first}
    data = builder.build(None, _runoff_pages(), previous)
    assert data["round1"] == first
    assert data["round2"]["totalValid"] == 100 and len(data["round2"]["candidates"]) == 2
    assert len(data["round2"]["constituencies"]) == 31 and data["round2"]["abroad"]["totalValid"] == 100
    assert builder.build(None, None, data)["round2"] == data["round2"]
    with pytest.raises(cik.CikFormatError, match="finalists"):
        builder.build(None, _runoff_pages(), {"round1": {**first, "advancing": [4, 11]}})


def test_runoff_municipalities_use_only_runoff_votes(monkeypatch):
    monkeypatch.setattr(cik, "MMC_IDS", ["01"])
    listed = {"01": ["010100001", "010200001"]}
    fetched = _fetched({"01": {4: 30, 25: 70}}, {"010100001": {4: 10, 25: 40}, "010200001": {4: 20, 25: 30}}, listed)
    result = builder.unit_blocks(fetched, {}, round_number=2)
    assert result["0101"]["totalValid"] == 50 and result["0101"]["candidates"][0]["votes"] == 40
    fetched.sections["010100001"]["v"][11] = 1
    assert builder.unit_blocks(fetched, {}, round_number=2) == {}


def test_protocol_cache_isolates_rounds_and_uses_latest_revision():
    assert builder._cache_path(cik.BASE_URL + "/tur1") != builder._cache_path(cik.BASE_URL + "/tur2")
    assert cik.protocol_requests("010100001", {"9": 36, "1": 36, "10": 36}) == ["10"]


def test_changed_protocol_revision_is_downloaded_and_cached(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(builder, "ROOT", tmp_path)
    base = cik.BASE_URL + "/tur2"
    forms = {"1": 36}
    builder._save_cache(base, {"010100001": {"v": {4: 1, 25: 2}, "n": 0, "signature": "old"}})
    manifest = 'HAS_PROTO = ' + json.dumps({"256": {"01": {"100001": forms}}}) + ';'
    visited = []
    def fetch(url, session):
        visited.append(url)
        return manifest if url.endswith("data.js") else _protocol_html({4: 10, 25: 20}, 3)
    monkeypatch.setattr(builder, "_http_text", fetch)
    fetched = builder.Fetched(pages={}, listed={"01": ["010100001"]})
    builder.enrich_round(fetched, base, round_number=2)
    assert fetched.pending_sections == 0 and fetched.sections["010100001"]["v"] == {4: 10, 25: 20}
    assert len(visited) == 2
    builder.enrich_round(fetched, base, round_number=2)
    assert len(visited) == 3  # manifest checked again; unchanged protocols reused


def test_failed_runoff_fetch_does_not_erase_published_results(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(builder, "OUT", tmp_path / "results.json")
    previous = {"round1": {"stage": "final", "reportingPct": 100}, "round2": {"stage": "final", "totalValid": 100}}
    builder.OUT.write_text(json.dumps(previous), encoding="utf-8")
    monkeypatch.setattr(builder, "fetch_root_html", lambda: '<a href="/pvr202610/tur2/">runoff</a>')
    def unavailable(base):
        raise cik.CikFormatError("temporarily unavailable")
    monkeypatch.setattr(builder, "fetch_round", unavailable)
    assert builder.main() is False
    assert json.loads(builder.OUT.read_text())["round2"] == previous["round2"]


def test_publish_retries_windows_sharing_locks_and_preserves_last_good_on_failure(tmp_path, monkeypatch):
    import json
    monkeypatch.setattr(builder, "OUT", tmp_path / "results.json")
    monkeypatch.setattr(builder.time, "sleep", lambda delay: None)
    real_write = builder.atomic_write_json
    attempts = []
    def locked(path, data):
        attempts.append(path)
        if len(attempts) < 3:
            raise PermissionError("file temporarily open in Windows")
        real_write(path, data)
    monkeypatch.setattr(builder, "atomic_write_json", locked)
    builder.publish({"round2": {"totalValid": 100}})
    assert len(attempts) == 3 and json.loads(builder.OUT.read_text())["round2"]["totalValid"] == 100
    def always_locked(path, data):
        raise PermissionError("persistent sharing lock")
    monkeypatch.setattr(builder, "atomic_write_json", always_locked)
    with pytest.raises(PermissionError):
        builder.publish({"round2": None})
    assert json.loads(builder.OUT.read_text())["round2"]["totalValid"] == 100

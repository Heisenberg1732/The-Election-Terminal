"""Spain's polling parser reads every "2026 ..." section (Wikipedia split 2026 around the Broad Front)."""
from app.services import spain_polling_client as client

HEAD = '''{| class="wikitable"
|-
! rowspan="2"| Polling firm
! rowspan="2"| Fieldwork date
! rowspan="2"| Sample size
! rowspan="2"| Turnout
! [[File:pp.svg|link=People's Party (Spain)|PP]]
! [[File:fa.svg|link=Broad Front (Spain)|FA]]
! rowspan="2"| Lead
|-
|-
'''
ROW = "| Pollster {n}\n| {d} Oct\n| 1,000\n| 70%\n| {pp}%\n| {fa}%\n| 5\n|-\n"


def page():
    return ("=====2026 (after FA)=====\n" + HEAD + ROW.format(n="A", d="10", pp="32", fa="5") + "|}\n"
            "=====2026 (before FA)=====\n" + HEAD + ROW.format(n="B", d="3", pp="31", fa="4") + "|}\n"
            "=====2025=====\n" + HEAD + ROW.format(n="C", d="2", pp="30", fa="3") + "|}\n")


def test_both_2026_sections_are_read_and_2025_is_not():
    polls = client.parse_2026_polls(page())
    assert sorted(p.pollster for p in polls) == ["Pollster A", "Pollster B"]
    assert all(p.party_pct["PP"] > 0 and "FA" in p.party_pct for p in polls)


def test_broad_front_is_a_tracked_party():
    from ingestion.spain_parties import BY_TARGET
    assert BY_TARGET["Broad Front (Spain)"]["name"] == "FA"


def test_empty_parse_never_overwrites_the_last_good_file(tmp_path, monkeypatch):
    import pytest

    from ingestion import build_spain_polls as b

    monkeypatch.setattr(b, "STATIC_DATA_DIR", tmp_path)
    (tmp_path / "spain_polls.json").write_text('{"polls": [1]}', encoding="utf-8")
    monkeypatch.setattr(b.client, "fetch_and_parse", lambda: [])
    with pytest.raises(RuntimeError):
        b.main()
    assert (tmp_path / "spain_polls.json").read_text(encoding="utf-8") == '{"polls": [1]}'

"""The free check that says which Background notes need rewriting. No network."""
from ingestion import watch_election_backgrounds as watch

NOTE = {"AGO-2027": {"wiki": ["2027 Angolan general election"], "file": "world_4.json", "asOf": "2026-12-07", "title": "Angola", "summary": "A note."}}
TITLE = "2027 Angolan general election"
BEFORE = "General elections are due to be held in Angola in 2027. The MPLA has governed since 1975."


def test_nothing_new_asks_for_nothing():
    reworded = "General elections are due to be held in Angola in August 2027. The MPLA has governed since 1975."
    assert watch.compare(NOTE, {TITLE: BEFORE}, {TITLE: reworded}) == []


def test_a_new_fact_puts_the_note_in_the_queue():
    now = BEFORE + " The governing party chose a new presidential candidate at its congress in December."
    queue = watch.compare(NOTE, {TITLE: BEFORE}, {TITLE: now})
    assert [item["key"] for item in queue] == ["AGO-2027"]
    assert queue[0]["new"] == ["The governing party chose a new presidential candidate at its congress in December."]
    assert "AGO-2027" in watch.report(queue, 1)


def test_an_article_met_for_the_first_time_is_only_recorded_and_a_missing_one_is_said():
    assert watch.compare(NOTE, {}, {TITLE: BEFORE}) == []
    assert watch.compare(NOTE, {TITLE: BEFORE}, {TITLE: None})[0]["gone"] == [TITLE]


def test_elections_still_ahead_are_watched_and_past_ones_are_not():
    notes = watch.watched()
    assert {"AGO-2027", "FRA-2027", "US-2028-HOUSE", "SRB-2026-president"} <= set(notes)
    assert not {"BRA-2026", "GBR-2024", "US-2026-SENATE"} & set(notes)

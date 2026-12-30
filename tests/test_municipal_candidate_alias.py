"""A recorded alias must not pull a source's vote away from the candidate its own spelling already names."""
from types import SimpleNamespace

from ingestion.municipal_expansion import RaceMatcher


def _matcher(aliases):
    matcher = RaceMatcher.__new__(RaceMatcher)
    matcher.aliases = aliases
    return matcher


def _race(*names):
    candidates = [SimpleNamespace(id=i, name=name, withdrawn=False, result_snapshots=[]) for i, name in enumerate(names, 1)]
    return SimpleNamespace(candidates=candidates, election_type=SimpleNamespace(value="GENERAL"))


ALIAS = {"robert w fioretti": "Bob Fioretti"}


def test_own_spelling_wins_over_alias():
    assert _matcher(ALIAS).candidate(_race("Bob Fioretti", "Robert Fioretti"), "Robert W. Fioretti").name == "Robert Fioretti"


def test_alias_used_when_the_spelling_names_nobody():
    assert _matcher(ALIAS).candidate(_race("Bob Fioretti", "Kwame Raoul"), "Robert W. Fioretti").name == "Bob Fioretti"

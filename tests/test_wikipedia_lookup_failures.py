"""The shared Wikipedia lookups raise when there is no answer, so a party builder keeps its file instead of writing grey colours over it (offline)."""
import pytest

from ingestion import build_italy_parties as wiki


class _Reply:
    def __init__(self, status, body=None):
        self.status_code, self._body = status, body

    def json(self):
        return self._body


def _answers(monkeypatch, reply):
    monkeypatch.setattr(wiki.requests, "get", lambda *a, **k: reply)
    monkeypatch.setattr(wiki.time, "sleep", lambda s: None)


@pytest.mark.parametrize("reply", [_Reply(429), _Reply(200, {"error": {"code": "ratelimited"}})])
def test_no_answer_raises(monkeypatch, reply):
    _answers(monkeypatch, reply)
    for lookup in (wiki.party_colors, wiki.article_texts):
        with pytest.raises(RuntimeError):
            lookup(["One", "Two"])


def test_no_colour_for_any_of_several_parties_raises(monkeypatch):
    _answers(monkeypatch, _Reply(200, {"expandtemplates": {"wikitext": "0|\n1|"}}))
    with pytest.raises(RuntimeError):
        wiki.party_colors(["One", "Two"])


def test_colours_are_read(monkeypatch):
    _answers(monkeypatch, _Reply(200, {"expandtemplates": {"wikitext": "0|&#35;009F4F\n1|"}}))
    assert wiki.party_colors(["One", "Two"]) == {"One": "#009F4F"}

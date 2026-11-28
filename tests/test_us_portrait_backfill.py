"""The identity gate of ingestion/us_portrait_backfill: a photo is only ever attached to the right person. Offline: the Wikidata calls are replaced by fixtures."""
import pytest

from ingestion import us_portrait_backfill as b


def person(name="Seth Magaziner", state="RI", family="DEM", names=None):
    return {"state": state, "family": family, "names": names or [name], "display": name}


def item(qid, *, label, p31=("Q5",), p27=("Q30",), p102=("Qdem",), p39=("Qtreas",), dead=False, image=True, description="American politician"):
    def snak(ids):
        return [{"mainsnak": {"datavalue": {"value": {"id": i}}}} for i in ids]
    claims = {"P31": snak(p31), "P27": snak(p27), "P102": snak(p102), "P39": snak(p39)}
    if dead:
        claims["P570"] = [{"mainsnak": {}}]
    if image:
        claims["P18"] = [{"mainsnak": {"datavalue": {"value": "A.jpg"}}}]
    return qid, label, {"claims": claims, "descriptions": {"en": {"value": description}}}


LABELS = {"Qdem": "Democratic Party", "Qrep": "Republican Party", "Qtreas": "Rhode Island General Treasurer", "Qusrep": "member of the U.S. House of Representatives", "Q30": "United States of America"}


def run_identify(monkeypatch, who, items):
    monkeypatch.setattr(b.portrait_sources, "search_people", lambda name, limit=8: [{"qid": q, "label": label, "description": ""} for q, label, _ in items])
    monkeypatch.setattr(b, "_claims", lambda qids: {q: e for q, _, e in items if q in qids})
    monkeypatch.setattr(b, "_labels", lambda qids: {q: LABELS.get(q, "") for q in qids})
    return b.identify(who)


def test_a_matching_politician_with_party_and_state_evidence_is_accepted(monkeypatch):
    qid, evidence = run_identify(monkeypatch, person(), [item("Q1", label="Seth Magaziner")])
    assert qid == "Q1" and "Rhode Island" in evidence


@pytest.mark.parametrize("kw, why", [
    ({"dead": True}, "a historical namesake is never a candidate"),
    ({"p27": ("Q145",)}, "a politician of another country"),
    ({"p102": ("Qrep",)}, "the other party"),
    ({"p102": ()}, "no party on record cannot confirm a Democrat"),
    ({"p39": ("Qusrep",)}, "no evidence that this person has anything to do with the candidate's state"),
    ({"image": False}, "no portrait on Commons"),
    ({"p31": ("Q15632617",)}, "not a human"),
])
def test_anything_short_of_full_evidence_is_refused(monkeypatch, kw, why):
    qid, reason = run_identify(monkeypatch, person(), [item("Q1", label="Seth Magaziner", **kw)])
    assert qid is None, why


def test_two_people_who_both_pass_are_ambiguous_not_guessed(monkeypatch):
    qid, reason = run_identify(monkeypatch, person(), [item("Q1", label="Seth Magaziner"), item("Q2", label="Seth Magaziner")])
    assert qid is None and "ambiguous" in reason


def test_a_different_person_with_a_similar_name_is_not_accepted(monkeypatch):
    qid, reason = run_identify(monkeypatch, person(), [item("Q9", label="Seth Magazine"), item("Q8", label="Sarah Magaziner")])
    assert qid is None


def test_nicknames_and_middle_names_match_but_other_first_names_do_not():
    assert b.label_matches("Jack Reed", ["John F. Reed", "Jack Reed"])
    assert b.label_matches("Gabe Amo", ["Gabriel Amo"])
    assert b.label_matches("Gregg Amore", ["Gregg M. Amore"])
    assert not b.label_matches("Jim Reed", ["John F. Reed"])
    assert not b.label_matches("Jack Reid", ["John F. Reed"])


def test_party_tags_in_ballot_names_and_placeholders():
    assert b.clean_name("John F. Reed (DEM)") == "John F. Reed"
    assert b.clean_name("Michael Bahry (Ind)") == "Michael Bahry"
    assert b.needs_photo(None) and b.needs_photo("") and b.needs_photo("https://upload.wikimedia.org/x.png") and b.needs_photo("https://x/3x4.svg")
    assert not b.needs_photo("/static/images/candidates/1.png") and not b.needs_photo("/static/images/portraits/Q1.png")
    assert b.party_family("DEMOCRAT") == "DEM" and b.party_family("Republican") == "REP" and b.party_family("IND") == "OTHER"


# ---- the defect check on a finished cutout ------------------------------------------------------------------------------------------------------------------------
def _canvas(draw):
    from PIL import Image, ImageDraw

    im = Image.new("RGBA", (512, 256), (0, 0, 0, 0))
    draw(ImageDraw.Draw(im))
    return im


def test_a_clean_single_subject_has_no_stray_fragment_issue():
    from ingestion.portrait_pipeline import stray_fragment_issues

    assert stray_fragment_issues(_canvas(lambda d: d.ellipse([180, 20, 330, 256], fill=(200, 150, 120, 255)))) == []


def test_a_leftover_backdrop_patch_beside_the_subject_is_refused():
    from ingestion.portrait_pipeline import stray_fragment_issues

    def draw(d):
        d.ellipse([260, 20, 400, 256], fill=(200, 150, 120, 255))
        d.rectangle([110, 10, 190, 220], fill=(40, 90, 170, 255))              # a flag fragment, disconnected from the head

    assert any("disconnected fragment" in i for i in stray_fragment_issues(_canvas(draw)))


def test_a_haze_of_half_transparent_backdrop_is_refused():
    from ingestion.portrait_pipeline import stray_fragment_issues

    def draw(d):
        d.ellipse([260, 20, 400, 256], fill=(200, 150, 120, 255))
        d.rectangle([180, 10, 259, 200], fill=(40, 90, 170, 120))              # connected to the head but half-transparent

    assert any("half-transparent" in i for i in stray_fragment_issues(_canvas(draw)))

from app.services import connecticut_client

# The real shape of the 2026 Secretary of the State race: one candidate nominated by three parties is listed three times, once per line.
CANDIDATES = {
    "43488": {"NM": "Stephanie Thomas", "P": "1"},
    "44300": {"NM": "Stephanie Thomas", "P": "12"},
    "44301": {"NM": "Stephanie Thomas", "P": "3"},
    "43812": {"NM": "Peter Lumaj", "P": "6"},
}
VOTES = [
    {"43488": {"V": "748606", "TO": "58.78%"}},
    {"43812": {"V": "465609", "TO": "36.56%"}},
    {"44300": {"V": "33673", "TO": "2.64%"}},
    {"44301": {"V": "25690", "TO": "2.02%"}},
]


def totals(results):
    return {r.name: (r.votes, round(r.vote_pct, 4)) for r in results}


def test_cross_endorsed_party_lines_are_added_together_statewide():
    results = connecticut_client.statewide_results({"9": VOTES}, {"9": "774 of 774 (100%)"}, CANDIDATES, "9")
    assert len(results) == 2
    assert totals(results) == {"Stephanie Thomas": (807969, 0.6344), "Peter Lumaj": (465609, 0.3656)}


def test_cross_endorsed_party_lines_are_added_together_by_town():
    towns = connecticut_client.town_results({"1": {"9": VOTES}}, {"1": "Andover"}, CANDIDATES, "9")
    assert totals(towns["Andover"])["Stephanie Thomas"][0] == 807969
    assert len(towns["Andover"]) == 2

"""The header-driven reader for upcoming legislative elections' polling tables (app/services/legislature_polling_client.py), on small made-up tables."""
from datetime import date

from app.services import legislature_polling_client as client
from app.services import upcoming_president_polling_client as president

TABLE = """==Opinion polls==
{| class="wikitable"
! colspan="10" | Voting intention
|-
! rowspan="2" | Polling firm
! rowspan="2" | Dates conducted
! rowspan="2" | Source
! [[Europe Now|PES]]
! colspan="2" |ES
! rowspan="2" | Others
! rowspan="2" | Sample size
! rowspan="2" | Lead
|-
! style="background:red"|
! [[Social Democrats of Montenegro|SD]]
! [[Social Democratic Party of Montenegro|SDP]]
|-
| Firm A
| {{opmdrts|28|14|Sep|2026|year}}
| <ref>{{cite web |url=https://example.org/a |title=A}}</ref>
| '''40%'''
| colspan="2" | 7.5
| 1
| 1,000
| 30
|-
| Firm B
| 25 Nov–2 Dec 2026
| <ref name="x" />
| 38
| 4
| –
| 2
| 800
| 30
|-
| Firm C
| Oct 2026
|
| 38
| 4
| 3
| 2
| 800
| 30
|-
| [[2023 Montenegrin parliamentary election|2023 election]]
| 11 Jun 2023
|
| 25
| 3
| 3
| 2
|
| 1
|}
==Notes==
"""


def test_last_day_reads_every_date_form_and_assumes_none():
    assert client.last_day("{{opdrts|9|28|October|2026|year}}") == date(2026, 10, 28)
    assert client.last_day("{{opdrts|29|August|2|September|2026}}") == date(2026, 9, 2)
    assert client.last_day("{{opmdrts|28|14|Sep|2026|year}}") == date(2026, 9, 14)
    assert client.last_day("Oct 15-16, 2026") == date(2026, 10, 16)
    assert client.last_day('data-sort-value="2026-09-07" | September 16–28, 2026') == date(2026, 9, 28)
    assert client.last_day("25 Nov–2 Dec 2026") == date(2026, 12, 2)
    assert client.last_day("Oct 2026") is None


def test_columns_joint_lists_and_rows():
    polls = client.parse_header_driven(TABLE, "montenegro", today=date(2026, 12, 7))
    assert [(p.pollster, p.field_date, p.sample_size) for p in polls] == [("Firm A", date(2026, 9, 14), 1000), ("Firm B", date(2026, 12, 2), 800)]
    assert polls[0].party_pct == {"Europe Now": 40.0, "ES": 7.5}                    # one figure for the joint list
    assert polls[1].party_pct == {"Europe Now": 38.0, "Social Democrats of Montenegro": 4.0}      # a dash is "not polled", never zero
    assert polls[0].source_url == "https://example.org/a"
    assert polls[1].source_url.startswith("https://en.wikipedia.org/wiki/")


def test_party_targets_names_members_and_the_joint_list():
    targets = client.party_targets(TABLE, "montenegro")
    assert targets["Europe Now"] == "PES" and targets["ES"] == "ES" and targets["Social Democratic Party of Montenegro"] == "SDP"


PRESIDENT = """==Opinion polls==
{| class="wikitable"
! rowspan="2" | Polling firm
! rowspan="2" | Date of polling
! rowspan="2" | Ref.
! [[William Ruto|Ruto]]
! {{small|Neto<br />Bran}}
! {{vert header|[[Yahya Sinwar]] †}}
! rowspan="2" | Others
! rowspan="2" | Sample size
! rowspan="2" | Margin<br />{{efn|[[Interactive voice response|IVR]]}}
|-
! style="background:#112233"|
! style="background:#445566"|
! style="background:#778899"|
|-
| Firm A
| 26 Oct-5 Nov 2026
| <ref>{{cite web |url=https://example.org/p}}</ref>
| '''31.0'''
| 9%
| 4
| 5
| ''2,036''
| 2.2
|}
"""


def test_presidential_columns_are_the_living_people_named():
    polls, colours = president.parse_polls(PRESIDENT, "kenya", today=date(2026, 12, 7))
    assert [(p.pollster, p.field_date, p.sample_size, p.party_pct) for p in polls] == [("Firm A", date(2026, 11, 5), 2036, {"William Ruto": 31.0, "Neto Bran": 9.0})]
    assert colours.get("William Ruto") in (None, "#112233")

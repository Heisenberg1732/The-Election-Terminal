"""A real, condensed excerpt of English Wikipedia's own "2026 Algerian
parliamentary election" wikitext (confirmed live 2026-09-15) -- trimmed
to a handful of real parties, but keeping every real structural quirk
the real parser has to handle: a real {{ill|...}} interlanguage-linked
leader with no English article yet, a real literal "New" last_election/
seat-change value, a real "–" (en dash) used both as a minus sign
(seat-change) and as a real blank/no-leader placeholder (Independents),
and the real trailing party24 "Other parties and independent lists"
aggregate bucket that isn't a real distinct party at all.
"""

ALGERIA_WIKITEXT = """{{Short description|none}}
{{Infobox legislative election
| country = Algeria
| election_date = 2 July 2026
| majority_seats = 204
| turnout = 20.88%  ({{decrease}} 2.11[[Percentage point|pp]])

| party1 = National Liberation Front (Algeria)
| party_leader1 = [[Abdelkrim Benmbarek]]
| percentage1 = 17.57
| last_election1 = 98
| seats1 = 91

| party4 = Movement of Society for Peace
| party_leader4 = {{ill|Abdelaali Hassani Cherif|fr}}
| percentage4 = 10.30
| last_election4 = 65
| seats4 = 43

| party7 = Socialist Forces Front
| party_leader7 = Youcef Aouchiche
| percentage7 = 2.29
| last_election7 = New
| seats7 = 12

| party23 = Independents
| party_leader23 = –
| percentage23 = 5.69
| last_election23 = 84
| seats23 = 33
}}{{Politics of Algeria}}

Parliamentary elections were held in [[Algeria]] on 2 July 2026.

==Results==
{{Election results
|party1=[[National Liberation Front (Algeria)|National Liberation Front]]|votes1=736395|seats1=91|sc1=–7
|party4=[[Movement of Society for Peace]]|votes4=431743|seats4=43|sc4=–22
|party7=[[Socialist Forces Front]]|votes7=96111|seats7=12|sc7=New
|party23=Minor independent lists that won seats|votes23=238293|seats23=33|sc23=–51|colour23={{party colour|Independent politician}}
|party24=Other parties and independent lists|votes24=308467|seats24=0|sc24=–|colour24=#eeeeee

|total_sc=0
|valid=4190511
|invalid=972319
|electorate=24727041
|source=
}}

==References==
{{reflist}}
"""

"""A real, condensed excerpt of English Wikipedia's own "2026 Moroccan
general election" wikitext (confirmed live 2026-09-15) -- trimmed to a
handful of real parties, but keeping every real structural quirk the
real parser has to handle: the infobox/results-template party-numbering
mismatch (Constitutional Union is real party7 in the infobox but real
party6 in the results template here too, matching the real page), a
real leader with no wikilink (Mohamed Joudar), a real collective-
leadership party, a real {{ill|...}} interlanguage link, a real nested
{{party colour|...}} template inside a colourN= param, and the real
currently-blank votes/seats placeholders.
"""

MOROCCO_WIKITEXT = """{{Short description|General elections in Morocco in 2026}}
{{Infobox legislative election
| country = Morocco
| election_date = 23 September 2026
| majority_seats = 198
| party1 = National Rally of Independents
| leader1 = [[Mohamed Chaouki]]
| last_election1 = 34
| party2 = Authenticity and Modernity Party
| leader2 = [[Fatima Ezzahra El Mansouri]]
| last_election2 = 87
| party6 = [[Party of Progress and Socialism|PPS]]
| leader6 = [[Nabil Benabdallah]]
| last_election6 = 22
| party7 = Constitutional Union (Morocco)
| leader7 = Mohamed Joudar
| last_election7 = 18
| party11 = [[Left Alliance (Morocco)|Yassar]]
| leader11 = ''Collective leadership''
| last_election11 = 2
| current_seats1 = 102
| current_seats2 = 87
| current_seats6 = 22
| current_seats7 = 18
| current_seats11 = 2
}}{{Politics of Morocco}}

General elections are scheduled to be held in [[Morocco]] on 23 September 2026.

==Results==
{{Election results
|firstround=Regional lists |secondround=Local lists

|party1=[[National Rally of Independents]] |votes1= |seats1= |votes1_2= |seats1_2= |totseats1= |sc1=
|party2= [[Authenticity and Modernity Party]] |votes2= |seats2= |votes2_2= |seats2_2= |totseats2= |sc2=
|party6=[[Constitutional Union (Morocco)|Constitutional Union]] |votes6= |seats6= |votes6_2= |seats6_2= |totseats6= |sc6=
|party7=[[Party of Progress and Socialism]] |votes7= |seats7= |votes7_2= |seats7_2= |totseats7= |sc7=
|party9=[[Left Alliance (Morocco)|Left Alliance]] |votes9= |seats9= |votes9_2= |seats9_2= |totseats9= |sc9=
|party16=Equity Party |colour16={{party colour|Equity Party (Morocco)}} |votes16= |seats16= |votes16_2= |seats16_2= |totseats16= |sc16=
|party19={{ill|Moroccan Greens Party|fr|Parti de la gauche verte (Maroc)}} |votes19= |seats19= |votes19_2= |seats19_2= |totseats19= |sc19=

|electorate=15801162 |electorate2=15801162
|total_sc=0
|source=
}}

==References==
{{reflist}}
"""

MOROCCO_WIKITEXT_WITH_RESULTS = MOROCCO_WIKITEXT.replace(
    "|party1=[[National Rally of Independents]] |votes1= |seats1= |votes1_2= |seats1_2= |totseats1= |sc1=",
    "|party1=[[National Rally of Independents]] |votes1=3,900,000 |seats1=28 |votes1_2=4,100,000 |seats1_2=75 |totseats1=103 |sc1=1",
)

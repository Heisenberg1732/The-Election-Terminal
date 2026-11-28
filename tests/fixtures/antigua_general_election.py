"""A real, condensed excerpt of English Wikipedia's own "2026 Antiguan
general election" wikitext (confirmed live 2026-09-15) -- trimmed to a
handful of real constituencies, but keeping every real structural quirk
the real parser has to handle: a real plain (non-template) "By
constituency" wikitable with fixed party columns, a real '''bold''' cell
marking that row's own real winner, a real "–" (en dash) cell for a
party that didn't contest that real constituency, a real piped
wikilink ("[[St. George (constituency)|St. George]]") whose own real
"|" must not be confused with the cell's own real style="..." | prefix,
and a real {{Infobox election}} block carrying each of the real top 3
parties' own real current leader (party1=ABLP/party2=UPP/party3=BPM in
both real blocks here, confirmed live) -- the real 4th row
(Independents) has no real leaderN entry of its own at all.
"""

ANTIGUA_WIKITEXT = """{{Short description|General election in Antigua and Barbuda}}
{{Infobox election
| party1 = Antigua and Barbuda Labour Party
| leader1 = [[Gaston Browne]]
| party2 = United Progressive Party
| leader2 = [[Jamale Pringle]]
| party3 = Barbuda People's Movement
| leader3 = [[Trevor Walker]]
}}

Parliamentary elections were held in [[Antigua and Barbuda]] on 30 April 2026.

== Results ==
{{Election results
| party1 = [[Antigua and Barbuda Labour Party]]
| votes1 = 23818
| seats1 =15
| sc1    =+6
| party2 = [[United Progressive Party]]
| votes2 = 14614
| seats2 =1
| sc2    =–5
| party3 = [[Barbuda People's Movement]]
| votes3 = 616
| seats3 =1
| sc3    =0
| party4 = [[Independent politician|Independents]]
| votes4 = 135
| seats4 =0
| sc4    =–1
| total_sc = 0
| invalid = 332
| electorate = 63313
| source = [https://abec.gov.ag/elections_2026/ Electoral Commission]
}}

=== By constituency ===

{| class="wikitable sortable" style="text-align:right;"
|-
! rowspan="2" style="text-align:left;" | Constituency
! colspan="2" style="border-bottom:5px solid #E32636;" | ABLP
! colspan="2" style="border-bottom:5px solid #000066;" | UPP
! colspan="2" style="border-bottom:5px solid #FFD700;" | BPM
! colspan="2" style="border-bottom:5px solid #BEBEBE;" | Ind
! rowspan="2" | Total
|-
! Votes !! %
! Votes !! %
! Votes !! %
! Votes !! %
|-
| style="text-align:left;" | [[All Saints East & St. Luke]]
| 1,239 || 46.90
| '''1,403''' || '''53.10'''
| – || –
| – || –
| 2,642
|-
| style="text-align:left;" | [[Barbuda (constituency)|Barbuda]]
| 391 || 38.83
| – || –
| '''616''' || '''61.17'''
| – || –
| 1,007
|-
| style="text-align:left;" | [[St. George (constituency)|St. George]]
| '''2,198''' || '''60.80'''
| 1,359 || 37.59
| – || –
| 58 || 1.61
| 3,615
|-
! style="text-align:left;" | Total
! 23,818 !! 60.79
! 14,614 !! 37.30
! 616 !! 1.57
! 135 !! 0.34
! 39,183
|-
| colspan="10" style="text-align:left;" | Source: [https://abec.gov.ag/elections_2026/ Electoral Commission]
|}

== References ==
{{reflist}}
"""

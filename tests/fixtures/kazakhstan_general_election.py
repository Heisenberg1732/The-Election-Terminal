"""A real, condensed excerpt of English Wikipedia's own "2026 Kazakh
legislative election" wikitext (confirmed live 2026-09-15) -- trimmed
to a handful of real regions, but keeping every real structural quirk
the real parser has to handle: a real "row8=" (not "party8=") informal
"Against all" ballot-option entry with no real seats/sc fields of its
own, a real {{Nowrap|...}} name-cell wrapper (Qyzylorda Region), real
percent-sign-suffixed vote-share cells (unlike Antigua's own bare-
number cells), the real final "sortbottom" nationwide total row
(marked by a real {{flag|Kazakhstan}} template) that must never be
read as a real 21st region, and a real {{Infobox election}} block
carrying real leader1/leader2/leader4 for Ädilet/Auyl/Aq Jol (matching
that same real block's own real numbering gap -- leader3 belongs to
Respublica, trimmed out of this real condensed fixture along with
party3 itself).
"""

KAZAKHSTAN_WIKITEXT = """{{Short description|Legislative election in Kazakhstan}}
{{Infobox election
| party1 = Ädilet
| leader1 = [[Aibek Dädebai]]
| party2 = Auyl
| leader2 = [[Qairat Aituğanov]]
| party4 = Aq Jol
| leader4 = [[Dania Espaeva]]
}}

Elections to the [[Kurultai (Kazakhstan)|Kurultai]] were held in [[Kazakhstan]] on 23 August 2026.

== Results ==
{{Election results
|party1=[[Ädilet (political party)|Ädilet]]|votes1=6528948|seats1=110|sc1=New
|party2=[[Auyl]]|votes2=574621|seats2=10|sc2=+2
|party4=[[Aq Jol]]|votes4=478083|seats4=8|sc4=+2
|row8=[[None of the above|Against all]]|votes8=230446
|total_sc=+47
|invalid=177606
|electorate=12623289
|source=[https://www.election.gov.kz/rus/news/releases/index.php?ID=10586 CEC]
}}

=== Results by region ===
<div style="overflow:auto;">
{| class="wikitable sortable mw-collapsible" style="text-align:center; font-size:90%; line-height:14px;"
|+Party list vote share by region
! rowspan="3" |[[Regions of Kazakhstan|Region]]
! rowspan="3" |Registered voters
! rowspan="3" |Turnout (%)
! colspan="2" |[[Ädilet (political party)|Ädilet]]
! colspan="2" |[[Auyl]]
! colspan="2" |[[Respublica (Kazakh political party)|Respublica]]
! colspan="2" |[[Aq Jol]]
! colspan="2" |[[Nationwide Social Democratic Party|JSDP]]
! colspan="2" |[[People's Party of Kazakhstan|QHP]]
! colspan="2" |[[Baytaq]]
! colspan="2" rowspan="2" |Against all
! rowspan="3" |Invalid/<br>blank
|-
! colspan="2" style="background:#A092CE;" |
! colspan="2" |
! colspan="2" |
! colspan="2" |
! colspan="2" |
! colspan="2" |
! colspan="2" |
|-
!Votes
! %
!Votes
! %
!Votes
! %
!Votes
! %
!Votes
! %
!Votes
! %
!Votes
! %
!Votes
! %
|- align="right"

| align="left" |[[Abai Region]]
| align="center" |402,920
| align="right" | 81.26%
| style="background:#A092CE;" | '''247,657'''
| style="background:#A092CE;" | '''76.71%'''
| 17,964
| align="right" | 5.56%
| 6,346
| align="right" | 1.97%
| 15,365
| align="right" | 4.76%
| 14,665
| align="right" | 4.54%
| 8,437
| align="right" | 2.61%
| 6,581
| align="right" | 2.04%
| 5,850
| align="right" | 1.81%
| align="right" | 4,544
|- align="right"

| align="left" |{{Nowrap|[[Kyzylorda Region|Qyzylorda Region]]}}
| align="center" |501,098
| align="right" | 90.62%
| style="background:#A092CE;" | '''334,937'''
| style="background:#A092CE;" | '''75.09%'''
| 24,385
| align="right" | 5.47%
| 21,009
| align="right" | 4.71%
| 11,745
| align="right" | 2.63%
| 25,074
| align="right" | 5.62%
| 15,176
| align="right" | 3.40%
| 5,986
| align="right" | 1.34%
| 7,742
| align="right" | 1.74%
| align="right" | 8,025
|- class="sortbottom" bgcolor="#EBECF0" align="right"

| bgcolor="#EBECF0" align="left" |{{Nowrap|'''{{flag|Kazakhstan}}'''}}
| align="center" |'''12,623,289'''
| '''74.08%'''
| '''6,528,948'''
| '''69.82%'''
| '''574,621'''
| '''6.14%'''
| '''509,631'''
| '''5.11%'''
| '''548,272'''
| '''5.86%'''
| '''469,058'''
| '''5.02%'''
| '''285,395'''
| '''3.05%'''
| '''97,751'''
| '''1.05%'''
| '''230,446'''
| '''2.67%'''
| '''177,616'''
|}
</div>

== References ==
{{reflist}}
"""

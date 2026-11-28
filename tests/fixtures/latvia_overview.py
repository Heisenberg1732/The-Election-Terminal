"""Excerpt of the English Wikipedia article "2026 Latvian parliamentary election": the Parties > Overview table
(fetched 2026-10-19), used to test ingestion/build_latvia_results.py's party/leader parsing."""

LATVIA_OVERVIEW_WIKITEXT = r"""=== Overview ===
The table below presents parties and party alliances participating in the 2026 election.
{| class="wikitable sortable"
! colspan="3" rowspan="2" |Name
! rowspan="2" |Ideology
! rowspan="2" |PM candidate
! rowspan="2" |Leader(s)
! colspan="2" |2022 result
! rowspan="2" |Seats at dissolution
|-
!Votes (%)
!Seats
|-
! style="background-color:{{party color|New Unity}}" |<br />
| style="text-align:center;" |'''JV'''
|[[New Unity]]<br><small>''Jaunā Vienotība''</small>
|[[Liberalism in Latvia|Liberalism]]<br>[[Liberal conservatism]]<br>[[Civic nationalism]]
|[[Arvils Ašeradens]]
|[[Evika Siliņa]]
|19.2%
|{{Composition bar|26|100|{{party color|New Unity}}}}
|{{Composition bar|25|100|{{party color|New Unity}}}}
|-
! style="background-color:{{party color|Union of Greens and Farmers}}" |<br />
| style="text-align:center;" |'''ZZS'''
|[[Union of Greens and Farmers]]<br><small>''Zaļo un zemnieku savienība''</small>
|[[Agrarianism]]<br>[[Conservatism]]
|[[Viktors Valainis]]
|[[Armands Krauze]]
|12.6%
|{{Composition bar|16|100|{{party color|Union of Greens and Farmers}}}}
|{{Composition bar|16|100|{{party color|Union of Greens and Farmers}}}}
|-
! style="background-color:{{party color|United List}}" |<br />
| style="text-align:center;" |'''AS'''
|[[United List]]{{efn|includes [[Izaugsme]] candidates}} <br><small>''Apvienotais saraksts''</small>
|[[Regionalism (politics)|Regionalism]]<br>[[Green conservatism]]
|[[Andris Kulbergs]]
|[[Edvards Smiltēns]]<br>[[Edgars Tavars]]
|11.1%
|{{Composition bar|15|100|{{party color|United List}}}}
|{{Composition bar|12|100|{{party color|United List}}}}
|-
! style="background-color:{{party color|National Alliance (Latvia)}}" |<br />
| style="text-align:center;" |'''NA'''
|[[National Alliance (Latvia)|National Alliance]]<br><small>''Nacionālā apvienība''</small>
|[[National conservatism]]<br>[[Economic liberalism]]
| colspan="2" style="text-align:center;" |[[Ilze Indriksone]]
|9.4%
|{{Composition bar|13|100|{{party color|National Alliance (Latvia)}}}}
|{{Composition bar|12|100|{{party color|National Alliance (Latvia)}}}}
|-
! style="background-color:{{party color|The Progressives (Latvia)}}" |<br />
| style="text-align:center;" |'''PRO'''
|[[The Progressives (Latvia)|The Progressives]]{{efn|includes [[Movement For!]], [[We – For Talsi and the Municipality]] and Platform ''Kopā Liepājai'' candidates}} <br><small>''Progresīvie''</small>
|[[Social democracy]]<br>[[Green politics]]
|[[Andris Šuvajevs]]
|[[Agnese Lāce]]<br>[[Andris Šuvajevs]]
|6.2%
|{{Composition bar|10|100|{{party color|The Progressives (Latvia)}}}}
|{{Composition bar|9|100|{{party color|The Progressives (Latvia)}}}}
|-
! style="background-color:{{party color|Latvia First}}" |<br />
| style="text-align:center;" |'''LPV'''
|[[Latvia First]]{{efn|includes [[Together for Latvia]] candidates}}<br><small>''Latvija pirmajā vietā''</small>
|[[National conservatism]]<br>[[Right-wing populism]]<br>[[Christian nationalism]]
| colspan="2" style="text-align:center;" |[[Ainārs Šlesers]]
|6.3%
|{{Composition bar|9|100|{{party color|Latvia First}}}}
|{{Composition bar|8|100|{{party color|Latvia First}}}}
|-
! style="background-color:{{party color|For Stability!}}" |<br>
| style="text-align:center;" |'''ST!'''
|[[For Stability!]]<br /><small>''Stabilitātei!''</small>
|[[Populism]]<br>[[Russians in Latvia|Russian minority politics]]
| colspan="2" style="text-align:center;" |Svetlana Čulkova
|6.9%
|{{Composition bar|11|100|{{party color|For Stability!}}}}
|{{Composition bar|4|100|{{party color|For Stability!}}}}
|-
! style="background-color:{{party color|For Latvia's Development}}" |<br />
| style="text-align:center;" |'''LA'''
|[[For Latvia's Development]]<br><small>''Latvijas attīstībai''</small>
|[[Classical Liberalism]]
| style="text-align: center;" |[[Ivars Ijabs]]
| style="text-align: center;" |[[Juris Pūce]]
|5%{{efn|as [[Development/For!]]}}
|{{Composition bar|0|100|{{party color|For Latvia's Development}}}}
|{{Composition bar|0|100|{{party color|For Latvia's Development}}}}
|-
! style="background-color:{{party color|Harmony Centre}}" |<br />
| style="text-align:center;" |'''SC'''
|[[Harmony Centre]]<br><small>''Saskaņas Centrs''</small>
|[[Social democracy]]<br>[[Russians in Latvia|Russian minority politics]]
| style="text-align: center;" |
| style="text-align: center;" |[[Jānis Urbanovičs]]
|4.9%{{efn|as [[Social Democratic Party "Harmony"|Harmony]]}}
|{{Composition bar|0|100|}}
|{{Composition bar|0|100|}}
|-
! style="background-color:{{party color|Platform 21}}" |<br />
| style="text-align:center;" |'''GS'''
|[[Platform 21|Gobzems' List]]<br><small>''Gobzema saraksts''</small>
|[[Populism]]
| colspan="2" style="text-align:center;" |[[Aldis Gobzems]]
|3.7%{{efn|as [[Platform 21|For Each and Every One]]}}
|{{Composition bar|0|100|}}
|{{Composition bar|0|100|}}
|-
! style="background-color:{{party color|Sovereign Power (Latvia)}}" |<br />
| style="text-align:center;" |'''SV–AJ'''
|{{ill|Sovereign Power–Alliance of Young Latvians|lv|Suverēnā vara/Apvienība Jaunlatvieši}}{{efn|includes [[Sovereign Power]], [[Alliance of Young Latvians]] and [[Latvian Russian Union]] candidates}} <br><small>''Suverēnā vara/Apvienība Jaunlatvieši''</small>
|[[Christian right]]<br>[[Russians in Latvia|Russian minority politics]]
| colspan="2" style="text-align:center;"|[[Julija Stepanenko|Jūlija Stepaņenko]]
|3.3%{{efn|as [[Sovereign Power (Latvia)|Sovereign Power]]}}
|{{Composition bar|0|100|}}
|{{Composition bar|0|100|}}
|-
! style="background-color:{{party color|New Conservative Party (Latvia)}}" |<br />
| style="text-align:center;" |'''JKP'''
|[[New Conservative Party (Latvia)|New Conservative Party]]<br><small>''Jaunā konservatīvā partija''</small>
|[[Liberal conservatism]]
| style="text-align: center;" |Jānis Citskovskis
| style="text-align: center;" |Sigords Stradiņš
|3.1%
|{{Composition bar|0|100|}}
|{{Composition bar|0|100|}}
|-
! style="background-color:{{party color|We Change the Rules}}" |<br />
| style="text-align:center;" |'''MMN'''
|[[We Change the Rules]]<br><small>''Mēs mainām noteikumus''</small>
|[[Electoral reform]]<br>[[Anti-immigration]]
| colspan="2" style="text-align: center;" |[[Alvis Hermanis]]
|1.8%{{efn|as [[We Change the Rules|Republic]]}}
|{{Composition bar|0|100|}}
|{{Composition bar|0|100|}}
|-
! style="background-color:{{party color|Rising Sun for Latvia}}" |<br />
| style="text-align:center;" |'''ASL'''
|[[Rising Sun for Latvia]]<br><small>''Austošā Saule Latvijai''</small>
|[[Ethnic nationalism]]<br>[[National conservatism]]<br>[[Right-wing antiglobalism|Antiglobalism]]
| colspan="2" style="text-align: center;" |[[Raivis Zeltīts]]
| colspan="2" |''did not exist''
|{{Composition bar|0|100|}}
|}

=== Party candidates ===
"""

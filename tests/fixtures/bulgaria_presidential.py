"""Excerpts of the English Wikipedia article "2026 Bulgarian presidential election" (fetched 2026-10-19): the registered candidates
table and the opinion polls table, for tests of app/services/bulgaria_client.py."""

CANDIDATES_WIKITEXT = r"""=== Registered candidates ===
Ten parties and 27 initiative committees submitted documents to participate in the elections for President and Vice President of the Republic on October 25, 2026. One party was denied registration, while another withdrew its registration. Three initiative committees were also denied registration. Consequently, a total of 32 participants remained registered: 8 parties and 25 initiative committees.<ref>{{Cite web |title=ЦИК: 27 инициативни комитета и 8 партии подадоха документи за президентския вот|url=https://darik.bg/cik-27-iniciativni-komiteta-i-8-partii-podadoha-dokumenti-za-prezidentskia-vot~543328.html|language=bg}}</ref> Of these, one party and three initiative committees did not nominate candidate pairs and one initiative committee was canceled by CEC; ultimately, 27 candidate pairs remained registered and participated in the draw to determine their ballot numbers on the unified ballot. A complete list of independent candidates and parties registered to contest in the election is presented below:<ref>{{Cite web |title=ДПС не номинира кандидат за президент|url=https://www.segabg.com/hot/category-bulgaria/dps-ne-nominira-kandidat-za-prezident|language=bg}}</ref>
{| class=wikitable style=text-align:center
! Ballot number
! colspan="2"| Candidate
! Experience
! Running mate
! Party
|-
|1
|colspan="2"|Georgi Dimov
|
|Dimitar Shivikov
|Independent
|-
|2
|colspan="2"|Rosen Milenov
|
|Ivan Ivanov
|Independent
|-
|3
|colspan="2"|Ivanka Tsvetanova-Petkova
|
|Panayot Kyuchukov
|Independent
|-
|4
|{{CSS image crop|Image = Andrey Gyurov (cropped).jpg |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Andrey Gyurov]]
|Caretaker [[Prime Minister of Bulgaria|Prime Minister]] (2026), vice-governor of the [[Bulgarian National Bank]] (2023–2026), [[National Assembly (Bulgaria)|MP]] (2021–2023)<ref>{{Cite web|title=Андрей Гюров обявява кандидатурата си за президент|url=https://eurocom.bg/2026/09/01/andrey-gyurov-obyavyava-kandidaturata-si-za-prezident/|website=[[:bg:Евроком|Eurocom]]|language=bg}}</ref>
|[[Georgi Kandev]]
|Independent{{efn|name="Gyurov"|Supported by [[We Continue the Change – Democratic Bulgaria|PP–DB]].<ref>{{Cite web|title=Лидерите на ПП и ДБ подкрепиха Гюров, партиите се събират за официално "Да"|url=https://dnes.dir.bg/politika/liderite-na-pp-i-db-podkrepiha-gyurov-partiite-se-sabirat-za-ofitsialno-da|language=bg}}</ref>}}
|-
|5
|colspan="2"|Yordan Maldzhanski
|
|Valentin Hristov
|Independent
|-
|6
|colspan="2"|Kamen Taskov
|
|Galya Ivanova
|Independent
|-
|7
|colspan="2"|Nako Stefanov
|
|Nina Lambova
|Independent
|-
|8
|colspan="2"|Metodi Bachvarov
|
|Lenin Stanoev
|Independent
|-
|9
|{{CSS image crop|Image = 
Ивайло Симеонов, кмет на община Елин Пелин, 2026.jpg
 |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|Ivaylo Simeonov
| Mayor of [[Elin Pelin Municipality]] (2015-present)
|Kosyo Stoychev
|Independent
|-
|10
|colspan="2"|Mariya Koleva
|
|Valeri Velkovski
|{{ill|Pravoto (political party)|bg|Правото|lt=Pravoto}}
|-
|11
|{{CSS image crop|Image = Костадин Костадинов снимка.jpg |bSize = 120|cWidth = 110|cHeight = 120|oTop = 0|oLeft = 0}}
|[[Kostadin Kostadinov (politician)|Kostadin Kostadinov]]
|[[National Assembly (Bulgaria)|MP]] (2021-present)
|[[Petar Volgin]]
|[[Revival (Bulgaria)|Revival]]
|-
|12
|{{CSS image crop|Image = Alexandar Tomov cskabg.jpg |bSize = 120|cWidth = 110|cHeight = 130|oTop = 0|oLeft = 0}}
|[[Aleksandar Tomov (politician)|Aleksandar Tomov]]
|[[Deputy Prime Minister of Bulgaria|Deputy Prime Minister]] (1990 – 1991), [[National Assembly (Bulgaria)|MP]] (1990-1994, 1997-2001)
|Aleksandar Garibov
|[[Bulgarian Social Democracy – EuroLeft|BSDE]]
|-
|13
|colspan="2"|Boris Anzov
|
|Branimir Michev
|Independent
|-
|14
|colspan="2"|Rumyana Chenalova
|
|Georgi Georgiev
|Independent
|-
|15
|colspan="2"|Lachezar Avramov
|
|Ivaylo Atanasov
|Independent
|-
|16
|colspan="2"|Ivo Lulchev
|
|Stefan Popov
|Independent
|-
|17
|{{CSS image crop|Image = Radostin Vasilev (45NS).png |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Radostin Vasilev]]
|Minister of Youth and Sport (2021-2022), [[National Assembly (Bulgaria)|MP]] (2021, 2022-2024, 2024-2026)
|Krasimir Manov
|[[Morality, Unity, Honour|MECh]]
|-
|18
|{{CSS image crop|Image = Ivan-Hristanov-MZH.jpg |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|Ivan Hristanov
|[[National Assembly (Bulgaria)|MP]] (2021-2023), leader of [[Единение|Edinenie]]
|Stoyanka Cherkezova
|Independent
|-
|19
|{{CSS image crop|Image = Ivelin Mihaylov (51NS).png |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Ivelin Mihaylov]]
|[[National Assembly (Bulgaria)|MP]] (2025)
|Yuliana Mateeva
|[[Velichie]]
|-
|20
|colspan="2"|Velichka Georgieva
|
|Rosen Ivanov
|Independent
|-
|21
|{{CSS image crop|Image = Volen_Siderov_ATAKA.jpg |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Volen Siderov]]
|[[National Assembly (Bulgaria)|MP]] (2005–2019), leader of [[Attack (political party)|Attack]]
|Slavcho Velkov
|Independent
|-
|22
|{{CSS image crop|Image = Nikolay Nenchev (43NS).png |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Nikolay Nenchev]]
|[[National Assembly (Bulgaria)|MP]] (2014), [[Ministry of Defence (Bulgaria)|Minister of Defence]] (2014-2017)
|Tsveta Kirilova
|[[Bulgarian Agrarian National Union|BZNS]]
|-
|23
|colspan="2"|Iskra Nedeva
|
|Stoyan Georgiev
|Independent
|-
|24
|{{CSS image crop|Image = Plamen Paskov.jpg|bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|Plamen Paskov
|
|Svetozar Saev
|Independent
|-
|25
|{{CSS image crop|Image = President Iliana Iotova (close crop).jpg |bSize = 120|cWidth = 110|cHeight = 150|oTop = 0|oLeft = 0}}
|[[Iliana Iotova]]
|[[President of Bulgaria]] (2026–present), [[Vice President of Bulgaria|Vice President]] (2017–2026), [[Member of the European Parliament|MEP]] (2007–2017), [[National Assembly (Bulgaria)|MP]] (2005–2007)
|Kiril Valchev
|Independent{{efn|name="Yotova"|Yotova is a member of the [[Bulgarian Socialist Party]], but her membership is "frozen" while she holds higher office.<ref>{{Cite web |title=Йотова е със „замразено“ членство в БСП|url=https://clubz.bg/177576|language=bg}}</ref> She is running as an independent and her candidacy is supported by [[Progressive Bulgaria]],<ref>{{Cite web |title=Заедно с коалиционните ни партньори решихме да подкрепим кандидатурата на Илияна Йотова, каза Румен Радев |url=https://www.bta.bg/bg/news/bulgaria/1174898-zaedno-s-koalitsionnite-ni-partnyori-reshihme-da-podkrepim-kandidaturata-na-iliy |access-date=2026-07-28 |website=www.bta.bg |language=bg}}</ref> [[BSP – United Left|BSP–OL]],<ref>{{Cite web |title="BSP will support the candidacy of Iliana Iotova for President"|url=https://trud.bg/a/articles/bsp-shte-izdigne-kandidaturata-na-iliana-i-tova-za-prezident|website=[[Trud (Bulgarian newspaper)|trud]]}}</ref> [[Stand Up.BG|ISBG]],<ref>{{Cite web |title=ISBG will support the candidacy of Iliana Iotova for President|url=https://euronews.bg/programs/мая-манолова-илияна-йотова-е-възможно/|website=[[Euronews Bulgaria (Bulgarian media)|euronews bulgaria]]|language=bg}}</ref> and [[IMRO – Bulgarian National Movement|VMRO-BND]]<ref>{{Cite web |title=ВМРО подкрепя Илияна Йотова за президент|url=https://news.bg/politics/vmro-podkrepya-iliyana-jotova-za-prezident.html|language=bg}}</ref>}}
|-
|26
|{{CSS image crop|Image = Boyan Rasate 2016.png |bSize = 120|cWidth = 110|cHeight = 120|oTop = 0|oLeft = 0}}
|Boyan Rasate
|Leader of [[Bulgarian National Union – New Democracy|BNS-ND]]
|Yordan Manasiev
|Independent
|-
|27
|colspan="2"|Ventsislav Angelov
|
|Atanas Stefanov
|{{ill|People's Party "Truth and Only the Truth"|bg|Народна партия „Истината и само истината“|lt=Truth and Only Truth}}
|-

|}

=== Declined to be candidates ===
"""

POLLS_WIKITEXT = r"""==Opinion polls==
The opinion poll results were recalculated from the original data by excluding undecided and non-voters. 

{| class="wikitable sortable" style="text-align:center; font-size:95%; line-height:16px;"
!rowspan=4|Polling firm
!rowspan=4|Fieldwork date
!rowspan=4|Sample
|-
! style="width:60px;" colspan=2 | [[File:President Iliana Iotova (close_crop).jpg|60x90px]]
! style="width:60px;" colspan=2 | [[File:Andrey Gyurov (cropped).jpg|60x90px]]
! style="width:60px;" | [[File:Костадин Костадинов снимка.jpg|60x90px]]
! style="width:60px;" | [[File:Radostin Vasilev (45NS).png|60x90px]] 
! style="width:60px;" | [[File:Ivelin Mihaylov (51NS).png|60x90px]]
! style="width:60px;" | [[File:Ivan-Hristanov-MZH.jpg|60x90px]]
! rowspan=3 class="unsortable" style="width:50px;" |[[List of political parties in Bulgaria|Others]]
! rowspan=3 class="unsortable" style="width:50px;" |[[None of the above|NOTA]]
!rowspan=3| Lead
|-
! data-sort-type="number" style="background:{{party color|Progressive Bulgaria}};"|
! data-sort-type="number" style="background:{{party color|BSP for Bulgaria}}"|
! data-sort-type="number" style="color:inherit;background:{{party color|We Continue the Change}}" |
! data-sort-type="number" style="color:inherit;background:{{party color|Democratic Bulgaria}}" |
! data-sort-type="number" style="background:{{party color|Revival (Bulgarian political party)}}"|
! data-sort-type="number" style="background:{{party color|Morality, Unity, Honour}};"|
! data-sort-type="number" style="background:{{party color|Velichie}};"|
! data-sort-type="number" style="background:#00976C"|
|-
!colspan=2 |[[Iliana Iotova|Iotova]]<br>{{small|[[Independent politician|Ind.]]}}{{efn|name="Yotova"}}
!colspan=2 |[[Andrey Gyurov|Gyurov]]<br>{{small|[[Independent politician|Ind.]]}}{{efn|name="Gyurov"}}
![[Kostadin Kostadinov (politician)|Kostadinov]]<br>{{small|[[Revival (Bulgarian political party)|Revival]]}}
![[Radostin Vasilev|Vasilev]]<br>{{small|[[Morality, Unity, Honour|MECh]]}}
![[Ivelin Mihaylov|Mihaylov]]<br>{{small|[[Velichie]]}}
![[Ivan Hristanov|Hristanov]]<br>{{small|[[Independent politician|Ind.]]}}{{efn|Supported by Edinenie}}
|-
|[https://dariknews.bg/novini/bylgariia/galyp-iotova-s-449-podkrepa-giurov-s-248-ochertava-se-balotazh-2468536 Gallup]
|26 Sept – 6 Oct 2026
|987
| style="background:#ED8294" colspan="2"|'''47.8'''<!-- This poll was recalculated from the original data to exclude undecided and non-voters -->
|style="background:#c6b3ff" colspan="2"|'''26.4'''
|11.6
|2.8
|1.7
|4.4
|4.9{{efn|Nikolay Nenchev - 2.2%, Ivaylo Simeonov - 1.8%, Others - 0.9%}}
|0.4
| class="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;"|21.4
|-
|[https://myara.bg/electoral-snapshot-beginning-october-1918/ Myara]
|26 Sept – 4 Oct 2026
|1,000
|style="background:#ED8294" colspan="2" |'''46.9'''
| style="background:#c6b3ff" colspan="2" |'''25.3'''
|8.8
|2.2
|4.2
|2.7
|7.6
|2.3
| class ="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;" | 21.6
|-
|[https://rctrend.bg/project/212997/ Trend]
|26 Sept – 2 Oct 2026
|1,003
|style="background:#ED8294" colspan="2" |'''47.8'''
| style="background:#c6b3ff" colspan="2" |'''24.6'''
|9.7
|4.6
|2.4
|1.9
|4.4
|4.6
| class ="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;" | 23.2
|-
|[https://alpharesearch.bg/post/1054-predizborni-naglasi-na-starta-na-kampaniata-za-prezidentski-izbori-2026.html Alpha Research]
|24 Sept – 1 Oct 2026
|1,000
|style="background:#ED8294" colspan="2" |'''44.5'''
| style="background:#c6b3ff" colspan="2" |'''26.1'''
|10.5
|2.5
|2.2
|3.4
|7.9{{efn|Nikolay Nenchev - 1.8%, Ivaylo Simeonov - 1.6%, Georgi Dimov - 0.9%, Others - 3.6%}}
|2.9
| class ="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;" | 18.4
|-
|[https://btvnovinite.bg/bulgaria/parvo-prouchvane-na-market-links-kakvi-sa-naglasite-predi-prezidentskite-izbori.html Market Links]
|26 – 29 Sept 2026
|1,006
| style="background:#ED8294" colspan="2"|'''51.6'''<!-- This poll was recalculated from the original data to exclude undecided and non-voters -->
|style="background:#c6b3ff" colspan="2"|'''27.5'''
|8.0
|2.0
|4.9
|1.1
|4.6
|{{sdash}}
| class="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;"|24.1
|-
|[https://dnes.dir.bg/na-fokus/sova-haris-jotova-valchev-50-2-gyurov-kandev-23-7-kostadinov-volgin-12-7 Sova Harris]
|23 – 28 Sept 2026
|1,000
| style="background:#ED8294" colspan="2"|'''50.2'''
|style="background:#c6b3ff" colspan="2"|'''23.7'''
|12.7
|{{sdash}}
|{{sdash}}
|{{sdash}}
|13.4
|{{sdash}}
| class="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;"|26.5
|-
|[https://epicenter.bg/article/-quot-Global-Metriks-quot--Iliyana-Yotova-tragva-kato-favorit-za-vota--izbiratelite-na-PB-ya-podkrepyat/427544/11/0 Global Metrics]{{efn|name=r|Generic candidates}}
|23 Jun – 11 Jul 2026
|1,503
| style="background:#B8C8C7"|'''39.7'''
|4.8
|colspan="2"|13.3
|5.5
|2.2
|{{sdash}}
|4.4
|30.0{{efn|GERB - 11.5%, DPS - 3.6%, Others - 14.9%}}
|{{sdash}}
| class="unsortable" style="background:{{party color|BSP for Bulgaria}}; color:white;"|26.4
|- style="background:#EFEFEF;"
|'''[[2026 Bulgarian parliamentary election|2026 Parliamentary election]]'''
|19 Apr 2026
| {{n/a}}
|style="background:#B8C8C7;"|'''43.9'''
|3.0
|colspan="2"|12.4
|4.2
|3.2
|3.1
|0.6
|31.8
| 1.5
| style="background:{{party color|Progressive Bulgaria}}; color:white;"| 30.7
|- style="background:#EFEFEF;"
|'''[[2021 Bulgarian general election|2021 Presidential election]]'''
|14 Nov 2021
| {{n/a}}
|colspan="3" style="background:#ED8294;"|'''49.4'''
|3.7
|3.9
|{{sdash}}
|{{sdash}}
|{{sdash}}
|40.8
|2.3
| style="background:{{party color|BSP for Bulgaria}}; color:white;"| 26.6
|-
|}

== Notes ==
"""

WIKITEXT = CANDIDATES_WIKITEXT + POLLS_WIKITEXT

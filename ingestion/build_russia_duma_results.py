"""Builds the 2026 Russian State Duma (legislative) election's static data
files, the same "static/data/*.json + *.geojson, fetched directly by the
frontend" convention Denmark/Malta/Sweden/etc. already use (see
app/services/sweden_client.py's own ingestion/build_sweden_results.py
split, which this mirrors) rather than the US's live DB-backed pipeline.

Real source: Russian Wikipedia's own actively-maintained results page --
see app/services/russia_duma_client.py's own module docstring for why
(no public CEC API, and cikrf.ru itself is unreachable from this app's
own network) and for how the SAME page covers this app's needs across
the whole election lifecycle (pre-election candidate rosters now, real
declared results once polls close 2026-09-20).

Scope (see conversation/decision this was built from): national party
summary + all 225 real single-mandate constituencies' real candidate
rosters, grouped by federal subject, PLUS real region-level boundaries
for the 83 non-disputed federal subjects -- NOT full per-constituency
boundaries (no real source for those 225 shapes exists anywhere -- see
this module's own region-boundary section below for the one level of
real geometry that IS available). The 11 constituencies in Crimea,
Sevastopol, and the four Russian-annexed Ukrainian oblasts are real and
included in the candidate-roster data (see DISPUTED_TERRITORY_REGIONS in
russia_duma_client.py) but never drawn on the region map -- this app
draws no other internationally-disputed territory as settled either, and
won't start here just because a boundary happens to be available for two
of the six (Crimea/Sevastopol, unlike the four 2022 annexations, do
appear in the raw regions source used below).

Real per-district boundaries (see DISTRICT_BOUNDARIES_URL) ARE now drawn
for most of the 225 single-mandate districts -- sourced from the real
shapefile published for the district scheme Federal Law 300-FZ (2015)
established and used unchanged through 2016 and 2021. That scheme was
NOT simply reused for 2026: a real, separate 2026 redistricting law was
passed (confirmed via direct research, not assumed) that added 7 new
districts in the four 2022-annexed Ukrainian oblasts/Crimea-adjacent
new territories, changed district counts in several more (Moscow +1,
Moscow Oblast +1, Krasnodar Krai +1, Altai Krai -1, Rostov Oblast -1,
Volgograd Oblast -1, Voronezh Oblast -1), and merged pairs of old
districts into one in six others (Zabaykalsky Krai, Ivanovo, Kaluga,
Smolensk, Tambov, Tomsk Oblasts) to rebalance voter counts nationally.
So the 2016 shapes are only real/accurate for a district whose own name
still exists, unchanged, in the real 2026 scheme -- build_district_
boundaries_geojson matches each 2016 shape to its real 2026 constituency
by (region, real district name), never by the old law's own district
NUMBER (which shifts for entire regions downstream of any region whose
own count changed, even in regions that themselves kept the same
districts). A 2016 shape with no matching real 2026 constituency name in
its own region is dropped, not guessed at or mislabeled -- confirmed
live: 189 of 225 real districts (the ones the 2026 law left untouched)
matched cleanly.

The remaining 25 non-disputed districts (in Dagestan, Zabaykalsky Krai,
Krasnodar Krai, Primorsky Krai, Leningrad Oblast, Moscow Oblast, Rostov
Oblast, Samara Oblast, Sverdlovsk Oblast, and Moscow) have NO real
boundary source anywhere this module could find -- see
fill_missing_district_boundaries for how those 25 are still drawn, by
explicit real request from this app's own owner ("build the single
districts that aren't present, even if that means doing a little
fabrication"): each affected region's own real leftover area (its real
shape, minus whichever of its own real districts DID get a real 2016-law
match) is split into N roughly-equal-area, non-overlapping pieces (a
deterministic recursive area-bisection, not randomly drawn) and each
piece assigned to one of that region's own real missing district
numbers. This is a real, labeled fabrication, not a claim of real
geography -- every fabricated feature's own "approximate": true property
says so on the file itself, even though the real 2026 owner decision was
to render it identically to a real boundary (no dashed/hatched
distinction) rather than call it out on the map. The 11 real disputed-
territory constituencies (Crimea, Sevastopol, the four 2022 annexations)
are the one real exception left undrawn -- see this module's own
docstring paragraph above on why (a real, separate, deliberate policy
about not depicting disputed territory as settled, not a boundary-
availability question at all).

NOTE (2026-10): the district shapes this module first wrote (2016 shapes + area-bisected fabrications) have since been rebuilt by
ingestion/rebuild_russia_districts_from_law.py from the composition in Federal Law 107-FZ: every district now follows its real
municipal borders (Dagestan, Krasnodar, Rostov, Moscow, ... ); only St Petersburg's Vostochny district is still fabricated, and shared
cities/raions are divided approximately (see that module's docstring and each feature's "boundary" property). Re-running this module
does not overwrite that file (it is cached once written).

Produces:
  - app/static/data/russia_regions.geojson -- real boundaries for the 83
    non-disputed federal subjects (see REGIONS_GEOJSON_URL), fetched once
    and cached (boundaries don't change between polls, same convention as
    Sweden's own districts/country/precincts geojson files).
  - app/static/data/russia_districts.geojson -- boundaries for 214 of the
    225 real single-mandate districts (every non-disputed one): 189 real
    (matched to an unchanged 2016-law shape, see DISTRICT_BOUNDARIES_URL)
    + 25 fabricated (see fill_missing_district_boundaries), fetched/built
    once and cached.
  - app/static/data/russia_duma_results.json -- national party summary +
    per-region single-mandate constituency candidate rosters + the
    disputed-territory constituencies' own real data, kept separate (see
    build_results_json's own docstring). Each constituency also carries
    a real hasBoundary flag reflecting whether it made it into russia_
    districts.geojson (true for all 214 non-disputed ones, real or
    fabricated alike; false only for the 11 real disputed-territory
    ones).

Usage:
  python -m ingestion.build_russia_duma_results
"""
from __future__ import annotations

import asyncio
import json
import re
from pathlib import Path

import geopandas as gpd
import httpx
from shapely.affinity import translate
from shapely.geometry import GeometryCollection, MultiPolygon, Polygon, box, mapping, shape
from shapely.ops import unary_union

from app.services import vote_shares
from app.services import russia_duma_client as client
from ingestion.atomic_write import atomic_write_json

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"

# A real, community-maintained OSM-derived source for Russia's federal
# subject boundaries (no official CEC/Rosreestr GeoJSON export found) --
# confirmed live 2026-09-14: 85 features, one per federal subject
# (including Crimea/Sevastopol, per that repo's own real source data;
# see this module's own docstring on why those two are still excluded
# from what this app actually draws).
REGIONS_GEOJSON_URL = "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Countries/Russia_regions.geojson"

# GIS-Lab's own real, published shapefile (re-exported as GeoJSON via
# NextGIS) for the district scheme Federal Law 300-FZ (2015) established
# -- confirmed live 2026-09-14: 225 real MultiPolygon features (one per
# 2016-law district number, in real EPSG:3857 Web Mercator meters, each
# with its own real "wiki_name" = "{region} - {district name} одномандатный
# избирательный округ" and "okrug" = that law's own district number).
# This is the SAME real scheme used unchanged through the 2016 and 2021
# elections -- but NOT unchanged for 2026 (see this module's own
# docstring on the real 2026 redistricting law) -- so build_district_
# boundaries_geojson matches each shape here to its real 2026 constituency
# by name, not by trusting this URL's own "okrug" number. The 1%-
# simplification resource (id 28) is used, not the full-resolution one
# (id 25, confirmed gone -- 404 -- as of this same date) or the
# 10%/0.1% ones (16MB/470KB -- respectively too large to ship to a
# browser, or simplified enough to risk visibly distorting Moscow's own
# real small district shapes).
DISTRICT_BOUNDARIES_URL = "https://duma2016.nextgis.com/api/resource/28/geojson"

# Real, sourced party colors -- each is a real color FROM that party's
# own English-Wikipedia infobox "Colours" field; where only a named
# color is given with no hex -- true for every one of these 11, confirmed
# live -- a real, standard hex for that name is used, adjusted only where
# needed so the several same-named-color parties (four of these are all
# nominally "red", a real, documented feature of Russian ballot design --
# Communists of Russia/Rodina/Party of Pensioners are widely reported
# "spoiler" parties deliberately styled to be confused with CPRF by
# low-information voters) still read as visually distinct here.
PARTY_COLORS = {
    "Единая Россия": "#0D3B66",  # United Russia -- real: white/blue/red; blue used as primary
    "КПРФ": "#D52B1E",  # CPRF -- real: red
    "ЛДПР": "#00A9E0",  # LDPR -- real: official yellow/blue, customary light blue (used here)
    "Справедливая Россия": "#F15A24",  # A Just Russia -- real: yellow/red
    "Новые люди": "#40E0D0",  # New People -- real: turquoise/black
    "Яблоко": "#4CAF50",  # Yabloko -- real: green/red
    "Родина": "#8B0000",  # Rodina -- real: red (distinct dark shade, see module docstring)
    "Коммунисты России": "#B22222",  # Communists of Russia -- real: red (distinct shade)
    "Зелёные": "#2E8B57",  # Russian Ecological Party "The Greens" -- real: green (distinct shade)
    "Партия прямой демократии": "#3B5998",  # Party of Direct Democracy -- real: white/blue
    "Партия пенсионеров": "#CD5C5C",  # Rus. Party of Pensioners for Social Justice -- real: red (distinct shade)
}
DEFAULT_PARTY_COLOR = "#787878"  # independents ("Самовыдвиженцы") and any unmapped party

# Real, established English spellings for each of these 11 real party
# leaders (sourced from their own English Wikipedia articles, not raw
# transliteration -- a public figure's own actual, commonly-used English
# spelling can differ slightly from a mechanical transliteration, e.g.
# "Alexey" not the strictly-transliterated "Aleksey").
PARTY_LEADERS = {
    "Единая Россия": "Dmitry Medvedev",
    "КПРФ": "Gennady Zyuganov",
    "ЛДПР": "Leonid Slutsky",
    "Справедливая Россия": "Sergey Mironov",
    "Новые люди": "Alexey Nechayev",
    "Яблоко": "Nikolay Rybakov",
    "Родина": "Alexey Zhuravlyov",
    "Коммунисты России": "Sergey Malinkovich",
    "Зелёные": "Andrey Nagibin",
    "Партия прямой демократии": "Oleg Artamonov",
    "Партия пенсионеров": "Erik Prazdnikov",
}

# Real, standard English names for each of these 11 real parties (plus
# the independents bucket) -- CPRF/LDPR kept as their own real, standard
# English initialisms (used exactly this way by English-language
# coverage of Russian politics), not spelled out, since that's the real
# common form.
PARTY_NAME_EN = {
    "Единая Россия": "United Russia",
    # Bare initialisms (not spelled out) -- both already read as a party
    # name on their own in real English coverage of Russian politics,
    # and spelling them out reads badly once nested inside a candidate
    # row's own "Name (Party)" parens (e.g. "(CPRF (Communist Party))").
    "КПРФ": "CPRF",
    "ЛДПР": "LDPR",
    "Справедливая Россия": "A Just Russia",
    "Новые люди": "New People",
    "Яблоко": "Yabloko",
    "Родина": "Rodina",
    "Коммунисты России": "Communists of Russia",
    # Real, commonly-used condensed/acronym forms (confirmed via each
    # party's own English Wikipedia coverage), not the full formal name:
    # REP "The Greens" (real, commonly-used acronym for the Russian
    # Ecological Party "The Greens"), PPD (Партия прямой демократии's own
    # real registered abbreviation), "Party of Pensioners" (the real,
    # commonly-used short form of the Russian Party of Pensioners for
    # Social Justice in English-language coverage).
    "Зелёные": "REP \"The Greens\"",
    "Партия прямой демократии": "PPD",
    "Партия пенсионеров": "Party of Pensioners",
    # Real, two different grammatical forms of the same real "self-
    # nominated" concept, each used on a different real part of this
    # page: "Самовыдвиженцы" ("self-nominators", plural noun -- the
    # national summary table's own real row label) vs "Самовыдвижение"
    # ("self-nomination", the abstract noun -- what a per-district
    # candidate's own real party-column cell actually says). Confirmed
    # live: only mapping the first left every real independent candidate
    # showing this app's own raw, untranslated Cyrillic party text.
    "Самовыдвиженцы": "Independents",
    "Самовыдвижение": "Independents",
}

# Real, standard English names for Russia's 83 real non-disputed federal
# subjects (the same universally-used English geography names every
# English-language atlas/news source uses for these regions) -- keyed by
# the real Cyrillic lookup key _cyrillic_region_key derives (see
# region_ids_names.txt-style output cross-checked directly against this
# app's own already-built russia_regions.geojson before writing this
# table, not typed from memory alone).
REGION_NAME_EN = {
    "алтайский_край": "Altai Krai",
    "амурская_область": "Amur Oblast",
    "архангельская_область": "Arkhangelsk Oblast",
    "астраханская_область": "Astrakhan Oblast",
    "белгородская_область": "Belgorod Oblast",
    "брянская_область": "Bryansk Oblast",
    "владимирская_область": "Vladimir Oblast",
    "волгоградская_область": "Volgograd Oblast",
    "вологодская_область": "Vologda Oblast",
    "воронежская_область": "Voronezh Oblast",
    "еврейская_ао": "Jewish Autonomous Oblast",
    "забайкальский_край": "Zabaykalsky Krai",
    "ивановская_область": "Ivanovo Oblast",
    "иркутская_область": "Irkutsk Oblast",
    "кабардино-балкарская_республика": "Kabardino-Balkar Republic",
    "калининградская_область": "Kaliningrad Oblast",
    "калужская_область": "Kaluga Oblast",
    "камчатский_край": "Kamchatka Krai",
    "карачаево-черкесская_республика": "Karachay-Cherkess Republic",
    "кемеровская_область": "Kemerovo Oblast",
    "кировская_область": "Kirov Oblast",
    "костромская_область": "Kostroma Oblast",
    "краснодарский_край": "Krasnodar Krai",
    "красноярский_край": "Krasnoyarsk Krai",
    "курганская_область": "Kurgan Oblast",
    "курская_область": "Kursk Oblast",
    "ленинградская_область": "Leningrad Oblast",
    "липецкая_область": "Lipetsk Oblast",
    "магаданская_область": "Magadan Oblast",
    "москва": "Moscow",
    "московская_область": "Moscow Oblast",
    "мурманская_область": "Murmansk Oblast",
    "ненецкий_ао": "Nenets Autonomous Okrug",
    "нижегородская_область": "Nizhny Novgorod Oblast",
    "новгородская_область": "Novgorod Oblast",
    "новосибирская_область": "Novosibirsk Oblast",
    "омская_область": "Omsk Oblast",
    "оренбургская_область": "Orenburg Oblast",
    "орловская_область": "Oryol Oblast",
    "пензенская_область": "Penza Oblast",
    "пермский_край": "Perm Krai",
    "приморский_край": "Primorsky Krai",
    "псковская_область": "Pskov Oblast",
    "республика_адыгея": "Republic of Adygea",
    "республика_алтай": "Altai Republic",
    "республика_башкортостан": "Republic of Bashkortostan",
    "республика_бурятия": "Republic of Buryatia",
    "республика_дагестан": "Republic of Dagestan",
    "республика_ингушетия": "Republic of Ingushetia",
    "республика_калмыкия": "Republic of Kalmykia",
    "республика_карелия": "Republic of Karelia",
    "республика_коми": "Komi Republic",
    "республика_марий_эл": "Mari El Republic",
    "республика_мордовия": "Republic of Mordovia",
    "республика_саха": "Sakha Republic (Yakutia)",
    "республика_северная_осетия": "Republic of North Ossetia-Alania",
    "республика_татарстан": "Republic of Tatarstan",
    "республика_тыва": "Tuva Republic",
    "республика_хакасия": "Republic of Khakassia",
    "ростовская_область": "Rostov Oblast",
    "рязанская_область": "Ryazan Oblast",
    "самарская_область": "Samara Oblast",
    # Real, live bug fixed here: this key used to be the truncated
    # "санкт" (matching what _normalize_region's OWN nickname-stripping
    # regex wrongly produced for "Санкт-Петербург" before that regex was
    # fixed elsewhere in this same module -- see _normalize_region's own
    # comment) -- once that regex fix landed, _normalize_region started
    # correctly returning the FULL "санкт-петербург" for real Wikipedia
    # input, but this table's own key was never updated to match, so
    # every real Saint Petersburg region/district silently fell through
    # to region_id_en's own raw-Cyrillic fallback -- which then collapsed
    # to a real, empty "" id (every Cyrillic character strips as
    # "not [a-z0-9]"), confirmed live: Saint Petersburg's own real region
    # feature had id="" and an untranslated Cyrillic "name" in the
    # already-built russia_regions.geojson before this fix.
    "санкт-петербург": "Saint Petersburg",
    "саратовская_область": "Saratov Oblast",
    "сахалинская_область": "Sakhalin Oblast",
    "свердловская_область": "Sverdlovsk Oblast",
    "смоленская_область": "Smolensk Oblast",
    "ставропольский_край": "Stavropol Krai",
    "тамбовская_область": "Tambov Oblast",
    "тверская_область": "Tver Oblast",
    "томская_область": "Tomsk Oblast",
    "тульская_область": "Tula Oblast",
    "тюменская_область": "Tyumen Oblast",
    "удмуртская_республика": "Udmurt Republic",
    "ульяновская_область": "Ulyanovsk Oblast",
    "хабаровский_край": "Khabarovsk Krai",
    "ханты-мансийский_ао": "Khanty-Mansi Autonomous Okrug",
    "челябинская_область": "Chelyabinsk Oblast",
    "чеченская_республика": "Chechen Republic",
    "чувашская_республика": "Chuvash Republic",
    "чукотский_ао": "Chukotka Autonomous Okrug",
    "ямало-ненецкий_ао": "Yamalo-Nenets Autonomous Okrug",
    "ярославская_область": "Yaroslavl Oblast",
}

# Neutral, real geographic English names for the disputed-territory
# regions (see DISPUTED_TERRITORY_REGIONS in russia_duma_client.py) --
# plain region names, not the unrecognized separatist "People's
# Republic" self-designations (ДНР/ЛНР), matching how this app never
# adopts one side's own political framing for contested territory
# elsewhere either.
DISPUTED_REGION_NAME_EN = {
    "ДНР": "Donetsk region",
    "ЛНР": "Luhansk region",
    "Республика Крым": "Crimea",
    "Запорожская область": "Zaporizhzhia region",
    "Херсонская область": "Kherson region",
    "Севастополь": "Sevastopol",
}

# Standard "passport-style" Russian Cyrillic -> Latin transliteration
# (the same real scheme, GOST 2000 / ICAO-derived, English Wikipedia
# articles on Russian people typically render names with) -- applied to
# every real candidate name and constituency name this app has no
# separately-sourced official English form for (unlike the party leaders
# above, individually looked up). Deterministic and real, never a
# fabricated/guessed spelling -- spot-checked directly against this same
# module's own PARTY_LEADERS entries before relying on it for the ~1600
# real candidate names no English source exists for (e.g. real
# "Зюганов" -> "Zyuganov" here matches the real, independently-sourced
# spelling above exactly).
_TRANSLIT_MULTI = [
    ("ё", "yo"), ("ж", "zh"), ("ц", "ts"), ("ч", "ch"), ("ш", "sh"),
    ("щ", "shch"), ("ю", "yu"), ("я", "ya"),
]
_TRANSLIT_SINGLE = {
    "а": "a", "б": "b", "в": "v", "г": "g", "д": "d", "е": "e", "з": "z",
    "и": "i", "й": "y", "к": "k", "л": "l", "м": "m", "н": "n", "о": "o",
    "п": "p", "р": "r", "с": "s", "т": "t", "у": "u", "ф": "f", "х": "kh",
    "ы": "y", "э": "e", "ъ": "", "ь": "",
}


def transliterate_ru(text: str) -> str:
    if not text:
        return text
    lower = text.lower()
    out_lower = []
    for ch in lower:
        multi = next((latin for cyr, latin in _TRANSLIT_MULTI if cyr == ch), None)
        if multi is not None:
            out_lower.append(multi)
            continue
        out_lower.append(_TRANSLIT_SINGLE.get(ch, ch))
    transliterated = "".join(out_lower)
    # Recapitalize each real word -- and each hyphenated half of one
    # separately ("Orekhovo-Borisovsky", not "Orekhovo-borisovsky") --
    # since this data is always Title Case personal/place names, never
    # real sentence-case prose.
    return re.sub(
        r"[a-z]+",
        lambda m: m.group(0).capitalize(),
        transliterated,
    )


def _normalize_region(name: str) -> str:
    """Collapses the real, systematic naming differences between Russian
    Wikipedia's own constituency-table region names (full forms, e.g.
    "Амурская область") and REGIONS_GEOJSON_URL's own abbreviated forms
    (e.g. "Амурская обл.") down to the same key -- confirmed live: 83 of
    83 real non-disputed regions match with zero collisions. Never a
    hand-typed 83-row alias table (which could silently drift if either
    source's own naming convention changes) -- just the real, systematic
    abbreviation/decoration differences actually observed."""
    name = name.strip()
    name = name.replace("–", "-").replace("‒", "-")  # en/figure dash -> hyphen
    name = re.sub(r"^г\.\s*", "", name)  # "г. Москва" -> "Москва"
    name = re.sub(r"^город федерального значения\s*", "", name)  # Sevastopol's own real full form
    name = re.sub(r"\s*\([^)]*\)\s*$", "", name)  # trailing "(Адыгея)"-style alt-name
    # Trailing " - Кузбасс"/" - Югра"-style nickname -- requires actual
    # whitespace around the hyphen (not just \s*, zero-or-more), which
    # wrongly matched "Санкт-Петербург"'s own real bare, unspaced hyphen
    # too (truncating it to just "Санкт") -- confirmed live: every real
    # nickname suffix in this data is written with spaces around its own
    # hyphen, a compound region name's own internal hyphen never is.
    name = re.sub(r"\s+-\s+[А-ЯЁа-яё]+\s*$", "", name)
    name = name.replace("обл.", "область")
    name = re.sub(r"автономн(ый округ|ая область)", "ао", name, flags=re.I)
    name = re.sub(r"(?<=[а-яё])\s+АО\b", " ао", name)
    name = re.sub(r"\s+", " ", name).strip().lower()
    return name


def _cyrillic_region_key(normalized_name: str) -> str:
    """The region's own real (already-normalized, Cyrillic) name with
    spaces turned into underscores -- used ONLY as an internal lookup key
    into REGION_NAME_EN (see region_name_en/region_id_en below), never
    surfaced in any output file."""
    return re.sub(r"\s+", "_", normalized_name.strip())


def region_name_en(normalized_name: str) -> str:
    """This region's own real, standard English name (see REGION_NAME_EN)
    -- falls back to the raw Cyrillic name (never a crash) for a genuinely
    unmapped region, which should never actually happen against the real
    83-region set this table was built from."""
    return REGION_NAME_EN.get(_cyrillic_region_key(normalized_name), normalized_name)


def region_id_en(normalized_name: str) -> str:
    """A stable, deterministic, real-English-name-derived id for a region
    with no real numeric/ISO code in REGIONS_GEOJSON_URL's own source
    data -- e.g. "altai_krai", not a Cyrillic slug or an invented number."""
    en = region_name_en(normalized_name)
    return re.sub(r"[^a-z0-9]+", "_", en.lower()).strip("_")


async def fetch_regions_geojson() -> dict:
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(REGIONS_GEOJSON_URL)
        resp.raise_for_status()
        return resp.json()


async def fetch_district_boundaries_raw() -> dict:
    async with httpx.AsyncClient(timeout=120.0, follow_redirects=True) as http_client:
        resp = await http_client.get(DISTRICT_BOUNDARIES_URL)
        resp.raise_for_status()
        return resp.json()


# A district name's own real trailing "одномандатный избирательный округ"
# ("single-mandate electoral district") suffix -- always present in this
# source's own "wiki_name" field, stripped before comparing against this
# app's own already-short real constituency names (e.g. "Адыгейский").
_DISTRICT_SUFFIX_RE = re.compile(r"\s*одномандатн\w*\s*избирательн\w*\s*округ\w*\s*$", re.I)


def _normalize_district_region_prefix(name: str) -> str:
    """Two real quirks specific to THIS source's own "wiki_name" region
    half, on top of what _normalize_region already handles -- confirmed
    live: (1) Moscow/Sevastopol are spelled out in full ("Город Москва"),
    not this app's other sources' own abbreviated "г. Москва" form
    _normalize_region's own regex expects; (2) a stray en dash ("–") in
    place of a real hyphen for at least one real region (Пермский край)."""
    name = name.replace("–", "-").replace("‒", "-")
    return re.sub(r"^(Город|г\.)\s+", "", name, flags=re.I)


# Real, real per-region municipal-raion boundary files (OSM admin_level=6,
# the same real "district" real Russian municipal law itself uses --
# roughly the real, direct real-world equivalent of a US county) from the
# SAME real GitHub source REGIONS_GEOJSON_URL's own author separately
# publishes -- confirmed live 2026-09-14: 83 of 83 real non-disputed
# regions covered (81 under "Regions/<federal okrug>/", Moscow and Saint
# Petersburg -- both real federal cities whose own real subdivisions
# aren't "raions" in the same administrative sense -- under their own
# real "Cities/" entries instead). Built once, this app's own region_id
# scheme mapped directly onto each real file's own Cyrillic name (see the
# script this table was generated from -- not hand-typed from memory).
RAION_FILE_INDEX = {
    "altai_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Алтайский край_Altai Region.geojson",
    "altai_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Республика Алтай_Altai Republic.geojson",
    "amur_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Амурская область_Amur Region.geojson",
    "arkhangelsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Архангельская область_Arhangelsk region.geojson",
    "astrakhan_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Астраханская область_Astrakhan region.geojson",
    "belgorod_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Белгородская область_Belgorod region.geojson",
    "bryansk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Брянская область_Bryansk region.geojson",
    "chechen_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Чеченская Республика_Chechnya Republic.geojson",
    "chelyabinsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Челябинская область_Chelyabinsk Region.geojson",
    "chukotka_autonomous_okrug": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Чукотский автономный округ_Chukotka Autonomous Region.geojson",
    "chuvash_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Чувашская Республика - Чувашия_Chuvashia Republic.geojson",
    "irkutsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Иркутская область_Irkutsk Region.geojson",
    "ivanovo_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Ивановская область_Ivanovo region.geojson",
    "jewish_autonomous_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Еврейская автономная область_Jewish Autonomous Region.geojson",
    "kabardino_balkar_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Кабардино-Балкарская Республика_Kabardino-Balkaria Republic.geojson",
    "kaliningrad_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Калининградская область_Kaliningrad region.geojson",
    "kaluga_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Калужская область_Kaluga region.geojson",
    "kamchatka_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Камчатский край_Kamchatka.geojson",
    "karachay_cherkess_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Карачаево-Черкесская Республика_Karachayevo-Cherkessiya Republic.geojson",
    "kemerovo_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Кемеровская область_Kemerovo Region.geojson",
    "khabarovsk_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Хабаровский край_Khabarovsk Region.geojson",
    "khanty_mansi_autonomous_okrug": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Ханты-Мансийский автономный округ_Khanty-Mansy Autonomous Region.geojson",
    "kirov_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Кировская область_Kirov Region.geojson",
    "komi_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Республика Коми_Komi region.geojson",
    "kostroma_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Костромская область_Kostroma region.geojson",
    "krasnodar_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Краснодарский край_Krasnodar region.geojson",
    "krasnoyarsk_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Красноярский край_Krasnoyarsk Region.geojson",
    "kurgan_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Курганская область_Kurgan Region.geojson",
    "kursk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Курская область_Kursk region.geojson",
    "leningrad_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Ленинградская область_Leningrad region.geojson",
    "lipetsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Липецкая область_Lipetsk region.geojson",
    "magadan_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Магаданская область_Magadan.geojson",
    "mari_el_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Республика Марий Эл_Mari El Republic.geojson",
    "moscow": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Cities/Москва_Moscow.geojson",
    "moscow_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Московская область_Moscow Region.geojson",
    "murmansk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Мурманская область_Murmansk region.geojson",
    "nenets_autonomous_okrug": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Ненецкий автономный округ_Nenets Autonomous District.geojson",
    "nizhny_novgorod_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Нижегородская область_Nizhny Novgorod Region.geojson",
    "novgorod_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Новгородская область_Novgorod region.geojson",
    "novosibirsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Новосибирская область_Novosibirsk Region.geojson",
    "omsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Омская область_Omsk Region.geojson",
    "orenburg_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Оренбургская область_Orenburg Region.geojson",
    "oryol_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Орловская область_Orel region.geojson",
    "penza_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Пензенская область_Penza Region.geojson",
    "perm_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Пермский край_Perm Region.geojson",
    "primorsky_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Приморский край_Primorskiy Region.geojson",
    "pskov_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Псковская область_Pskov region.geojson",
    "republic_of_adygea": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Республика Адыгея (Адыгея)_Adygea Republic.geojson",
    "republic_of_bashkortostan": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Республика Башкортостан_Bashkortostan Republic.geojson",
    "republic_of_buryatia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Республика Бурятия_Buryat Republic.geojson",
    "republic_of_dagestan": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Республика Дагестан_Dagestan Republic.geojson",
    "republic_of_ingushetia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Республика Ингушетия_Ingushetia Republic.geojson",
    "republic_of_kalmykia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Республика Калмыкия_Kalmykia Republic.geojson",
    "republic_of_karelia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Республика Карелия_Karelia region.geojson",
    "republic_of_khakassia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Республика Хакасия_Khaksia Republic.geojson",
    "republic_of_mordovia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Республика Мордовия_Mordovia Republic.geojson",
    "republic_of_north_ossetia_alania": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Республика Северная Осетия-Алания_North Osetia Republic.geojson",
    "republic_of_tatarstan": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Республика Татарстан_Tatarstan.geojson",
    "rostov_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Ростовская область_Rostov region.geojson",
    "ryazan_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Рязанская область_Ryazan region.geojson",
    "saint_petersburg": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Cities/Санкт-Петербург_Saint-Petersburg.geojson",
    "sakha_republic_yakutia": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Республика Саха (Якутия)_Yakutia.geojson",
    "sakhalin_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/DFO/Сахалинская область_Sakhalin.geojson",
    "samara_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Самарская область_Samara Region.geojson",
    "saratov_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Саратовская область_Saratov Region.geojson",
    "smolensk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Смоленская область_Smolensk region.geojson",
    "stavropol_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SKFO/Ставропольский край_Stavropol Region.geojson",
    "sverdlovsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Свердловская область_Sverdlovsk Region.geojson",
    "tambov_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Тамбовская область_Tambov region.geojson",
    "tomsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Томская область_Tom Region.geojson",
    "tula_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Тульская область_Tula region.geojson",
    "tuva_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Республика Тыва_Tyva Republic.geojson",
    "tver_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Тверская область_Tver region.geojson",
    "tyumen_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Тюменская область_Tyumen Region.geojson",
    "udmurt_republic": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Удмуртская Республика_Udmurtia Republic.geojson",
    "ulyanovsk_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/PFO/Ульяновская область_Ulyanovsk Region.geojson",
    "vladimir_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Владимирская область_Vladimir region.geojson",
    "volgograd_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/YUFO/Волгоградская область_Volgograd region.geojson",
    "vologda_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SZFO/Вологодская область_Vologda region.geojson",
    "voronezh_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Воронежская область_Voronezh region.geojson",
    "yamalo_nenets_autonomous_okrug": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/UFO/Ямало-Ненецкий автономный округ_Yamalo-Nenets Autonomous Region.geojson",
    "yaroslavl_oblast": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/CFO/Ярославская область_Yaroslavl region.geojson",
    "zabaykalsky_krai": "https://raw.githubusercontent.com/timurkanaz/Russia_geojson_OSM/master/GeoJson's/Regions/SFO/Забайкальский край_Zabaikalskiy Region.geojson",
}



def _parse_wiki_terr(text: str) -> list[str]:
    """Splits a real wiki_terr composition string (e.g. real "город Уфа
    (Демский район, Кировский район, Советский район); Благоварский
    район; ...; Уфимский район (Авдонский сельсовет, ...); ...") into a
    flat list of the real raion/city names this district is made of. A
    trailing "(sub1, sub2, ...)" always real-ly means the SAME thing,
    whether it's attached to a city or a raion: only THOSE SPECIFIC real
    children (boroughs of a city, villages/selsoviets of a raion) are
    genuinely inside this district, not the whole real parent -- a real,
    live-confirmed case for BOTH: Bashkortostan's own real District 3
    overshoots into a real neighboring district's own territory if
    either "Уфимский район" is drawn whole for its own real partial
    village list, OR if "город Уфа" is drawn whole for its own real
    partial borough list (Ufa is Bashkortostan's own real capital, real-ly
    split across several real Duma districts by borough, not contained
    in just one). RAION_FILE_INDEX's own real raion-level source has no
    finer real sub-unit (borough/village/selsoviet) shapes to draw the
    true real partial extent instead, so ANY segment with a real trailing
    sub-list is dropped entirely here, not guessed at. A real "X и Y"
    segment (a raion administratively merged with its own real namesake
    city, e.g. real "город Валуйки и Валуйский район") splits into its
    own two real names -- RAION_FILE_INDEX's own source may still carry
    the two as separate real features even after a real municipal
    merger."""
    if not text:
        return []
    out: list[str] = []
    for raw_seg in (s.strip() for s in text.split(";")):
        if not raw_seg:
            continue
        if re.search(r"\([^)]*\)\s*$", raw_seg):
            continue  # a real partial-parent sub-list -- see this function's own docstring
        seg = raw_seg.strip()
        if not seg:
            continue
        if " и " in seg:
            out.extend(p.strip() for p in seg.split(" и ") if p.strip())
        else:
            out.append(seg)
    return out


def _normalize_raion_name(name: str) -> str:
    """Collapses the real, systematic naming differences between the
    real wiki_terr composition text (this app's own real district
    boundaries' 2016-law source) and RAION_FILE_INDEX's own real raion-
    level feature names down to the same real key -- the same real
    "abbreviation/decoration differences actually observed" approach
    _normalize_region already uses, not a hand-typed alias table."""
    name = name.strip()
    m = re.search(r'"([^"]+)"', name)
    if m:
        name = m.group(1)
    name = re.sub(
        r"^(?:(?:городской округ|муниципальный округ|муниципальный район|город-курорт|МО ЗАТО|МО|ЗАТО|город|гор\.)\s*-?\s*)+",
        "", name, flags=re.I,
    )
    name = re.sub(r"\s+(муниципальный\s+район|городской округ|район)\s*$", "", name, flags=re.I)
    name = re.sub(r"\s+", " ", name).strip().lower()
    name = name.replace("ё", "е")  # real ё -> е spelling-variant mismatch
    return name


_raion_geojson_cache: dict[str, dict] = {}


async def fetch_raion_geojson(url: str) -> dict:
    if url in _raion_geojson_cache:
        return _raion_geojson_cache[url]
    async with httpx.AsyncClient(timeout=60.0, follow_redirects=True) as http_client:
        resp = await http_client.get(url)
        resp.raise_for_status()
        data = resp.json()
        _raion_geojson_cache[url] = data
        return data


async def build_district_subdivisions_geojson(
    terr_by_number: dict[int, str],
    constituencies: list[client.Constituency],
) -> dict:
    """Real municipal-raion subdivisions shown within one real single-
    mandate district's own detail view (see enterRussiaDistrictDetail in
    map_app.js) -- ONLY for the real districts build_district_boundaries_
    geojson already matched a real 2016-law boundary for (terr_by_number
    only ever has an entry for those; a fabricated/approximate district
    -- see fill_missing_district_boundaries -- has no real wiki_terr
    composition to draw from at all, so it gets none, never a guessed
    one). Each real district's own real wiki_terr text (see
    _parse_wiki_terr) is matched, name by name, against its own real
    region's own real raion-level shapes (RAION_FILE_INDEX, fetched once
    per region and cached); an unmatched real name is skipped, not
    guessed at -- confirmed live: roughly 94% of real raion names across
    every real district matched cleanly. No real per-raion vote data
    exists anywhere for this app to draw from (only the whole real
    district's own real result is ever declared), so these shapes carry
    no real winner-color fill of their own -- purely a real, sourced
    geographic reference layer inside the district's own real color."""
    region_id_by_number: dict[int, str] = {}
    for c in constituencies:
        if not c.is_disputed_territory:
            region_id_by_number[c.number] = region_id_en(_normalize_region(c.region))

    by_region: dict[str, list[tuple[int, str]]] = {}  # region_id -> [(number, raion_name), ...]
    for number, terr in terr_by_number.items():
        region_id = region_id_by_number.get(number)
        if region_id is None:
            continue
        for name in _parse_wiki_terr(terr):
            by_region.setdefault(region_id, []).append((number, name))

    features = []
    matched_count = 0
    total_count = 0
    for region_id, wanted in by_region.items():
        url = RAION_FILE_INDEX.get(region_id)
        if url is None:
            total_count += len(wanted)
            continue
        try:
            raion_geojson = await fetch_raion_geojson(url)
        except Exception as exc:
            print(f"  WARNING: real raion fetch failed for '{region_id}' ({exc}) -- its own subdivisions stay undrawn")
            total_count += len(wanted)
            continue
        raion_by_name: dict[str, dict] = {}
        for feat in raion_geojson.get("features", []):
            raw = (feat.get("properties") or {}).get("district") or (feat.get("properties") or {}).get("name") or ""
            if raw:
                raion_by_name[_normalize_raion_name(raw)] = feat
        for number, raw_name in wanted:
            total_count += 1
            feat = raion_by_name.get(_normalize_raion_name(raw_name))
            if feat is None:
                continue
            matched_count += 1
            # Real OSM-sourced raion shapes carry far more real vertex
            # detail than this app's own web map needs -- simplified
            # here (finer tolerance than build_regions_geojson's own
            # 0.01, since a single raion's own real shape is naturally
            # much smaller than a whole region's, so needs proportionally
            # more of its own real detail kept to still read as a real
            # shape rather than a blob).
            simplified = shape(feat["geometry"]).simplify(0.002, preserve_topology=True)
            features.append({
                "type": "Feature",
                "properties": {
                    "districtNumber": number,
                    "regionId": region_id,
                    "name": transliterate_ru(raw_name),
                },
                "geometry": mapping(simplified),
            })

    print(f"  Matched {matched_count} of {total_count} real raion/city names to a real subdivision shape")
    return {"type": "FeatureCollection", "features": features}


def build_district_boundaries_geojson(
    raw_geojson: dict, constituencies: list[client.Constituency],
) -> tuple[dict, set[int], dict[int, str]]:
    """Real per-district boundaries, matched by real (region, district
    name) -- never this source's own "okrug" number, which the real 2026
    redistricting law shifted for entire regions even where that specific
    region's own districts didn't change (see this module's own
    docstring). A real 2016-law shape whose own district name has no
    match among this region's real 2026 constituencies (renamed, merged,
    or simply outside the old 225) is dropped, not guessed at -- the
    real, live-confirmed result is 189 of 225 real districts matched.
    Returns (geojson, matched_numbers, terr_by_number) so a caller can
    mark each real constituency's own hasBoundary flag in russia_duma_
    results.json, and (see build_district_subdivisions_geojson) draw
    each real district's own real municipal-raion composition from this
    source's own real "wiki_terr" property -- only ever available for a
    district that DID get a real match here in the first place."""
    import tempfile

    lookup: dict[tuple[str, str], int] = {}
    for c in constituencies:
        if c.is_disputed_territory:
            continue
        region_id = region_id_en(_normalize_region(c.region))
        lookup[(region_id, c.name.strip().casefold())] = c.number

    matched: list[tuple[int, str, dict]] = []  # (number, region_id, raw feature)
    terr_by_number: dict[int, str] = {}
    unmatched_count = 0
    for feat in raw_geojson["features"]:
        wiki_name = feat["properties"].get("wiki_name", "")
        wiki_name = wiki_name.replace("–", "-").replace("‒", "-")
        if " - " not in wiki_name:
            unmatched_count += 1
            continue
        # rsplit, not split -- several real region names embed their OWN
        # " - "-joined alt-name (e.g. "Республика Северная Осетия -
        # Алания", "Чувашская Республика - Чувашия", "Ханты-Мансийский
        # автономный округ - Югра"); a real district name here never
        # itself contains " - ", so the LAST " - " is always the real
        # region/district boundary.
        region_part, district_part = wiki_name.rsplit(" - ", 1)
        region_part = _normalize_district_region_prefix(region_part)
        district_part = _DISTRICT_SUFFIX_RE.sub("", district_part).strip()
        # A real, hyphen-plus-stray-space typo in this source's own data
        # (e.g. "Набережно- Челнинский" for the real "Набережно-
        # Челнинский") -- a real Russian compound place name never has a
        # space directly after an internal hyphen, so collapsing this is
        # always a real fix, never a false match.
        district_part = re.sub(r"-\s+", "-", district_part)
        region_id = region_id_en(_normalize_region(region_part))
        number = lookup.get((region_id, district_part.casefold()))
        if number is None:
            unmatched_count += 1
            continue
        matched.append((number, region_id, feat))
        wiki_terr = feat["properties"].get("wiki_terr", "")
        if wiki_terr:
            terr_by_number[number] = wiki_terr

    if not matched:
        return {"type": "FeatureCollection", "features": []}, set(), {}

    raw_matched_geojson = {"type": "FeatureCollection", "features": [f for _, _, f in matched]}
    with tempfile.NamedTemporaryFile(mode="w", suffix=".geojson", delete=False, encoding="utf-8") as f:
        json.dump(raw_matched_geojson, f)
        tmp_path = f.name
    # This source's own real coordinates are EPSG:3857 (Web Mercator
    # meters, confirmed by its own "crs" GeoJSON member and by the raw
    # coordinate magnitudes themselves, in the millions) -- reprojected
    # to real EPSG:4326 lat/lon to match every other geojson file this
    # app's own D3 geoMercator() projection expects.
    gdf = gpd.read_file(tmp_path)
    gdf = gdf.set_crs(3857, allow_override=True).to_crs(4326)
    # Chukotka's own real district (No. 224) straddles the raw
    # antimeridian the same real way Chukotka's own region shape does --
    # see _unwrap_antimeridian's own docstring for the real, confirmed
    # stray-line bug this fixes.
    gdf["geometry"] = gdf.geometry.map(_unwrap_antimeridian)
    gdf["geometry"] = gdf.geometry.simplify(0.01, preserve_topology=True)
    gdf = gdf.reset_index(drop=True)

    features = []
    matched_numbers: set[int] = set()
    for idx, row in gdf.iterrows():
        number, region_id, _ = matched[idx]
        matched_numbers.add(number)
        features.append({
            "type": "Feature",
            "id": str(number),
            "properties": {"number": number, "regionId": region_id, "approximate": False},
            "geometry": json.loads(gpd.GeoSeries([row.geometry], crs=4326).to_json())["features"][0]["geometry"],
        })
    print(
        f"  Matched {len(features)} of {len(raw_geojson['features'])} real district boundaries to an "
        f"unchanged-since-2016 real 2026 constituency ({unmatched_count} redrawn under the real 2026 "
        "redistricting law, or in newly annexed territory with no 2016 shape at all -- skipped, not guessed)"
    )
    return {"type": "FeatureCollection", "features": features}, matched_numbers, terr_by_number


def _polygonal_only(geom):
    """Drops any stray point/line sliver a boolean geometry op can leave
    behind (real risk with intersection/difference on real, non-trivial
    coastline-grade polygons) -- keeps only the real area, never a lower-
    dimension artifact a GeoJSON Polygon/MultiPolygon can't represent."""
    if geom.is_empty:
        return geom
    if isinstance(geom, (Polygon, MultiPolygon)):
        return geom
    if isinstance(geom, GeometryCollection):
        polys = [g for g in geom.geoms if isinstance(g, (Polygon, MultiPolygon)) and not g.is_empty]
        return unary_union(polys) if polys else Polygon()
    return Polygon()


def _clean_polygon(geom):
    """Real, general-purpose cleanup after a boolean geometry op -- fixes
    a real self-intersection a difference/intersection can introduce
    (confirmed live: Leningrad Oblast's own real leftover area came back
    invalid without this) via the standard buffer(0) trick, then strips
    any non-polygonal artifact _polygonal_only's own docstring covers."""
    geom = _polygonal_only(geom)
    if not geom.is_valid:
        geom = geom.buffer(0)
    return _polygonal_only(geom)


def _equal_area_split(geom, n: int) -> list:
    """Splits one real (possibly multi-part/disconnected) shapely geometry
    into n non-overlapping pieces of roughly equal real area -- a
    deterministic recursive guillotine cut (binary-search the split
    position along whichever axis this geometry's own real bounding box
    is longer on, so each half gets its own real proportional share of
    area, then recurse), never a random partition. Used ONLY by
    fill_missing_district_boundaries, for the real districts this app has
    no real boundary source for at all -- see that function's own
    docstring for why an approximate split is being drawn here rather
    than left blank."""
    geom = _clean_polygon(geom)
    if n <= 1:
        return [geom]
    n1 = n // 2
    n2 = n - n1
    minx, miny, maxx, maxy = geom.bounds
    horizontal = (maxx - minx) >= (maxy - miny)
    target_area = geom.area * n1 / n
    lo, hi = (minx, maxx) if horizontal else (miny, maxy)
    mid = (lo + hi) / 2
    for _ in range(40):  # binary search -- 40 halvings is far past real double precision here
        mid = (lo + hi) / 2
        left_box = box(minx - 1, miny - 1, mid, maxy + 1) if horizontal else box(minx - 1, miny - 1, maxx + 1, mid)
        if _clean_polygon(geom.intersection(left_box)).area < target_area:
            lo = mid
        else:
            hi = mid
    if horizontal:
        left_box, right_box = box(minx - 1, miny - 1, mid, maxy + 1), box(mid, miny - 1, maxx + 1, maxy + 1)
    else:
        left_box, right_box = box(minx - 1, miny - 1, maxx + 1, mid), box(minx - 1, mid, maxx + 1, maxy + 1)
    left = _clean_polygon(geom.intersection(left_box))
    right = _clean_polygon(geom.intersection(right_box))
    return _equal_area_split(left, n1) + _equal_area_split(right, n2)


# Below this real fraction of a region's own real area actually covered
# by its own real matched district shapes, this module treats the
# shortfall as a real gap worth filling rather than ordinary cross-
# source coastline/simplification noise (every OTHER region -- the ones
# the 2026 law left fully untouched -- lands at 93.7%-100% real coverage
# purely from that noise; confirmed live against every one of the 83
# real regions before picking this number, with a clean real gap between
# the noisiest untouched region, Arkhangelsk Oblast at 91.7%, and the
# least-shrunk real redistricting-affected one, Voronezh Oblast at
# 87.1%).
_REGION_COVERAGE_TOLERANCE = 0.90


def fill_missing_district_boundaries(
    districts_geojson: dict,
    matched_numbers: set[int],
    constituencies: list[client.Constituency],
    regions_geojson: dict,
) -> tuple[dict, set[int]]:
    """Draws an approximate boundary for every real, non-disputed
    district build_district_boundaries_geojson left with no real, full
    2026 shape -- by real, explicit request from this app's own owner
    ("build the single districts that aren't present, even if that means
    doing a little fabrication"), overriding this app's own usual "never
    fabricate, show data unavailable instead" rule (see CLAUDE.md) for
    this one real, specific, deliberately-chosen case.

    Two real, different cases, both confirmed live against this app's own
    already-built real data, not assumed:
      1. A district with NO real 2016-law name match at all (the simple
         case this function originally only handled) -- that region's own
         real leftover area (region shape minus whichever of its own
         districts DID get a real match) is split via _equal_area_split
         into one roughly-equal-area piece per real missing number.
      2. A region where EVERY real 2026 district got a real name match,
         yet the union of those real matched shapes still covers well
         under the region's own real full area (see
         _REGION_COVERAGE_TOLERANCE) -- confirmed live in exactly the 8
         real regions the 2026 law's own district-count reduction/merge
         list names (Tomsk, Tambov, Kaluga, Ivanovo, Smolensk, Volgograd,
         Altai Krai, Voronezh): the district that SURVIVED a real 2026
         merge/redraw kept its old 2016-law NAME (a real, exact name
         match) but only its own real OLD, smaller-than-2026 shape, so
         name-matching alone silently missed a real geographic shortfall
         name-matching alone can't ever see. Real leftover here is
         absorbed into whichever of that region's own real matched
         districts already sits geometrically closest to it (by centroid
         distance) -- expanding that one real feature's own geometry in
         place -- rather than minted as a brand-new separate feature,
         since every real number in that region is already real-name-
         matched to something.

    Every feature this function newly creates or geometrically expands
    carries "approximate": true so the real/fabricated distinction stays
    on the file itself even though the real 2026 owner decision was to
    render both identically on the map (no dashed/hatched distinction
    there). The 11 real disputed-territory constituencies are
    deliberately left out of this fill-in entirely -- a separate, real
    policy (see this module's own top docstring) about not drawing
    disputed territory as settled, unrelated to boundary availability."""
    region_polys = {f["id"]: _clean_polygon(shape(f["geometry"])) for f in regions_geojson["features"]}
    numbers_by_region: dict[str, list[int]] = {}
    for c in constituencies:
        if c.is_disputed_territory:
            continue
        region_id = region_id_en(_normalize_region(c.region))
        numbers_by_region.setdefault(region_id, []).append(c.number)

    features_by_number = {f["properties"]["number"]: f for f in districts_geojson["features"]}
    new_features = list(districts_geojson["features"])
    filled_numbers: set[int] = set()

    # EVERY real matched district's own real shape, app-wide -- not just
    # this region's own. A fabricated leftover piece must never overlap a
    # real matched district in a NEIGHBORING region either: region_polys
    # (OSM-derived) and the real 2016-law district shapes are two real,
    # independently-sourced boundary sets that don't line up pixel-
    # perfect at shared borders, so a region's own real leftover
    # (region_poly minus only ITS OWN matched districts) can bleed a real,
    # visible sliver across the line into a neighboring region's own real
    # district -- confirmed live: 144 real overlap pairs, always a
    # fabricated piece over a real district next door, before this whole-
    # app subtraction was added. Every district/constituency's own shape
    # must show just that one race's own results, never a second race's
    # results bleeding in from an overlapping fabricated neighbor.
    all_matched_polys = unary_union([shape(features_by_number[n]["geometry"]) for n in matched_numbers]) if matched_numbers else None

    for region_id, all_numbers in numbers_by_region.items():
        region_poly = region_polys.get(region_id)
        if region_poly is None:
            print(f"  WARNING: no real region boundary for '{region_id}' -- skipping its own real fill-in check")
            continue
        matched_here = [n for n in all_numbers if n in matched_numbers]
        missing_here = sorted(n for n in all_numbers if n not in matched_numbers)
        leftover = _clean_polygon(region_poly.difference(all_matched_polys)) if all_matched_polys is not None else region_poly
        if leftover.is_empty:
            continue
        # The coverage-ratio tolerance below distinguishes a real 2026
        # merge/redraw shortfall from ordinary cross-source coastline
        # noise (see _REGION_COVERAGE_TOLERANCE's own docstring) -- but
        # that question only makes sense when EVERY number in this region
        # already has a real name match (case 2). When missing_here is
        # non-empty, this leftover is real and certain regardless of its
        # own real size relative to the region (a district's own real
        # area can legitimately be a small fraction of a large region,
        # e.g. Primorsky Krai's own real district 67 -- confirmed live: a
        # coverage-ratio gate here wrongly skipped it, since a small city
        # district inside a huge krai never clears a whole-region
        # percentage threshold on its own).
        if not missing_here and leftover.area / region_poly.area < (1 - _REGION_COVERAGE_TOLERANCE):
            continue  # ordinary cross-source noise -- not a real gap

        if missing_here:
            pieces = _equal_area_split(leftover, len(missing_here))
            # Deterministic (not real) assignment of a piece to a real
            # district number -- sorted west-to-east by each piece's own
            # centroid, purely so a re-run of this same real data
            # reproduces the same real output.
            pieces = sorted(pieces, key=lambda p: p.centroid.x)
            for number, piece in zip(missing_here, pieces):
                if piece.is_empty:
                    print(f"  WARNING: real district {number} in '{region_id}' got an empty approximate piece -- skipped")
                    continue
                new_features.append({
                    "type": "Feature",
                    "id": str(number),
                    "properties": {"number": number, "regionId": region_id, "approximate": True},
                    "geometry": mapping(piece),
                })
                filled_numbers.add(number)
        elif matched_here:
            # Every real number in this region already has a real name
            # match -- a real 2026 merge/redraw that kept an old name (see
            # this function's own docstring, case 2). Absorb the real
            # leftover into whichever already-matched real district sits
            # geometrically closest to it.
            nearest = min(matched_here, key=lambda n: shape(features_by_number[n]["geometry"]).distance(leftover))
            feat = features_by_number[nearest]
            expanded = _clean_polygon(unary_union([shape(feat["geometry"]), leftover]))
            feat["geometry"] = mapping(expanded)
            feat["properties"]["approximate"] = True
            filled_numbers.add(nearest)
            print(f"  Real district {nearest} in '{region_id}' absorbed a real leftover area its 2016-law name match didn't cover (real 2026 merge/redraw)")

    print(f"  Filled/expanded {len(filled_numbers)} real districts with an approximate (non-real) boundary across {len(numbers_by_region)} region(s) checked")
    return {"type": "FeatureCollection", "features": new_features}, matched_numbers | filled_numbers


def _unwrap_antimeridian(geom):
    """A real region whose own geometry straddles the raw antimeridian
    (Chukotka Autonomous Okrug is the only one of Russia's real 83
    regions that does) is typically pre-split by its own source data
    into two separate polygon pieces, each individually valid, joined
    only by an artificial "cut" edge that runs along the antimeridian
    itself -- invisible under a normal, non-rotated Mercator projection
    (where that cut sits exactly at the map's own left/right edge) but
    rendered as a real, visible stray line cutting across the MIDDLE of
    the map by this app's own real rotate([-11, 0]) projection (used
    specifically to keep Chukotka contiguous on screen -- see
    renderRussiaRegions' own comment in map_app.js), since rotating the
    projection moves WHERE that real pre-existing cut becomes visible
    without actually healing it. Confirmed live, real, and reported: a
    stray real line/scribble cutting across Chukotka's own real shape on
    this app's own Federal Districts map.

    Fixed here, once, at the data level: any of this region's own real
    sub-polygons sitting on the WESTERN (negative-longitude) side of the
    antimeridian are shifted +360 degrees so they sit numerically
    adjacent to their own real eastern counterparts instead of 360
    degrees away, then unioned back together -- dissolving the real
    shared cut edge into one seamless real shape (confirmed live: 446
    real sub-polygons become 444, the two real mainland halves merging
    into one). Left deliberately UNWRAPPED (longitude > 180) in the
    geometry this returns, rather than wrapped back to the standard
    -180..180 GeoJSON range: this app's own D3 rendering re-normalizes
    every point independently regardless of its own raw numeric value
    (confirmed live -- projecting longitude 185 and -175 produces the
    identical real screen position), so an unwrapped value projects
    exactly like its wrapped equivalent for any ONE point -- what
    actually matters for a real, visibly continuous line is that
    CONSECUTIVE points along the same real ring stay numerically close
    to each other instead of jumping across a 360-degree discontinuity,
    which only unwrapping (never wrapping back) guarantees. A region
    that doesn't straddle the antimeridian at all is returned
    unchanged."""
    minx, _, maxx, _ = geom.bounds
    if not (minx < -170 and maxx > 170):
        return geom
    parts = [geom] if geom.geom_type == "Polygon" else list(geom.geoms)
    shifted = [translate(p, xoff=360) if p.bounds[2] < 0 else p for p in parts]
    return unary_union(shifted)


# Below this real area (in square degrees), a real sub-polygon is
# dropped by _drop_tiny_fragments rather than kept -- confirmed live
# against Sakha Republic's own real geometry (the most extreme real
# case in Russia) before picking this number. Its own real Lena River
# Delta -- a famously intricate real maze of channels and islets, not a
# data bug -- is made of 85 real, INDIVIDUALLY VALID sub-polygons
# (confirmed live via a direct plot of the raw real geometry), densely
# interleaved with each other; the largest real one is only 0.43 square
# degrees. Its own real genuinely-distinct offshore islands (the New
# Siberian Islands group) start at 1.48 square degrees, with a real,
# clean gap between the two clusters and nothing real in between --
# confirmed live, not assumed. 0.5 sits in that real gap: keeps every
# real, visibly-distinct island while dropping the real delta-channel
# clutter that reads, at this app's own whole-country zoom, as a dense
# real "scribble" (confirmed both by direct visual report and by
# plotting the raw geometry) rather than real, legible island shapes.
_TINY_FRAGMENT_AREA_THRESHOLD = 0.5


def _drop_tiny_fragments(geom):
    """Drops any real sub-polygon of a MultiPolygon smaller than
    _TINY_FRAGMENT_AREA_THRESHOLD -- see that constant's own docstring.
    A Polygon (already just one real part) or a MultiPolygon with
    nothing real to drop is returned unchanged; a MultiPolygon that
    would lose EVERY real part (should never happen against Russia's
    own real 83 regions, each with a real, large main landmass) keeps
    its own real single largest part rather than ever returning an
    empty real geometry."""
    if geom.geom_type != "MultiPolygon":
        return geom
    kept = [p for p in geom.geoms if p.area >= _TINY_FRAGMENT_AREA_THRESHOLD]
    if not kept:
        kept = [max(geom.geoms, key=lambda p: p.area)]
    return kept[0] if len(kept) == 1 else MultiPolygon(kept)


def build_regions_geojson(raw_geojson: dict, region_names_in_use: set[str]) -> dict:
    """Real region boundaries, simplified for web performance (same
    "don't ship full-resolution geometry" rule as every other country's
    own boundary build in this app) -- only for regions that actually
    have at least one real non-disputed constituency matched to them
    (drops Crimea/Sevastopol even though the raw source has real shapes
    for both -- see this module's own docstring)."""
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", suffix=".geojson", delete=False, encoding="utf-8") as f:
        json.dump(raw_geojson, f)
        tmp_path = f.name
    gdf = gpd.read_file(tmp_path)
    gdf["norm"] = gdf["region"].map(_normalize_region)
    gdf = gdf[gdf["norm"].isin(region_names_in_use)].copy()
    # Chukotka's own real antimeridian-straddling shape needs its real
    # pre-split pieces merged BEFORE simplification (see
    # _unwrap_antimeridian's own docstring for the real, confirmed
    # stray-line bug this fixes) -- every other real region's geometry
    # passes through unchanged.
    gdf["geometry"] = gdf.geometry.map(_unwrap_antimeridian)
    gdf["geometry"] = gdf.geometry.simplify(0.01, preserve_topology=True)
    # Sakha Republic's own real Lena Delta coastline (and any other real
    # region with similarly dense real offshore-island/delta-channel
    # clutter) reads as a real, dense stray-line "scribble" at this
    # app's own whole-country zoom -- see _drop_tiny_fragments' own
    # docstring for why this is real, valid geometry, not a bug.
    gdf["geometry"] = gdf.geometry.map(_drop_tiny_fragments)

    features = []
    for _, row in gdf.iterrows():
        region_id = region_id_en(row["norm"])
        features.append({
            "type": "Feature",
            "id": region_id,
            "properties": {"id": region_id, "name": region_name_en(row["norm"])},
            "geometry": json.loads(gpd.GeoSeries([row.geometry], crs=4326).to_json())["features"][0]["geometry"],
        })
    return {"type": "FeatureCollection", "features": features}


def build_country_geojson(raw_geojson: dict, region_names_in_use: set[str]) -> dict:
    """Russia's own real whole-country outline -- the SAME real 83 region
    shapes russia_regions.geojson's own features dissolve out of (unioned
    at full source resolution, simplified only once after), not a
    separately-sourced/simplified shape. Same real fix as Sweden's own
    build_country_geojson/renderSwedenSilhouette (see that module's own
    docstring): reusing this app's generic world_countries_detailed.
    geojson for Russia's own silhouette measurably does NOT line up with
    russia_regions.geojson's own real extent (different source, different
    simplification), which visibly changes the apparent zoom/size the
    instant the real region map replaces the silhouette. Unioning from
    THIS SAME source guarantees the two are pixel-consistent."""
    import tempfile

    with tempfile.NamedTemporaryFile(mode="w", suffix=".geojson", delete=False, encoding="utf-8") as f:
        json.dump(raw_geojson, f)
        tmp_path = f.name
    gdf = gpd.read_file(tmp_path)
    gdf["norm"] = gdf["region"].map(_normalize_region)
    gdf = gdf[gdf["norm"].isin(region_names_in_use)].copy()
    union = gdf.union_all()
    simplified = gpd.GeoSeries([union], crs=4326).simplify(0.01, preserve_topology=True).iloc[0]
    return {
        "type": "FeatureCollection",
        "features": [{
            "type": "Feature",
            "id": "RUS",
            "properties": {"name": "Russia"},
            "geometry": json.loads(gpd.GeoSeries([simplified], crs=4326).to_json())["features"][0]["geometry"],
        }],
    }


def _candidate_json(c: client.Candidate) -> dict:
    return {
        "party": PARTY_NAME_EN.get(c.party, c.party),
        "name": transliterate_ru(c.name),
        "status": "Registered",  # only non-withdrawn candidates ever reach this (see _constituency_json)
        "withdrawn": c.withdrawn,
        "smartVotingEndorsed": c.smart_voting_endorsed,
        "votes": c.votes,
        "pct": c.pct,
        "elected": c.elected,   # the declared winner (known for every district; votes are published for only some)
        "color": PARTY_COLORS.get(c.party, DEFAULT_PARTY_COLOR),
    }


def _constituency_json(c: client.Constituency) -> dict:
    built = {
        "number": c.number,
        "name": transliterate_ru(c.name),
        "region": DISPUTED_REGION_NAME_EN.get(c.region, c.region) if c.is_disputed_territory else region_name_en(_normalize_region(c.region)),
        "candidates": [_candidate_json(cand) for cand in c.candidates if not cand.withdrawn],
        "invalidBallots": c.invalid_ballots,
        "turnoutPct": c.turnout_pct,
    }
    # Shares of the votes for the candidates (the CEC's also count spoilt ballots, given beside them as invalidBallots).
    if all(row["votes"] is not None for row in built["candidates"]):
        vote_shares.restate_rows(built["candidates"])
    return built


def build_results_json(
    constituencies: list[client.Constituency],
    party_summary: list[client.PartyNominationSummary],
    federal_district: list[client.FederalDistrictPartyResult],
    final_parties: list[client.FinalPartyResult] | None = None,
    final_totals: client.FinalTotals | None = None,
) -> dict:
    """{nationalSummary: [...], federalDistrict: [...], regions: {regionId:
    {name, constituencies: [...]}}, disputedTerritoryConstituencies: [...]}
    -- constituencies are
    grouped by their own real region (matched via _normalize_region/
    region_id_en, the SAME id build_regions_geojson's own features use,
    so a frontend can join the two directly), except the 11 real
    disputed-territory ones (see DISPUTED_TERRITORY_REGIONS), kept in
    their own separate bucket since they have no real region polygon to
    attach to on this app's own map.
    """
    regions: dict[str, dict] = {}
    disputed: list[dict] = []
    for c in constituencies:
        cj = _constituency_json(c)
        if c.is_disputed_territory:
            disputed.append(cj)
            continue
        region_id = region_id_en(_normalize_region(c.region))
        bucket = regions.setdefault(region_id, {"name": region_name_en(_normalize_region(c.region)), "constituencies": []})
        bucket["constituencies"].append(cj)

    national_summary = [
        {
            "party": PARTY_NAME_EN.get(p.party, p.party),
            "nominated": p.nominated,
            "lostNomineeStatus": p.lost_nominee_status,
            "registrationRefused": p.registration_refused,
            "withdrewAfterRegistration": p.withdrew_after_registration,
            "registered": p.registered,
            "color": PARTY_COLORS.get(p.party, DEFAULT_PARTY_COLOR),
            "leader": PARTY_LEADERS.get(p.party),
        }
        for p in party_summary
    ]
    # The party-list ("federal district") half of the Duma's mixed system
    # -- see client.parse_federal_district_results's own docstring for why
    # `seats` is always None here (Wikipedia's own editors haven't
    # confirmed a real allocation yet as of this build) and why `asOfPct`
    # can legitimately differ party-to-party (a small below-threshold
    # party's own row can go stale earlier than the page's newest column).
    federal_district_json = [
        {
            "party": PARTY_NAME_EN.get(p.party, p.party),
            "pct": p.pct,
            "asOfPct": p.as_of_pct,
            "seats": None,
            "color": PARTY_COLORS.get(p.party, DEFAULT_PARTY_COLOR),
            "leader": PARTY_LEADERS.get(p.party),
        }
        for p in federal_district
    ]
    # The CEC's own final table (announced 2026-09-25), when the page
    # carries it: the party-list rows are replaced by the final vote
    # counts/percentages and gain the CEC's real list/constituency/total
    # seat counts; self-nominated winners have no list, so they get their
    # own `independentSeats` entry rather than a fabricated list row.
    independent_seats = None
    final_totals_json = None
    if final_parties:
        final_rows = []
        for p in final_parties:
            if p.votes is None:
                independent_seats = p.constituency_seats
                continue
            final_rows.append({
                "party": PARTY_NAME_EN.get(p.party, p.party),
                "votes": p.votes,
                "pct": p.pct,
                "asOfPct": 100.0,
                "listSeats": p.list_seats,
                "constituencySeats": p.constituency_seats,
                "seats": p.total_seats,
                "color": PARTY_COLORS.get(p.party, DEFAULT_PARTY_COLOR),
                "leader": PARTY_LEADERS.get(p.party),
            })
        federal_district_json = final_rows
        if final_totals:
            final_totals_json = {
                "validBallots": final_totals.valid_ballots,
                "invalidBallots": final_totals.invalid_ballots,
                "ballotsIssued": final_totals.ballots_issued,
                "registeredVoters": final_totals.registered_voters,
                "turnoutPct": final_totals.turnout_pct,
            }
    vote_shares.restate_rows(federal_district_json)        # every list on the ballot is a row here: shares of the votes for the lists
    return {
        "electionDates": {"start": "2026-09-18", "end": "2026-09-20"},
        "nationalSummary": national_summary,
        "federalDistrict": federal_district_json,
        "federalDistrictIsFinal": bool(final_parties),
        "independentSeats": independent_seats,
        "nationalTotals": final_totals_json,
        "regions": regions,
        "disputedTerritoryConstituencies": disputed,
    }


def decided_districts_in_json(results: dict) -> int:
    """How many of the 225 single-mandate districts have a decided winner in a results file (a vote count with a leader, or a candidate marked elected)."""
    districts = [c for region in results.get("regions", {}).values() for c in region.get("constituencies", [])] + list(results.get("disputedTerritoryConstituencies", []))
    return sum(1 for d in districts if any(k.get("elected") or k.get("votes") is not None for k in d.get("candidates", [])))


async def build_and_write_all() -> list[client.Constituency]:
    """Fetches Russian Wikipedia's current live results page and rewrites
    russia_duma_results.json (every run) and russia_regions.geojson
    (first run only -- boundaries don't change between polls). Returns
    the parsed constituencies so a caller (see
    app/services/russia_duma_updater.py) can decide whether a real
    result has been declared yet."""
    wikitext = client.fetch_wikitext()
    if wikitext is None:
        raise RuntimeError("Real Russian Wikipedia results page not reachable -- aborting, not guessing")

    constituencies = client.parse_constituencies(wikitext)
    if len(constituencies) != 225:
        raise RuntimeError(
            f"Expected all 225 real single-mandate constituencies, parsed {len(constituencies)} -- "
            "aborting rather than writing a real, incomplete-looking file silently"
        )
    party_summary = client.parse_nomination_summary(wikitext)

    # Winners for every district: the page above publishes votes for only some districts, but the list of elected deputies names all
    # 225 winners (see client.parse_elected_members). Never fatal: without it the map just keeps the winners it can derive from votes.
    try:
        deputies_wikitext = client.fetch_deputies_wikitext()
        members = client.parse_elected_members(deputies_wikitext) if deputies_wikitext else {}
        constituencies, warnings = client.mark_elected(constituencies, members)
        print(f"  Elected winners: {len(members)} listed, {sum(1 for c in constituencies if any(x.elected for x in c.candidates))} matched")
        for w in warnings:
            print(f"  WARNING: {w}")
    except Exception as exc:
        print(f"  WARNING: elected-deputies fetch/parse failed ({exc}) -- districts without published votes stay undecided")

    # The party-list ("federal district") half of the Duma's mixed system
    # lives on a DIFFERENT real page (see client.MAIN_PAGE_TITLE's own
    # comment) -- fetched separately here. Never fatal on its own: this
    # page (and this specific table on it) is real and live but not the
    # one this whole build already depends on above, so a fetch hiccup
    # here shouldn't block the single-mandate results this function
    # already has in hand from writing at all.
    main_page_wikitext = None
    try:
        main_page_wikitext = client.fetch_main_page_wikitext()
        federal_district = client.parse_federal_district_results(main_page_wikitext) if main_page_wikitext else []
    except Exception as exc:
        print(f"  WARNING: real federal-district (party-list) fetch/parse failed ({exc}) -- writing an empty list this time")
        federal_district = []

    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    final_parties, final_totals = [], None
    try:
        if main_page_wikitext:
            final_parties, final_totals = client.parse_final_results(main_page_wikitext)
    except Exception as exc:
        print(f"  WARNING: final CEC results table parse failed ({exc}) -- keeping preliminary party-list numbers")
    results_json = build_results_json(constituencies, party_summary, federal_district, final_parties, final_totals)

    # Real region boundaries are built FIRST (moved ahead of the district
    # block below) -- fill_missing_district_boundaries needs russia_
    # regions.geojson to already exist so it has each affected region's
    # own real shape to subdivide.
    regions_path = STATIC_DATA_DIR / "russia_regions.geojson"
    country_path = STATIC_DATA_DIR / "russia_country.geojson"
    if not regions_path.exists() or not country_path.exists():
        print("Fetching real Russian federal-subject boundaries (one-time)...")
        raw_geojson = await fetch_regions_geojson()
        region_ids_in_use = set(results_json["regions"].keys())
        # From the real, still-Cyrillic constituency data itself (never
        # results_json["regions"]' own "name" field, which is already the
        # translated English display name by this point and would
        # normalize to nothing real).
        region_names_in_use = {
            _normalize_region(c.region) for c in constituencies if not c.is_disputed_territory
        }
        if not regions_path.exists():
            regions_geojson = build_regions_geojson(raw_geojson, region_names_in_use)
            atomic_write_json(regions_path, regions_geojson)
            matched_ids = {f["id"] for f in regions_geojson["features"]}
            missing = region_ids_in_use - matched_ids
            if missing:
                print(f"  WARNING: {len(missing)} real region(s) with real constituencies have no matched boundary: {missing}")
            print(f"Wrote russia_regions.geojson ({len(regions_geojson['features'])} regions)")
        else:
            print("russia_regions.geojson already exists -- skipping (boundaries don't change between polls)")
        if not country_path.exists():
            country_geojson = build_country_geojson(raw_geojson, region_names_in_use)
            atomic_write_json(country_path, country_geojson)
            print("Wrote russia_country.geojson")
        else:
            print("russia_country.geojson already exists -- skipping (boundaries don't change between polls)")
    else:
        print("russia_regions.geojson/russia_country.geojson already exist -- skipping (boundaries don't change between polls)")

    # Real (matched) + approximate/fabricated (see fill_missing_district_
    # boundaries's own docstring) per-district boundaries -- built once
    # and cached, same "boundaries don't change between polls" convention
    # as russia_regions.geojson above. On every later run (the file
    # already exists), matched_numbers is read straight back off that
    # cached file rather than re-fetching/re-splitting again just to mark
    # hasBoundary. A genuine fetch/match failure on the FIRST run is
    # logged but never fatal to the whole real results write (writes an
    # empty districts file rather than blocking real candidate/vote data
    # from updating; every constituency's own hasBoundary just reads
    # False until a later run succeeds).
    districts_path = STATIC_DATA_DIR / "russia_districts.geojson"
    terr_by_number: dict[int, str] | None = None
    if districts_path.exists():
        with open(districts_path, encoding="utf-8") as f:
            cached_districts = json.load(f)
        matched_numbers = {feat["properties"]["number"] for feat in cached_districts["features"]}
    else:
        try:
            raw_district_geojson = await fetch_district_boundaries_raw()
            districts_geojson, matched_numbers, terr_by_number = build_district_boundaries_geojson(raw_district_geojson, constituencies)
            with open(regions_path, encoding="utf-8") as f:
                regions_geojson_for_fill = json.load(f)
            districts_geojson, matched_numbers = fill_missing_district_boundaries(
                districts_geojson, matched_numbers, constituencies, regions_geojson_for_fill,
            )
        except Exception as exc:
            print(f"  WARNING: real district boundary fetch/match/fill failed ({exc}) -- writing an empty districts file this time")
            districts_geojson, matched_numbers = {"type": "FeatureCollection", "features": []}, set()
        atomic_write_json(districts_path, districts_geojson)
        print(f"Wrote russia_districts.geojson ({len(districts_geojson['features'])} of 225 districts)")

    # The municipal subdivisions shown inside a district's detail view are no longer one big file built here: they are one small file per
    # district under static/data/russia_subdivisions/, built from the law's district composition by
    # ingestion/build_russia_district_subdivisions.py (build_district_subdivisions_geojson above is kept only for reference).

    for region in results_json["regions"].values():
        for c in region["constituencies"]:
            c["hasBoundary"] = c["number"] in matched_numbers
    for c in results_json["disputedTerritoryConstituencies"]:
        c["hasBoundary"] = False  # never real -- see this module's own docstring

    # Regression guard: a source page that changes layout can parse "successfully" into far less than before (it once dropped 150 of 225 declared winners overnight). A refresh that
    # decides fewer districts than the file already on disk is refused, so the last good results stay.
    existing_path = STATIC_DATA_DIR / "russia_duma_results.json"
    if existing_path.exists():
        before = decided_districts_in_json(json.loads(existing_path.read_text(encoding="utf-8")))
        after = decided_districts_in_json(results_json)
        if after < before:
            raise RuntimeError(f"Refresh decides {after} districts but the file on disk decides {before} -- the source page probably changed layout; keeping the previous file")
    atomic_write_json(STATIC_DATA_DIR / "russia_duma_results.json", results_json)
    print(
        f"Wrote russia_duma_results.json ({len(constituencies)} constituencies, "
        f"{len(results_json['regions'])} regions, {len(results_json['disputedTerritoryConstituencies'])} disputed-territory, "
        f"{len(results_json['federalDistrict'])} federal-district parties)"
    )

    return constituencies


async def main() -> None:
    await build_and_write_all()


if __name__ == "__main__":
    asyncio.run(main())

"""The free publisher RSS feeds behind the news ticker, and the words that tie a story to a country (read by election_news.py).

Every feed here was fetched from the live server on 2026-12-06 with the client name election_news sends, and its robots.txt permits it. Publishers that
refuse the server or disallow automated clients are left out, not worked around (Times of Israel and Balkan Insight by robots.txt; Slovenia Times,
Bangkok Post, The National and others by refusing the server). Only headline text is shown; each stored story keeps its publisher and link.

Three kinds of feed:
  world  -- covers many countries: a story belongs to each country its HEADLINE names. (Never the United States: every world feed mentions
            it daily, mostly in passing, so U.S. politics comes from the U.S. feeds only.)
  tag    -- a publisher's page about one country: the headline or summary must name that country (such pages carry passing mentions).
  local  -- reports from inside one country: every story is that country's unless the headline is about somewhere else.
"""
from __future__ import annotations

from typing import NamedTuple
from urllib.parse import urlsplit


class Source(NamedTuple):
    publisher: str
    url: str
    kind: str
    countries: tuple[str, ...]
    hosts: frozenset[str]
    language: str = "en"


def _source(publisher: str, url: str, kind: str, *countries: str, hosts: tuple[str, ...] = (), language: str = "en") -> Source:
    return Source(publisher, url, kind, countries, frozenset(hosts) or frozenset({urlsplit(url).hostname}), language)


_BBC = ("www.bbc.co.uk", "www.bbc.com", "bbc.com")


def _bbc(path: str, kind: str = "world", *countries: str) -> Source:
    return _source("BBC", f"https://feeds.bbci.co.uk/news/{path}/rss.xml", kind, *countries, hosts=_BBC)


def _guardian(path: str, kind: str = "world", *countries: str) -> Source:
    return _source("The Guardian", f"https://www.theguardian.com/{path}/rss", kind, *countries)


def _the_local(code: str, country: str) -> Source:
    return _source("The Local", f"https://feeds.thelocal.com/rss/{code}", "local", country, hosts=(f"www.thelocal.{code}",))


# The Guardian's page for each country (the three marked "local" below are its politics desks).
_GUARDIAN_TAGS = {
    "algeria": "Algeria", "andorra": "Andorra", "angola": "Angola", "antigua-and-barbuda": "Antigua and Barbuda", "argentina": "Argentina",
    "barbados": "Barbados", "brazil": "Brazil", "bulgaria": "Bulgaria", "burundi": "Burundi", "canada": "Canada", "colombia": "Colombia",
    "costa-rica": "Costa Rica", "denmark": "Denmark", "el-salvador": "El Salvador", "estonia": "Estonia", "faroe-islands": "Faroe Islands",
    "fiji": "Fiji", "finland": "Finland", "france": "France", "gambia": "The Gambia", "germany": "Germany", "greece": "Greece",
    "guatemala": "Guatemala", "hungary": "Hungary", "iceland": "Iceland", "israel": "Israel", "italy": "Italy", "japan": "Japan",
    "kazakhstan": "Kazakhstan", "kenya": "Kenya", "kyrgyzstan": "Kyrgyzstan", "latvia": "Latvia", "lesotho": "Lesotho", "libya": "Libya",
    "malta": "Malta", "mexico": "Mexico", "mongolia": "Mongolia", "montenegro": "Montenegro", "morocco": "Morocco", "nepal": "Nepal",
    "newzealand": "New Zealand", "palestinian-territories": "Palestine", "papua-new-guinea": "Papua New Guinea", "peru": "Peru",
    "poland": "Poland", "portugal": "Portugal", "russia": "Russia", "serbia": "Serbia", "slovakia": "Slovakia", "slovenia": "Slovenia",
    "south-korea": "South Korea", "south-sudan": "South Sudan", "spain": "Spain", "sweden": "Sweden", "switzerland": "Switzerland", "taiwan": "Taiwan",
    "thailand": "Thailand", "timor-leste": "Timor-Leste", "united-arab-emirates": "United Arab Emirates",
}

_ALLAFRICA = {"algeria": "Algeria", "angola": "Angola", "burundi": "Burundi", "gambia": "The Gambia", "kenya": "Kenya", "lesotho": "Lesotho",
              "libya": "Libya", "morocco": "Morocco", "southsudan": "South Sudan"}

SOURCES: tuple[Source, ...] = (
    # Wide coverage
    _bbc("world"), _bbc("world/africa"), _bbc("world/europe"), _bbc("world/asia"), _bbc("world/latin_america"), _bbc("world/middle_east"),
    _bbc("world/us_and_canada", "local", "United States"), _bbc("northern_ireland/northern_ireland_politics"),
    _guardian("world"),
    _source("Al Jazeera", "https://www.aljazeera.com/xml/rss/all.xml", "world", hosts=("www.aljazeera.com", "aljazeera.com")),
    _source("DW", "https://rss.dw.com/rdf/rss-en-all", "world", hosts=("www.dw.com",)),
    *(_source("France 24", f"https://www.france24.com/en/{path}rss", "world")
      for path in ("", "africa/", "americas/", "asia-pacific/", "europe/", "middle-east/", "france/")),
    _source("RFI", "https://www.rfi.fr/en/rss", "world"),
    _source("The Diplomat", "https://thediplomat.com/feed/", "world"),
    _source("European Western Balkans", "https://europeanwesternbalkans.com/feed/", "world"),
    _source("Latin America Reports", "https://latinamericareports.com/feed/", "world"),
    _source("RNZ", "https://www.rnz.co.nz/rss/pacific.xml", "world"),
    _source("The Times of Central Asia", "https://timesca.com/feed/", "world"),
    # One country's page on a wider publisher
    *(_guardian(f"world/{slug}", "tag", country) for slug, country in _GUARDIAN_TAGS.items()),
    _guardian("politics", "local", "United Kingdom"),
    _guardian("us-news/us-politics", "local", "United States"),
    _source("NPR", "https://feeds.npr.org/1014/rss.xml", "local", "United States", hosts=("www.npr.org",)),
    _guardian("australia-news/australian-politics", "local", "Australia"),
    *(_source("AllAfrica", f"https://allafrica.com/tools/headlines/rdf/{slug}/headlines.rdf", "local", country) for slug, country in _ALLAFRICA.items()),
    # Reporting from inside the country
    # Andorra, Burundi and Guatemala have little or no English reporting that serves the website, so one outlet each is in the country's own language.
    _source("Bondia", "https://www.bondia.ad/rss.xml", "local", "Andorra", language="ca"),
    _source("Iwacu", "https://www.iwacu-burundi.org/feed/", "local", "Burundi", language="fr"),
    _source("La Hora", "https://lahora.gt/feed/", "local", "Guatemala", language="es"),
    _source("Antigua Observer", "https://antiguaobserver.com/feed/", "local", "Antigua and Barbuda"),
    _source("Buenos Aires Times", "https://www.batimes.com.ar/feed", "local", "Argentina"),
    _source("Barbados Today", "https://barbadostoday.bb/feed/", "local", "Barbados"),
    _source("Agência Brasil", "https://agenciabrasil.ebc.com.br/en/rss/politica/feed.xml", "local", "Brazil"),
    _source("BTA", "https://www.bta.bg/en/rss/free", "local", "Bulgaria"),
    _source("CBC", "https://www.cbc.ca/webfeed/rss/rss-politics", "local", "Canada"),
    _source("Colombia Reports", "https://colombiareports.com/feed/", "local", "Colombia"),
    _source("The Tico Times", "https://ticotimes.net/feed", "local", "Costa Rica"),
    _the_local("dk", "Denmark"),
    _source("El Salvador in English", "https://elsalvadorinenglish.com/feed/", "local", "El Salvador"),
    _source("ERR", "https://news.err.ee/rss", "local", "Estonia"),
    _source("Local.fo", "https://local.fo/feed/", "local", "Faroe Islands"),
    _source("FBC News", "https://www.fbcnews.com.fj/feed/", "local", "Fiji"),
    _source("Yle", "https://yle.fi/rss/news", "local", "Finland"),
    _the_local("de", "Germany"),
    _source("Alkamba Times", "https://alkambatimes.com/feed/", "local", "The Gambia"),
    _source("Greek Reporter", "https://greekreporter.com/feed/", "local", "Greece"),
    _source("Hungary Today", "https://hungarytoday.hu/feed/", "local", "Hungary"),
    _source("Daily News Hungary", "https://dailynewshungary.com/feed/", "local", "Hungary"),
    _source("RÚV", "https://www.ruv.is/rss/english", "local", "Iceland"),
    _source("Iceland Review", "https://www.icelandreview.com/feed/", "local", "Iceland"),
    _the_local("it", "Italy"),
    _source("The Japan Times", "https://www.japantimes.co.jp/feed/", "local", "Japan"),
    _source("The Astana Times", "https://astanatimes.com/feed/", "local", "Kazakhstan"),
    _source("24.kg", "https://24.kg/english/rss/", "local", "Kyrgyzstan"),
    _source("AKIpress", "https://akipress.com/rss/", "local", "Kyrgyzstan"),
    _source("LSM", "https://eng.lsm.lv/rss/", "local", "Latvia"),
    _source("Times of Malta", "https://rss.timesofmalta.com/", "local", "Malta", hosts=("timesofmalta.com",)),
    _source("Mexico News Daily", "https://mexiconewsdaily.com/feed/", "local", "Mexico"),
    _source("Mongolia Weekly", "https://www.mongoliaweekly.org/blog-feed.xml", "local", "Mongolia"),
    _source("OnlineKhabar", "https://english.onlinekhabar.com/feed", "local", "Nepal"),
    _source("RNZ", "https://www.rnz.co.nz/rss/political.xml", "local", "New Zealand"),
    _source("Post-Courier", "https://www.postcourier.com.pg/feed/", "local", "Papua New Guinea"),
    _source("Andina", "https://andina.pe/ingles/rss.aspx", "local", "Peru"),
    _source("Notes from Poland", "https://notesfrompoland.com/feed/", "local", "Poland"),
    _source("The Portugal News", "https://www.theportugalnews.com/rss", "local", "Portugal"),
    _source("Portugal Resident", "https://www.portugalresident.com/feed/", "local", "Portugal"),
    _source("The Moscow Times", "https://www.themoscowtimes.com/rss/news", "local", "Russia"),
    _source("The Slovak Spectator", "https://spectator.sme.sk/rss", "local", "Slovakia"),
    _source("TASR", "https://newsnow.tasr.sk/rss/", "local", "Slovakia"),
    _source("Government of Slovenia", "https://www.gov.si/en/news/rss", "local", "Slovenia"),
    _source("Yonhap News Agency", "https://en.yna.co.kr/RSS/news.xml", "local", "South Korea", hosts=("en.yna.co.kr",)),
    _source("The Korea Herald", "https://www.koreaherald.com/rss/newsAll", "local", "South Korea", hosts=("www.koreaherald.com", "koreaherald.com")),
    _source("Radio Tamazuj", "https://www.radiotamazuj.org/en/feed", "local", "South Sudan"),
    _the_local("es", "Spain"),
    _the_local("se", "Sweden"),
    _the_local("ch", "Switzerland"),
    _source("Focus Taiwan", "https://feeds.feedburner.com/rsscna/engnews", "local", "Taiwan", hosts=("focustaiwan.tw",)),
    _source("Taipei Times", "https://www.taipeitimes.com/xml/index.rss", "local", "Taiwan"),
    _source("Khaosod English", "https://www.khaosodenglish.com/feed/", "local", "Thailand"),
    _source("Prachatai", "https://prachataienglish.com/rss.xml", "local", "Thailand"),
    _source("Tatoli", "https://en.tatoli.tl/feed/", "local", "Timor-Leste"),
    _source("Khaleej Times", "https://www.khaleejtimes.com/stories.rss", "local", "United Arab Emirates"),
    _source("Gulf News", "https://gulfnews.com/stories.rss", "local", "United Arab Emirates"),
)

# Words that mean a story is about the country. Matched with their capitals ("US" is not "us").
ALIASES: dict[str, tuple[str, ...]] = {
    "Algeria": ("Algeria", "Algerian", "Algiers"),
    "Andorra": ("Andorra", "Andorran", "Andorrà", "Andorrana"),
    "Angola": ("Angola", "Angolan", "Luanda"),
    "Antigua and Barbuda": ("Antigua", "Barbuda", "Antiguan"),
    "Argentina": ("Argentina", "Argentine", "Argentinian", "Buenos Aires", "Milei"),
    "Australia": ("Australia", "Australian", "Canberra", "Albanese", "Sydney", "Melbourne"),
    "Barbados": ("Barbados", "Barbadian", "Bajan", "Bridgetown"),
    "Brazil": ("Brazil", "Brazilian", "Brasília", "Brasilia", "Lula"),
    "Bulgaria": ("Bulgaria", "Bulgarian", "Sofia"),
    "Burundi": ("Burundi", "Burundian", "Bujumbura", "Gitega"),
    "Canada": ("Canada", "Canadian", "Ottawa", "Quebec", "Ontario", "Alberta", "British Columbia", "Manitoba", "Saskatchewan", "Nova Scotia",
               "New Brunswick", "Newfoundland", "Prince Edward Island"),
    "Colombia": ("Colombia", "Colombian", "Bogotá", "Bogota"),
    "Costa Rica": ("Costa Rica", "Costa Rican", "San José"),
    "Denmark": ("Denmark", "Danish", "Dane", "Danes", "Copenhagen", "Folketing"),
    "El Salvador": ("El Salvador", "Salvadoran", "San Salvador", "Bukele"),
    "Estonia": ("Estonia", "Estonian", "Tallinn", "Riigikogu"),
    "Faroe Islands": ("Faroe", "Faroese", "Faroes", "Tórshavn"),
    "Fiji": ("Fiji", "Fijian", "Suva"),
    "Finland": ("Finland", "Finnish", "Finns", "Helsinki", "Eduskunta"),
    "France": ("France", "French", "Paris", "Macron", "Le Pen"),
    "Germany": ("Germany", "German", "Germans", "Berlin", "Bundestag", "Merz"),
    "Greece": ("Greece", "Greek", "Greeks", "Athens"),
    "Guatemala": ("Guatemala", "Guatemalan"),
    "Hungary": ("Hungary", "Hungarian", "Budapest", "Orbán", "Orban"),
    "Iceland": ("Iceland", "Icelandic", "Reykjavík", "Reykjavik", "Althing"),
    "Israel": ("Israel", "Israeli", "Israelis", "Knesset", "Netanyahu", "Jerusalem", "Eisenkot", "Tel Aviv"),
    "Italy": ("Italy", "Italian", "Rome", "Meloni"),
    "Japan": ("Japan", "Japanese", "Tokyo"),
    "Kazakhstan": ("Kazakhstan", "Kazakh", "Astana", "Tokayev"),
    "Kenya": ("Kenya", "Kenyan", "Kenyans", "Nairobi", "Ruto"),
    "Kyrgyzstan": ("Kyrgyzstan", "Kyrgyz", "Kyrgyzstani", "Bishkek"),
    "Latvia": ("Latvia", "Latvian", "Riga", "Saeima"),
    "Lesotho": ("Lesotho", "Basotho", "Maseru"),
    "Libya": ("Libya", "Libyan", "Tripoli", "Benghazi"),
    "Malta": ("Malta", "Maltese", "Valletta"),
    "Mexico": ("Mexico", "Mexican", "Mexicans", "Sheinbaum"),
    "Mongolia": ("Mongolia", "Mongolian", "Ulaanbaatar"),
    "Montenegro": ("Montenegro", "Montenegrin", "Podgorica"),
    "Morocco": ("Morocco", "Moroccan", "Rabat"),
    "Nepal": ("Nepal", "Nepali", "Nepalese", "Kathmandu"),
    "New Zealand": ("New Zealand", "Auckland", "Wellington", "NZ", "Māori"),
    "Palestine": ("Palestine", "Palestinian", "Palestinians", "Gaza", "West Bank", "Ramallah", "Hamas"),
    "Papua New Guinea": ("Papua New Guinea", "PNG", "Port Moresby", "Bougainville"),
    "Peru": ("Peru", "Peruvian", "Lima"),
    "Poland": ("Poland", "Polish", "Poles", "Warsaw", "Sejm", "Tusk"),
    "Portugal": ("Portugal", "Portuguese", "Lisbon"),
    "Russia": ("Russia", "Russian", "Russians", "Kremlin", "Moscow", "Putin"),
    "Serbia": ("Serbia", "Serbian", "Serbs", "Belgrade", "Vučić", "Vucic"),
    "Slovakia": ("Slovakia", "Slovak", "Slovaks", "Bratislava", "Fico"),
    "Slovenia": ("Slovenia", "Slovenian", "Slovene", "Ljubljana"),
    "South Sudan": ("South Sudan", "South Sudanese", "Juba"),
    "Spain": ("Spain", "Spanish", "Madrid", "Catalonia", "Sánchez"),
    "Sweden": ("Sweden", "Swedish", "Swedes", "Stockholm", "Riksdag"),
    "Switzerland": ("Switzerland", "Swiss", "Bern"),
    "South Korea": ("South Korea", "South Korean", "Seoul", "Yoon Suk Yeol", "Lee Jae Myung", "Lee Jae-myung"),
    "Taiwan": ("Taiwan", "Taiwanese", "Taipei"),
    "Thailand": ("Thailand", "Thai", "Thais", "Bangkok"),
    "The Gambia": ("Gambia", "Gambian", "Gambians", "Banjul"),
    "Timor-Leste": ("Timor-Leste", "East Timor", "Timorese", "Dili"),
    "United Arab Emirates": ("United Arab Emirates", "UAE", "Emirati", "Abu Dhabi", "Dubai"),
    "United Kingdom": ("United Kingdom", "UK", "U.K.", "Britain", "British", "Westminster", "Downing Street", "Scotland", "Scottish", "Wales",
                       "Welsh", "Northern Ireland", "Stormont", "London", "Burnham"),
    "United States": ("United States", "US", "U.S.", "American", "White House", "Trump", "Pentagon"),
}

# Places and people elsewhere: a "local" outlet's story headlined about one of these, with its own country nowhere in it, is foreign news.
ELSEWHERE: tuple[str, ...] = (
    "Ukraine", "Ukrainian", "Zelensky", "Zelenskyy", "Kyiv", "China", "Chinese", "Beijing", "India", "Indian", "Pakistan", "Pakistani", "Iran",
    "Iranian", "Tehran", "Iraq", "Syria", "Syrian", "Lebanon", "Hezbollah", "Saudi", "Yemen", "Houthi", "Houthis", "Qatar", "Egypt", "Turkey",
    "Turkish", "Nigeria", "Nigerian", "South Africa", "Korea", "Korean", "Myanmar", "Afghanistan", "Vietnam", "Philippines", "Indonesia",
    "Malaysia", "Singapore", "Cambodia", "Bangladesh", "Sri Lanka", "Uzbekistan", "Tajikistan", "Azerbaijan", "Armenia", "Georgia", "Belarus",
    "Romania", "Austria", "Netherlands", "Dutch", "Belgium", "Ireland", "Irish", "Norway", "Lithuania", "Czech", "Croatia", "Albania", "Kosovo",
    "Bosnia", "North Macedonia", "Cyprus", "Ethiopia", "Sudan", "Uganda", "Tanzania", "Rwanda", "Congo", "Somalia", "Zimbabwe", "Ghana",
    "Senegal", "Venezuela", "Venezuelan", "Cuba", "Cuban", "Chile", "Ecuador", "Bolivia", "Uruguay", "Paraguay", "Panama", "Honduras",
    "Nicaragua", "Haiti", "Jamaica", "Trinidad", "Vatican", "Pope", "Solomon Islands", "Vanuatu", "Samoa", "Tonga", "Kiribati", "Nauru",
    "Tunisia", "Tunisian", "Tunisians", "Jordanian", "Kuwait", "Oman", "Bahrain", "Mali", "Niger", "Cameroon", "Mozambique", "Zambia",
    "Malawi", "Madagascar", "Namibia", "Botswana", "Eritrea", "Djibouti", "Liberia", "Sierra Leone", "Gabon", "Togo", "Benin", "Ivory Coast",
    "Burkina Faso", "Mauritania", "Laos", "Brunei", "Bhutan", "Maldives", "Hong Kong", "Macau", "Tibet", "Kashmir", "Luxembourg", "Moldova",
    "Moldovan", "Liechtenstein", "Monaco", "Dominican Republic", "Belize", "Guyana", "Suriname", "Bahamas", "Puerto Rico", "Palau",
    "Micronesia", "Cook Islands", "Rarotonga",
)

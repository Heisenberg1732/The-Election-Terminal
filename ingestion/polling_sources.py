"""The reviewed registry of polling sources the collector runs (improvements.txt, worldwide poll collection reform, sections 2 and 4).

One entry per country (the U.S. is special-cased in the scheduler): where its polls come from, how to rebuild its served data, which Wikipedia pages to watch for a new revision, which files the
rebuild publishes and which API paths the browser reads them through. The entries describe the paths that exist today -- every one of them reads Wikipedia's "Opinion polling for ..." table, which is
the broad discovery source the plan keeps -- and say plainly what is NOT yet there: `direct_sources` lists a pollster's own free release page or feed ONLY once it has been verified (a working recent
release and a parser fixture); an empty list means "none verified", never "none exist". Nothing here is a claim of worldwide completeness.

Election dates are given only where this app already states them; a source with none is "quiet" until one is added. A source's check cadence follows its election (`phase`): frequent in the weeks before it, slower while it is far away, and slow again once it is over.
"""
from __future__ import annotations

import importlib
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable

from ingestion.atomic_write import atomic_write_json  # noqa: F401  (re-exported for builders that publish through the registry's files)

ACTIVE_WINDOW = timedelta(days=45)         # an election this close (or this recently over) gets the short interval
AFTERMATH = timedelta(days=7)

ACTIVE, QUIET, DONE = "active", "quiet", "done"
ACTIVE_INTERVAL = timedelta(minutes=15)    # Wikipedia revision checks, which are one cheap batched request
QUIET_INTERVAL = timedelta(hours=1)
DONE_INTERVAL = timedelta(hours=24)
RECONCILE_INTERVAL = timedelta(hours=24)   # a full rebuild at least this often, whatever the revisions say: finds moved pages, corrections and anything a check missed
ROSTER_INTERVAL = timedelta(hours=24)      # party / candidate rosters are slow-moving and never delay a poll check


def resolve(path: str) -> Callable:
    """'package.module:function' -> the function (imported on first use, so the registry itself is cheap to load)."""
    module, _, name = path.partition(":")
    return getattr(importlib.import_module(module), name)


@dataclass(frozen=True)
class PollingSource:
    key: str
    country: str                              # ISO3
    label: str
    scope: str                                # what the polls are about, so no source is mistaken for another election's
    run: str                                  # builder 'module:function' that rebuilds the served files
    wiki_pages: Callable[[], tuple[str, ...]]
    outputs: tuple[str, ...]                  # files under app/static/data this source publishes
    api_prefixes: tuple[str, ...]             # what the browser reads them through (used to refresh an open view)
    election_dates: tuple[date, ...] = ()
    roster: tuple[str, ...] = ()              # slow roster builders run on their own lane
    direct_sources: tuple[dict, ...] = field(default_factory=tuple)   # verified free publisher feeds/pages; empty = none verified yet
    notes: str = ""

    def phase(self, today: date) -> str:
        if not self.election_dates:
            return QUIET
        if today > max(self.election_dates) + AFTERMATH:
            return DONE
        upcoming = [d for d in self.election_dates if d >= today]
        if not upcoming:
            return ACTIVE                     # within the week after the last round
        return ACTIVE if min(upcoming) - today <= ACTIVE_WINDOW else QUIET

    def interval(self, today: date) -> timedelta:
        return {ACTIVE: ACTIVE_INTERVAL, QUIET: QUIET_INTERVAL, DONE: DONE_INTERVAL}[self.phase(today)]


def _titles(module: str, *names: str) -> Callable[[], tuple[str, ...]]:
    def load() -> tuple[str, ...]:
        mod = importlib.import_module(module)
        return tuple(getattr(mod, name) for name in names)
    return load


def _upcoming_president_titles() -> tuple[str, ...]:
    return tuple(page for page, _heading in importlib.import_module("app.services.upcoming_president_polling_client").PAGES.values())


def _legislature_titles() -> tuple[str, ...]:
    return tuple(importlib.import_module("app.services.legislature_polling_client").PAGES.values())


SOURCES: tuple[PollingSource, ...] = (
    PollingSource("brazil", "BRA", "Brazil -- presidential election", "first-round and Lula-vs-X runoff matchups", "ingestion.build_brazil_polls:main",
                  _titles("app.services.brazil_polling_client", "PAGE_TITLE"), ("brazil_polls.json",), ("/api/brazil/polling",),
                  (date(2026, 10, 4), date(2026, 10, 25))),
    PollingSource("israel", "ISR", "Israel -- Knesset election", "party seat estimates (seats, not vote share)", "ingestion.build_israel_polls:main",
                  _titles("app.services.israel_polling_client", "PAGE_TITLE"), ("israel_polls.json",), ("/api/israel/polling",), (date(2026, 10, 27),)),
    PollingSource("serbia", "SRB", "Serbia -- parliamentary election", "list vote share", "ingestion.build_serbia_polls:main",
                  _titles("app.services.serbia_polling_client", "PAGE_TITLE"), ("serbia_polls.json",), ("/api/serbia/polling",), (date(2026, 10, 25),)),
    PollingSource("serbia_president", "SRB", "Serbia -- presidential election", "first-round candidate vote share", "ingestion.build_serbia_presidential_polls:main",
                  _titles("app.services.serbia_presidential_polling_client", "PAGE_TITLE"), ("serbia_presidential_polls.json",), ("/api/serbia/polling/president",), (date(2026, 12, 27),)),
    PollingSource("spain", "ESP", "Spain -- general election", "party vote share", "ingestion.build_spain_polls:main",
                  _titles("app.services.spain_polling_client", "PAGE_TITLE"), ("spain_polls.json",), ("/api/spain/polling",), (date(2026, 11, 29),)),
    PollingSource("bulgaria", "BGR", "Bulgaria -- presidential election", "first-round candidate head-to-head table", "ingestion.build_bulgaria_president:main",
                  _titles("app.services.bulgaria_client", "PRESIDENTIAL_PAGE"), ("bulgaria_polls.json", "bulgaria_candidates.json"), ("/api/bulgaria/polling",),
                  (date(2026, 10, 25), date(2026, 11, 1))),
    PollingSource("australia", "AUS", "Australia -- Victorian state election", "primary vote and two-party preferred (Victoria only: not federal polling)", "ingestion.build_australia_polls:main",
                  _titles("app.services.australia_polling_client", "PAGE_TITLE"), ("australia_polls.json",), ("/api/australia/polling",), (date(2026, 11, 28),)),
    PollingSource("nz", "NZL", "New Zealand -- general election", "party vote (shared artifact with rosters, electorates and results)", "ingestion.build_nz_election_results:main",
                  _titles("app.services.nz_election_client", "POLLING_PAGE_TITLE", "MAIN_PAGE_TITLE", "CANDIDATES_PAGE_TITLE", "PARTY_LISTS_PAGE_TITLE"), ("nz_election_results.json",),
                  ("/api/nz/polling",), (date(2026, 11, 7),),
                  notes="The one artifact also carries rosters, electorates and list data, so this source is its only writer and rebuilds every component together."),
    PollingSource("france", "FRA", "France -- presidential election", "first-round scenarios (one survey can appear as several scenario rows)", "ingestion.build_france_polls:main",
                  _titles("app.services.france_polling_client", "PAGE_TITLE"), ("france_polls.json",), ("/api/france/polling",), (),
                  roster=("app.services.declared_candidates_world:sync_france",)),
    PollingSource("italy", "ITA", "Italy -- next general election", "party vote share", "ingestion.build_italy_polls:main",
                  _titles("app.services.italy_polling_client", "PAGE_TITLE"), ("italy_polls.json",), ("/api/italy/polling",), (),
                  roster=("ingestion.build_italy_parties:main",)),
    PollingSource("poland", "POL", "Poland -- next parliamentary election", "party vote share", "ingestion.build_poland_polls:main",
                  _titles("app.services.poland_polling_client", "PAGE_TITLE"), ("poland_polls.json",), ("/api/poland/polling",), (),
                  roster=("ingestion.build_poland_parties:main",)),
    PollingSource("estonia", "EST", "Estonia -- next parliamentary election", "party vote share", "ingestion.build_estonia_polls:main",
                  _titles("app.services.estonia_polling_client", "PAGE_TITLE"), ("estonia_polls.json",), ("/api/estonia/polling",), (),
                  roster=("ingestion.build_estonia_parties:main",)),
    PollingSource("slovakia", "SVK", "Slovakia -- next parliamentary election", "party vote share", "ingestion.build_slovakia_polls:main",
                  _titles("app.services.slovakia_polling_client", "PAGE_TITLE"), ("slovakia_polls.json",), ("/api/slovakia/polling",), (),
                  roster=("ingestion.build_slovakia_parties:main",)),
    PollingSource("elsalvador", "SLV", "El Salvador -- 2027 elections", "president, legislative and municipal party polling", "ingestion.build_elsalvador_polls:main",
                  _titles("app.services.elsalvador_polling_client", "PAGE_TITLE"), ("elsalvador_polls.json",), ("/api/elsalvador/polling",), (date(2027, 2, 28),),
                  roster=("app.services.declared_candidates_world:sync_elsalvador", "ingestion.build_elsalvador_parties:main")),
    PollingSource("legislature", "FIN/MEX/GRC/MNE/GBR/CAN/DEU", "Upcoming legislative elections (Finland, Mexico, Greece, Montenegro, Northern Ireland, three Canadian provinces, five German states)",
                  "party vote share (one shared builder, one page each)", "ingestion.build_legislature_polls:main", _legislature_titles,
                  tuple(f"leg_{k}_polls.json" for k in ("finland", "mexico", "greece", "montenegro", "uk_ni", "canada_alberta", "canada_manitoba", "canada_pei",
                                                       "germany_schleswig_holstein", "germany_saarland", "germany_nordrhein_westfalen", "germany_bremen", "germany_niedersachsen",
                                                       "australia_nsw")),
                  ("/api/legislature/",), (),
                  roster=("ingestion.build_legislature_parties:main_all",)),
    PollingSource("upcoming_president", "ARG/KEN/GTM/PSE", "Upcoming presidential races (Argentina, Kenya, Guatemala, Palestine)",
                  "named people's share (one shared builder, one page each)", "ingestion.build_upcoming_president_polls:main", _upcoming_president_titles,
                  tuple(f"com_{k}_polls.json" for k in ("argentina", "kenya", "guatemala", "palestine")), ("/api/president/",), (),),
)

BY_KEY = {source.key: source for source in SOURCES}

# The daily collector now covers additional offices, chambers, measures, generic
# ballot and national topics. These remaining limitations need explicit review.
UNSUPPORTED_US_CATEGORIES = (
    "polls without a verified race/candidate match", "new DSA subgroup polls without a machine-readable independent-voter crosstab",
)

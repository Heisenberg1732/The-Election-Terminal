"""Derive GENERAL election candidate rosters from decided PRIMARY races.

Once a party's primary for an office has a sourced, final winner -- or, for a
race that went to a runoff, once the runoff itself has a sourced final
winner -- that person becomes (or updates) a Candidate row on the office's
GENERAL race. A blanket/jungle primary (California's top-two, Alaska's
top-four) works the same way off the `advanced` flag instead of `winner`,
since there's no single-party nominee to wait for.

Once this app's own real-arithmetic "mathematically impossible to catch up"
call (see race_calling_service.clinched_leader_from_snapshots /
clinched_advancers_from_snapshots) independently clinches a winner or
advancer for a race with no sourced final data yet, that candidate reaches
the GENERAL roster the same way -- the same real numbers, the same rule the
live UI itself uses to show "WINNER"/"ADVANCES TO GENERAL" (see
routes_map._round_summary), never a separate guess. A majority-runoff
state's first-round primary (see runoff_states.py) requires a real
guaranteed majority, not just a lead over 2nd place, before its winner
counts -- merely being unbeatable for 1st place still means a runoff there.

Per CLAUDE.md, nothing here is hardcoded -- every candidate placed on a
GENERAL race is copied from an already-sourced or already-clinched PRIMARY
ResultSnapshot. Third-party/independent general candidates who never went
through one of our tracked primaries (most minor parties nominate by
convention or petition, not a primary this app models) are NOT invented
here -- load them separately via ingestion/races_candidates.csv, sourced and
cited like any other candidate.

Three callers:
  - ingestion/derive_general_candidates.py -- a manual, whole-DB CLI sweep
    (thin wrapper around derive() here).
  - app/services/live_updater.py -- calls derive_for_office() for just the
    one office a freshly-polled PRIMARY/RUNOFF race belongs to, on every
    poll that touches one (not only once its own Race.status flips CALLED --
    see derive_for_office's own docstring for why).
  - app/main.py's lifespan -- calls run_full_sweep() once per server boot.
    A real, confirmed gap this closes (2026-08-21): a race that's already
    CALLED and fully done reporting drops out of live_updater's polling
    entirely (see its own _race_needs_continued_polling) and is never
    revisited again -- so a race that became CALLED in an earlier server
    run, before this whole feature existed or while the process was down,
    never gets a live poll cycle to trigger derive_for_office on again.
    Confirmed live: 13 of Florida's 25 called-primary offices had never
    had their GENERAL roster built for exactly this reason. The startup
    sweep and the live per-poll hook together are what make this
    complete -- the sweep catches anything already decided before this
    process started, the hook catches everything that becomes decided
    while it's running.

Safe to re-run any time: only INSERTS a candidate if no row with that name
already exists in the GENERAL race, and never touches an existing row's
`withdrawn` flag -- so a manually-recorded withdrawal (races_candidates.csv's
`withdrawn` column) survives repeated runs instead of being resurrected.
"""
from __future__ import annotations

from datetime import date

from sqlalchemy.orm import Session

from app.models.election import (
    Candidate,
    ElectionType,
    Office,
    OfficeType,
    PollClose,
    Race,
    RaceStatus,
    ResultSnapshot,
    State,
)
from app.services import race_calling_service, runoff_states
from app.services.blanket_primary_states import advance_count

# Federal Election Day is fixed by law (the Tuesday after the first Monday
# in November) -- not a guess specific to any one state's data.
GENERAL_ELECTION_DATE = date(2026, 11, 3)

_DERIVABLE_OFFICE_TYPES = (
    OfficeType.SENATE, OfficeType.GOVERNOR, OfficeType.HOUSE, OfficeType.HOUSE_SPECIAL,
    OfficeType.LIEUTENANT_GOVERNOR, OfficeType.ATTORNEY_GENERAL, OfficeType.SECRETARY_OF_STATE,
    # Alaska's own real 40 State House Districts -- same real top-4
    # blanket-primary rule as AK's other offices above (see
    # blanket_primary_states.py, keyed by state, not office type).
    OfficeType.STATE_HOUSE,
)

# The real, human-readable office name as it actually appears in
# ingestion/election_calendar.csv's own runoff-date notes (e.g. "Runoff
# date for GA Senate/Governor Republican primaries") -- used to find a
# real, sourced runoff PollClose row for a specific office (see
# _real_runoff_poll_close), never to invent one. Lowercase, matched via a
# case-insensitive substring check.
_OFFICE_TYPE_RUNOFF_LABELS: dict[OfficeType, str] = {
    OfficeType.SENATE: "senate",
    OfficeType.GOVERNOR: "governor",
    OfficeType.HOUSE: "house",
    OfficeType.ATTORNEY_GENERAL: "attorney general",
    OfficeType.LIEUTENANT_GOVERNOR: "lieutenant governor",
    OfficeType.SECRETARY_OF_STATE: "secretary of state",
}


def _is_blanket_primary(race: Race) -> bool:
    """Same detection as routes_map._is_blanket_primary: no fixed party on
    the race at all (ingestion always sets a specific party for ordinary or
    runoff primaries, so Race.party is only ever None for a genuine
    blanket/jungle primary), with more than one candidate to rule out the
    degenerate single-candidate case. Deliberately does not require the
    candidates to span more than one real party -- a blanket primary can
    legitimately send two candidates of the same party to the general."""
    if race.party is not None:
        return False
    return len(race.candidates) > 1


def _final_statewide(db: Session, race_id: int, flag_column: str, limit: int | None) -> list[ResultSnapshot]:
    """Distinct candidates with a sourced, final statewide `flag_column`
    (winner or advanced) True result in this race, best (highest vote
    share) row per candidate. `limit` caps how many distinct candidates come
    back, sorted by vote share -- pass 1 for a normal party primary/runoff
    (which should only ever produce one true nominee; this also protects
    against a known data wrinkle where the same real person appears under
    two slightly different name spellings from different sources) or None
    for a blanket primary, where more than one candidate genuinely advances.
    """
    rows = (
        db.query(ResultSnapshot)
        .filter(
            ResultSnapshot.race_id == race_id,
            ResultSnapshot.county_fips.is_(None),
            ResultSnapshot.is_final.is_(True),
            getattr(ResultSnapshot, flag_column).is_(True),
        )
        .all()
    )
    best_by_candidate: dict[int, ResultSnapshot] = {}
    for s in rows:
        cur = best_by_candidate.get(s.candidate_id)
        if cur is None or (s.vote_pct or -1) > (cur.vote_pct or -1):
            best_by_candidate[s.candidate_id] = s
    ranked = sorted(
        best_by_candidate.values(), key=lambda s: s.vote_pct if s.vote_pct is not None else -1, reverse=True
    )
    return ranked[:limit] if limit is not None else ranked


def _ensure_general_poll_close(db: Session, state_fips: str) -> None:
    """The Nov 3 general uses the same statutory poll-closing time(s) as
    this state's other 2026 elections -- states set poll hours by statute,
    not per individual election -- so reuse whatever's already been sourced
    for this state's election calendar rather than inventing a new time.
    """
    existing = (
        db.query(PollClose)
        .filter(PollClose.state_fips == state_fips, PollClose.election_date == GENERAL_ELECTION_DATE)
        .first()
    )
    if existing is not None:
        return
    template_rows = db.query(PollClose).filter(PollClose.state_fips == state_fips).all()
    seen_regions: set[str | None] = set()
    for tpl in template_rows:
        if tpl.region_label in seen_regions:
            continue
        seen_regions.add(tpl.region_label)
        db.add(PollClose(
            state_fips=state_fips,
            election_date=GENERAL_ELECTION_DATE,
            local_close_time=tpl.local_close_time,
            timezone=tpl.timezone,
            region_label=tpl.region_label,
            # Real per-state fact (see PollClose.reports_progressively),
            # not per-election -- carried over from the template row rather
            # than left at the model's False default, or a state confirmed
            # to report progressively (e.g. Kentucky) would silently read
            # as "withholds until fully closed" for its general just
            # because that row was inferred rather than loaded from the CSV.
            reports_progressively=tpl.reports_progressively,
            notes=(
                "Poll-close time inferred from this state's other 2026 election(s) -- "
                "poll hours are set by statute, not per election."
            ),
        ))


def _ensure_general_race(db: Session, office: Office) -> Race | None:
    race = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))
        .first()
    )
    if race is not None:
        return race
    if office.type == OfficeType.HOUSE_SPECIAL:
        # A special election's general is scheduled independently by the
        # state/governor -- it is NOT guaranteed to land on the regular
        # Nov 3 midterm date the way an ordinary House seat's does (CA-14,
        # GA-13/14, and TX-18's real 2026 specials all ran on their own,
        # real, individually-set dates, some well before Nov 3). Never
        # fabricate one here -- only ever populate a general race that was
        # already created from real, sourced data (its own real date, via
        # races_candidates.csv or similar) elsewhere. None (not a
        # guessed-date race) when no such row exists yet.
        return None
    race = Race(
        office_id=office.id, election_type=ElectionType.GENERAL, party=None,
        election_date=GENERAL_ELECTION_DATE, is_runoff=False,
    )
    db.add(race)
    db.flush()
    _ensure_general_poll_close(db, office.state_fips)
    return race


# A candidate's party on the GENERAL ballot when it differs from the party the primary recorded (the primary row is left as it was): Alaska's Dan J. Sullivan Jr. ran in the primary as a Republican and is listed
# on the November ballot with no party preference. Keyed by (state fips, candidate name).
GENERAL_PARTY_OVERRIDES = {("02", "Daniel J. Sullivan Jr."): "NPP"}


def _name_words(name: str) -> set[str]:
    """The words of a name that identify a person: no initials, no generational suffix ("R. Tyler MacAllister" -> {tyler, macallister})."""
    words = [w.strip(".,").casefold() for w in str(name).split()]
    return {w for w in words if len(w) > 1 and w not in ("jr", "sr", "ii", "iii", "iv")}


def _same_person(a: str, b: str) -> bool:
    """One name is the other plus or minus initials ("Tyler Macallister" / "R. Tyler MacAllister"). Nicknames are NOT equated (Dan / Daniel Sullivan are two
    different people in Alaska's Senate race), so a different first name always means a different person here."""
    wa, wb = _name_words(a), _name_words(b)
    return bool(wa) and bool(wb) and (wa <= wb or wb <= wa) and len(wa & wb) >= 2


def _upsert_candidate(db: Session, race: Race, name: str, party: str, incumbent: bool, photo_url: str | None) -> bool:
    if race.election_type == ElectionType.GENERAL and race.office is not None:
        party = GENERAL_PARTY_OVERRIDES.get((race.office.state_fips, name), party)
    existing = db.query(Candidate).filter(Candidate.race_id == race.id, Candidate.name == name).first()
    if existing is not None:
        return False
    # The same person already on this race's roster under a fuller or shorter spelling: a second row would split their results between two feeds.
    if any(c.party == party and _same_person(c.name, name) for c in db.query(Candidate).filter(Candidate.race_id == race.id).all()):
        return False
    # Carries over the primary/runoff candidate's own already-sourced photo
    # (never guessed/generated -- see Candidate.photo_url's own docstring)
    # so a nominee doesn't lose their real headshot the moment they reach
    # the general roster.
    db.add(Candidate(race_id=race.id, name=name, party=party, incumbent=incumbent, withdrawn=False, photo_url=photo_url))
    return True


def _math_clinched_single_winner(db: Session, race: Race, *, requires_majority: bool) -> Candidate | None:
    # A race still UPCOMING has never been polled at all (poll_once only
    # ever writes ResultSnapshot rows once its polls have closed), so it
    # provably has zero real data to clinch anything from -- skip the query
    # entirely rather than paying for it on every uncalled primary in the
    # DB (this fallback runs for every party with no sourced final winner
    # yet, i.e. most of them, so this guard is the difference between one
    # query per ACTIVE race and one per race that has EVER existed).
    if race.status == RaceStatus.UPCOMING:
        return None
    snapshots = race_calling_service.statewide_latest_snapshots(db, race.id)
    # pct_reporting: corrected_pct_reporting_for_clinch is a no-op for every
    # race except Alaska's Senate/House (see its own docstring) -- applied
    # uniformly here so this module's clinch decisions can never drift from
    # what the live UI itself shows as clinched, the same reasoning
    # routes_map._round_summary already applies.
    pct_reporting = race_calling_service.corrected_pct_reporting_for_clinch(db, race, snapshots)
    return race_calling_service.clinched_leader_from_snapshots(
        snapshots, require_majority=requires_majority, pct_reporting=pct_reporting
    )


def _blanket_top_n_contest_applies(db: Session, race: Race, n: int) -> bool:
    """True when this blanket primary genuinely has more real candidates
    (with real vote data) than the state's own advance count -- i.e. there
    really is a top-N spot being contested, so the GENERAL roster needs a
    per-call recheck (an already-added advancer could in principle need
    pruning -- see _prune_stale_general_candidates) rather than "N or fewer
    real candidates are even running" (no real contest to resolve at all,
    see top_n_clinched_indices's own docstring -- leave any existing
    roster alone)."""
    if race.status == RaceStatus.UPCOMING:
        return False
    snapshots = race_calling_service.statewide_latest_snapshots(db, race.id)
    return len([s for s in snapshots if s.votes is not None]) > n


def _math_clinched_advancers(db: Session, race: Race, n: int) -> list[Candidate]:
    """Every candidate individually guaranteed a top-N finish, added to the
    GENERAL roster the moment THEIR OWN spot clinches -- not gated on the
    entire top-N group resolving together. Matches the live UI's own
    per-candidate badge (routes_map.py, see race_calling_service.
    top_n_clinched_indices's own docstring) and the real case this was
    confirmed against: Alaska's 2026 Senate top-four blanket primary, where
    Mary Peltola and Dan Sullivan's own top-two spots were individually
    unbeatable (a ~6-point, ~7,000-vote lead over a crowded single-digit
    field) long before the real fight for the 3rd/4th spot resolved --
    withholding the GENERAL roster on the entire group left it sitting
    empty even though two of the four seats were already mathematically
    certain. User-directed standing rule (2026-08-22).

    This function's predecessor was made all-or-nothing the same day to
    guard against a real false-clinch regression (a 3rd-place Alaska
    candidate at ~2.4% of the vote got added to the GENERAL roster because
    the pct_reporting figure then in use understated Alaska's real ~10-day
    extended-absentee count window). That bug was in the pct_reporting
    figure itself, not in per-candidate-vs-all-or-nothing grouping --
    corrected_pct_reporting_for_clinch below now fixes it at the source, so
    a genuinely-still-contested spot (a small cushion against a real, much
    larger corrected outstanding-vote pool) still correctly fails to
    clinch on its own; only a truly safe leader does.
    """
    if race.status == RaceStatus.UPCOMING:  # see _math_clinched_single_winner's own comment
        return []
    snapshots = race_calling_service.statewide_latest_snapshots(db, race.id)
    if snapshots and all(s.is_final for s in snapshots):
        # A certified/final result has zero real remaining uncertainty --
        # clinched_advancers_from_snapshots's own real
        # UNCOUNTED_BALLOT_SAFETY_MARGIN floor (built for a still-counting
        # race, where a provider's raw "100% reporting" often still isn't
        # truly complete) would otherwise keep a real, certified top-N
        # spot looking artificially unclinched forever -- exactly the real
        # gap this closes (2026-09-02, matching routes_map._round_summary's
        # identical fix for the live UI): Alaska's real 2026 Senate
        # primary reached is_final/100% reporting with a real 109-vote
        # margin at the 4th/5th cutoff in a ~166,000-vote race, never
        # clearing that 0.5%-of-total safety floor, so this function kept
        # returning fewer than N advancers and the GENERAL roster sat
        # permanently short a real, certified candidate. Just the real
        # top-N by certified vote count, including anyone genuinely tied
        # at the cutoff (never arbitrarily broken by list order).
        real = [s for s in snapshots if s.votes is not None]
        if len(real) <= n:
            return []
        ranked = sorted(real, key=lambda s: s.votes, reverse=True)
        cutoff_votes = ranked[n - 1].votes
        return [s.candidate for s in ranked if s.votes >= cutoff_votes]
    pct_reporting = race_calling_service.corrected_pct_reporting_for_clinch(db, race, snapshots)
    return race_calling_service.clinched_advancers_from_snapshots(snapshots, n, pct_reporting)


def _succession_replacements(db: Session, office: Office, race: Race, advanced_names: set[str]) -> list[Candidate]:
    """Alaska's top-four rule when an advancer withdraws before the deadline: the next-highest finisher of the same primary takes the vacated place. A GENERAL-roster candidate marked `withdrawn` who
    was one of the primary's advancers is replaced by the next primary finisher (by certified votes) who is neither an advancer nor withdrawn, one for each withdrawal -- so a recorded withdrawal (David
    Leslie, Sept 1, 2026) elevates the 5th-place finisher (Gerald Heikes) automatically and the sweep keeps him on the ballot instead of pruning him as a non-advancer."""
    general = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))
        .first()
    )
    if general is None:
        return []
    gone = {c.name for c in general.candidates if c.withdrawn} & advanced_names
    if not gone:
        return []
    snapshots = [s for s in race_calling_service.statewide_latest_snapshots(db, race.id) if s.votes is not None]
    ranked = sorted(snapshots, key=lambda s: s.votes, reverse=True)
    taken = []
    for snap in ranked:
        cand = snap.candidate
        if cand.name in advanced_names or cand.withdrawn or any(cand is t for t in taken):
            continue
        taken.append(cand)
        if len(taken) == len(gone):
            break
    return taken


def _prune_stale_general_candidates(db: Session, office: Office, race: Race, keep_names: set[str]) -> int:
    """Removes any candidate on this office's GENERAL race that's one of
    `race`'s own real candidates but ISN'T in `keep_names` -- i.e. this
    specific primary race no longer supports them being on the general
    ballot. Never touches a candidate who isn't even one of `race`'s own
    real candidates (e.g. a different party's nominee, or a real
    third-party candidate loaded separately via races_candidates.csv).

    Three real callers, same underlying rule -- "the GENERAL roster must
    never carry a candidate this specific primary race no longer actually
    supports":
      - A blanket primary candidate no longer individually, mathematically
        clinched for a top-N spot right now (2026-08-22, user-directed
        standing rule -- see _math_clinched_advancers's own docstring:
        advancers are added per-candidate as their own spot clinches, not
        gated on the whole top-N group resolving together) -- keep_names
        is the sourced-final set plus whoever is currently individually
        clinched, since an unlocked math-clinch guess must never survive
        on its own (see race_calling_service.corrected_pct_reporting_for_
        clinch's own docstring for the since-fixed pct_reporting bug that
        first let this happen for an Alaska Senate candidate).
      - source_race's own single-winner clinch changing over time (2026-08-27,
        Oklahoma's real 2026 Governor Republican runoff: Gentner Drummond
        led an earlier partial count and got added to GENERAL then, but
        Mike Mazzei overtook him once counting finished -- nothing
        previously re-checked source_race against its own later self, so
        Drummond stayed on the GENERAL ballot alongside the real current
        winner instead of being replaced by him). keep_names is the
        CURRENT source_race's own party_winners.
      - A party's primary that got superseded by a LATER non-runoff
        primary for the same office/party (2026-08-22, Alabama's real
        2026 mid-decade redistricting: the Aug 11 special primaries in
        Districts 1/2/6/7 replaced the May/June "nonbinding" ones after
        the Supreme Court reinstated the 2023 map -- e.g. Rhett Marques
        really won District 2's Republican nomination in the Aug 11
        special, but Hampton Harris -- the now-superseded May nonbinding
        primary's own real winner -- had already been added to the
        GENERAL race by an earlier run and was never removed once the
        real special-election winner came in). keep_names is the CURRENT
        source_race's own party_winners.
    """
    general = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))
        .first()
    )
    if general is None:
        return 0
    race_names = {c.name for c in race.candidates}
    removed = 0
    for c in list(general.candidates):
        if c.name in keep_names or c.name not in race_names:
            continue
        db.delete(c)
        removed += 1
    return removed


def _real_runoff_poll_close(db: Session, office: Office, primary_election_date: date) -> PollClose | None:
    """A real, sourced PollClose row for this office's actual runoff date,
    if one has been loaded (see ingestion/election_calendar.csv -- these
    rows are sourced from each state's own SoS/election-authority
    published runoff calendar, real citation included, the same
    convention every other PollClose row uses -- e.g. a real, confirmed
    row already exists for SC's Aug 25, 2026 Senate runoff and GA's real
    June 16, 2026 Senate/Governor runoff). Matched by this office's own
    real type name appearing in the row's notes (a state can have
    different runoff dates for different offices on the same real
    calendar -- SC's real Senate runoff and its separate Governor runoff
    land on two different real dates) and a real election_date strictly
    after the primary's own. Never computed from a fixed days-after-
    primary offset -- that gap itself varies by state and can change by
    legislation, so only an actually-loaded, cited row counts.
    """
    label = _OFFICE_TYPE_RUNOFF_LABELS.get(office.type)
    if label is None:
        return None
    rows = (
        db.query(PollClose)
        .filter(PollClose.state_fips == office.state_fips, PollClose.election_date > primary_election_date)
        .all()
    )
    for row in rows:
        notes = (row.notes or "").lower()
        if "runoff" in notes and label in notes:
            return row
    return None


def _runoff_eligible(db: Session, office: Office, source_race: Race) -> tuple[list[Candidate], PollClose] | None:
    """Pure (no-write) check for whether this office/party's primary is
    real runoff-bound: the top two are simultaneously, mathematically
    locked in (see race_calling_service.is_top_n_clinched_from_snapshots
    -- deliberately all-or-nothing, same reasoning as
    _math_clinched_advancers: a still-contested 2nd-place fight must never
    get written in as if it were settled), AND a real, sourced runoff date
    already exists for this office (see _real_runoff_poll_close). Returns
    the locked top two plus the real PollClose row, or None -- kept
    write-free so derive_for_office can call this before its own
    dry_run gate, mirroring how _math_clinched_single_winner is also pure.

    Only ever called once the caller has already ruled out a real
    majority winner (see derive_for_office) -- this function does not
    re-check that itself.
    """
    if source_race.status == RaceStatus.UPCOMING:
        return None
    snapshots = race_calling_service.statewide_latest_snapshots(db, source_race.id)
    if len(snapshots) < 3:
        # A real 2-candidate field never needed a runoff distinction in
        # the first place -- is_majority_clinched/is_mathematically_clinched
        # are already equivalent there (see is_majority_clinched's own
        # docstring), so the caller's own majority check already covers it.
        return None
    # pct_reporting: see _math_clinched_single_winner's identical comment --
    # a no-op outside Alaska's Senate/House, applied uniformly for the same
    # never-drift reason.
    pct_reporting = race_calling_service.corrected_pct_reporting_for_clinch(db, source_race, snapshots)
    if not race_calling_service.is_top_n_clinched_from_snapshots(snapshots, 2, pct_reporting):
        return None
    top_two = race_calling_service.clinched_advancers_from_snapshots(snapshots, 2, pct_reporting)
    if len(top_two) != 2:
        return None
    poll_close = _real_runoff_poll_close(db, office, source_race.election_date)
    if poll_close is None:
        return None
    return top_two, poll_close


def _create_or_update_runoff(
    db: Session, office: Office, source_race: Race, party: str, top_two: list[Candidate], poll_close: PollClose
) -> int:
    """Writes: find-or-create this office/party's real runoff Race (dated
    from the real, sourced poll_close.election_date -- never a fixed
    days-after-primary offset, see _real_runoff_poll_close) and upsert the
    locked top two onto it. Only called after _runoff_eligible has already
    confirmed both are real and locked in, and after derive_for_office's
    own dry_run gate. Returns the runoff race's real id, so callers know
    which race to push a live update for.
    """
    race = (
        db.query(Race)
        .filter(Race.office_id == office.id, Race.party == party, Race.is_runoff.is_(True))
        .first()
    )
    if race is None:
        race = Race(
            office_id=office.id, election_type=source_race.election_type, party=party,
            election_date=poll_close.election_date, is_runoff=True,
        )
        db.add(race)
        db.flush()
    for c in top_two:
        _upsert_candidate(db, race, c.name, c.party, c.incumbent, c.photo_url)
    return race.id


def derive_for_office(db: Session, office: Office, dry_run: bool) -> dict:
    """Everyone who's either sourced-final-won/advanced or this app's own
    real-arithmetic clinch has already decided, for this one office's
    PRIMARY races, gets upserted onto its GENERAL race. Deliberately not
    gated on any race's own Race.status == CALLED: a blanket primary's
    individual candidates can clinch their own top-N spot well before the
    race's own coarse CALLED flag flips (see
    race_calling_service.top_n_clinched_indices's own docstring on exactly
    this point), so this needs to re-check on every call, not just once a
    race is fully called. Commits per-office (not batched) so a single
    office's derivation is safe to call standalone, live, from
    live_updater.poll_once.

    Returns {"general_races_touched": 0|1, "candidates_added": int,
    "general_race_id": int | None, "general_race_status": str | None,
    "general_race_call_basis": str | None, "runoff_race_ids": list[int],
    "blanket_advancers_pruned": int, "superseded_candidates_pruned": int}
    -- the general-race fields are set whenever the GENERAL race was
    actually looked up/created (i.e. there's at least one real
    winner/advancer AND dry_run is False), so a live caller (which always
    passes dry_run=False) knows which real GENERAL race to push a
    WebSocket update for even when every winner was already on the roster
    from an earlier call. "runoff_race_ids" is non-empty (dry_run=False
    only) whenever a majority-runoff-state party's top two just got
    simultaneously locked in and written onto a real, sourced runoff race
    (see _runoff_eligible/_create_or_update_runoff) -- a live caller uses
    these the same way, to know which runoff race(s) to push an update
    for. "blanket_advancers_pruned" counts any candidate just REMOVED from
    a blanket primary's GENERAL roster because the top-N group is no
    longer (or was never really) simultaneously locked, and
    "superseded_candidates_pruned" counts any candidate REMOVED because
    source_race's own currently-computed party_winners no longer supports
    them -- either source_race's own single-winner clinch changed (e.g. a
    runoff's leader flipped once counting finished) or a LATER non-runoff
    primary for the same office/party (e.g. a real mid-decade-
    redistricting special-primary do-over) superseded an earlier one -- see
    _prune_stale_general_candidates.
    """
    stats = {
        "general_races_touched": 0, "candidates_added": 0, "general_race_id": None,
        "general_race_status": None, "general_race_call_basis": None, "runoff_race_ids": [],
        "blanket_advancers_pruned": 0, "superseded_candidates_pruned": 0,
    }

    from app.services.us_general_results import pinned_general_office
    if pinned_general_office(office):
        return stats  # a dated source roster supersedes historical nomination inference
    primaries = db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.PRIMARY).all()
    if not primaries:
        return stats

    winners: list[Candidate] = []
    seen_candidate_ids: set[int] = set()
    runoff_pending: list[tuple[Race, str, list[Candidate], PollClose]] = []

    def _add(candidate: Candidate) -> None:
        if candidate.id not in seen_candidate_ids:
            seen_candidate_ids.add(candidate.id)
            winners.append(candidate)

    blanket_prune_pending: list[tuple[Race, set[str]]] = []
    party_prune_pending: list[tuple[Race, set[str]]] = []
    blanket = [r for r in primaries if _is_blanket_primary(r)]
    if blanket:
        advance_n = advance_count(office.state.abbr) if office.state is not None else None
        for race in blanket:
            sourced = _final_statewide(db, race.id, "advanced", limit=None)
            sourced_names = {s.candidate.name for s in sourced}
            for s in sourced:
                _add(s.candidate)
            if advance_n is not None:
                clinched_now = _math_clinched_advancers(db, race, advance_n)
                for c in clinched_now:
                    _add(c)
                # A withdrawn advancer's place goes to the next finisher (Alaska's top-four rule), so the replacement is kept rather than pruned as a non-advancer.
                for c in _succession_replacements(db, office, race, sourced_names | {c.name for c in clinched_now}):
                    _add(c)
                    sourced_names.add(c.name)
                # Deferred (not deleted right here) so a dry_run=True call
                # never writes -- see the dry_run gate below, same pattern
                # runoff_pending already uses. Checked every call (not just
                # when clinched_now is empty) since clinched_now can now be
                # a PARTIAL set (see _math_clinched_advancers) -- an already-
                # added advancer whose own spot is no longer individually
                # clinched still needs pruning even while others remain.
                if _blanket_top_n_contest_applies(db, race, advance_n):
                    keep_names = sourced_names | {c.name for c in clinched_now}
                    blanket_prune_pending.append((race, keep_names))
    else:
        by_party: dict[str, list[Race]] = {}
        for r in primaries:
            if r.party is None:
                continue
            by_party.setdefault(r.party, []).append(r)
        for party, races in by_party.items():
            # A runoff supersedes its first round for deciding the
            # nominee -- the first round's own "winner" flags on a
            # runoff-bound race just mark who advanced, not who won.
            #
            # Real, confirmed regression this guards (2026-08-22, Alabama's
            # real 2026 mid-decade redistricting): a party can end up with
            # MULTIPLE non-runoff primaries for the same office too, not
            # just a runoff -- Districts 1/2/6/7's original May/June
            # primaries were run under a court-ordered map, then the
            # Supreme Court reinstated a different, legislature-drawn map
            # and Alabama re-ran fresh "special" primaries Aug 11 in just
            # those four districts. The LATEST one is always the real,
            # currently-binding nominee-selection race -- an earlier one a
            # later primary has superseded is real historical data (kept,
            # never deleted) but no longer decides who the nominee is,
            # same as a first round once a real runoff supersedes it.
            runoff = next((r for r in races if r.is_runoff), None)
            non_runoff_races = [r for r in races if not r.is_runoff]
            source_race = runoff if runoff is not None else (
                max(non_runoff_races, key=lambda r: r.election_date) if non_runoff_races else None
            )
            if source_race is None:
                continue
            superseded_races = [r for r in non_runoff_races if r is not source_race] if runoff is None else []
            party_winners = [s.candidate for s in _final_statewide(db, source_race.id, "winner", limit=1)]
            if not party_winners:
                # No sourced final vote data exists at all for this party's
                # primary -- not necessarily a gap. If exactly one active
                # candidate ever filed, the filing deadline itself decided
                # the race (some states, e.g. Virginia, don't even hold a
                # primary when nobody else qualifies) -- same "uncontested"
                # rule routes_map.py's race_results() already applies to the
                # display layer.
                active = [c for c in source_race.candidates if not c.withdrawn]
                if len(active) == 1:
                    party_winners = active
            if not party_winners:
                # No real sourced final winner yet -- fall back to this
                # app's own real-arithmetic clinch. A runoff's own winner is
                # always decided by plain plurality (is_majority_clinched
                # and is_mathematically_clinched are mathematically
                # identical for a real two-candidate field -- see
                # is_majority_clinched's own docstring); a first-round
                # primary needs a real outright majority in a
                # majority-runoff state (runoff_states.py), plain plurality
                # everywhere else.
                requires_majority = (
                    runoff is None
                    and office.state is not None
                    and runoff_states.requires_runoff_majority(office.state.abbr)
                )
                clinched = _math_clinched_single_winner(db, source_race, requires_majority=requires_majority)
                if clinched is not None:
                    party_winners = [clinched]
                elif requires_majority and runoff is None:
                    # No real outright majority yet, and this party hasn't
                    # already got its own runoff race -- check whether the
                    # top two are themselves now simultaneously locked in
                    # (see _runoff_eligible's own docstring on why this is
                    # deliberately all-or-nothing, same as the blanket-
                    # primary path above).
                    eligible = _runoff_eligible(db, office, source_race)
                    if eligible is not None:
                        top_two, poll_close = eligible
                        runoff_pending.append((source_race, party, top_two, poll_close))
            for c in party_winners:
                _add(c)
            # Deferred (not deleted right here) so a dry_run=True call
            # never writes -- same pattern runoff_pending/blanket_prune_
            # pending already use. keep_names is this party's CURRENT
            # winner(s) by name, not id -- a candidate can validly appear
            # as a separate Candidate row on more than one of this party's
            # own primary races (e.g. Jerry Carl ran in both Alabama
            # District 1's May nonbinding primary and its real Aug 11
            # special primary), so name is the real, correct identity key
            # here, matching _prune_stale_general_candidates's own.
            keep_names = {c.name for c in party_winners}
            # Real, confirmed regression this closes (2026-08-27): source_race
            # itself (not just a superseded EARLIER primary) can also flip
            # its own currently-clinched single winner over time -- Oklahoma's
            # real 2026 Governor Republican runoff had Gentner Drummond
            # leading on an earlier partial count (added to GENERAL then),
            # but Mike Mazzei overtook him once counting finished; nothing
            # previously re-checked source_race against its own later self,
            # so Drummond stayed on the GENERAL ballot alongside the real,
            # current winner instead of being replaced by him. Only
            # scheduled when party_winners is non-empty -- an EMPTY
            # keep_names here would mean "no real winner data at all right
            # now" (e.g. a transient fetch gap), and pruning against that
            # would wrongly wipe an already-decided race's real roster over
            # a momentary blip rather than a genuine change in who's ahead.
            # Also only when superseded_races is empty -- when it isn't (the
            # Alabama multi-primary case), that path already re-checks this
            # same party's GENERAL roster against source_race's own current
            # party_winners (superseded_races only exists when runoff is
            # None, and source_race is by definition the most recent of
            # those very races), so also scheduling source_race here too
            # would just re-run an equivalent check a second time against
            # the same candidates -- harmless to the end result, but double-
            # counts the same real prune in "superseded_candidates_pruned"
            # and risks a duplicate-delete on an already-flushed row.
            if party_winners and not superseded_races:
                party_prune_pending.append((source_race, keep_names))
            for superseded in superseded_races:
                party_prune_pending.append((superseded, keep_names))

    if not winners and not runoff_pending and not blanket_prune_pending and not party_prune_pending:
        return stats

    if dry_run:
        if winners:
            names = ", ".join(f"{c.name} ({c.party})" for c in winners)
            print(f"  [dry-run] {office.state.abbr} {office.type.value}: general would include {names}")
        for _source_race, party, top_two, _poll_close in runoff_pending:
            names = ", ".join(c.name for c in top_two)
            print(f"  [dry-run] {office.state.abbr} {office.type.value} ({party}): runoff would include {names}")
        for _race, _sourced_names in blanket_prune_pending:
            print(
                f"  [dry-run] {office.state.abbr} {office.type.value}: "
                f"top-N group not (or no longer) simultaneously locked -- would prune any unlocked GENERAL advancer"
            )
        for superseded, keep_names in party_prune_pending:
            print(
                f"  [dry-run] {office.state.abbr} {office.type.value} ({superseded.party}): "
                f"race {superseded.id} superseded by a later primary -- would prune any GENERAL candidate not in {keep_names}"
            )
        return stats

    for source_race, party, top_two, poll_close in runoff_pending:
        stats["runoff_race_ids"].append(
            _create_or_update_runoff(db, office, source_race, party, top_two, poll_close)
        )

    for race, sourced_names in blanket_prune_pending:
        stats["blanket_advancers_pruned"] += _prune_stale_general_candidates(db, office, race, sourced_names)

    for superseded, keep_names in party_prune_pending:
        stats["superseded_candidates_pruned"] += _prune_stale_general_candidates(db, office, superseded, keep_names)

    if winners:
        race = _ensure_general_race(db, office)
        if race is None:
            # See _ensure_general_race's own docstring -- a HOUSE_SPECIAL
            # office with no real, sourced general race yet. Real winners
            # exist and are known (`winners`, computed above), but there's
            # nowhere real to place them until that race's own real date is
            # sourced -- correctly reported as untouched, not fabricated.
            # Any runoff race(s) above still get committed regardless.
            pass
        else:
            stats["general_races_touched"] = 1
            stats["general_race_id"] = race.id
            stats["general_race_status"] = race.status.value
            stats["general_race_call_basis"] = race.call_basis.value if race.call_basis else None
            for c in winners:
                if _upsert_candidate(db, race, c.name, c.party, c.incumbent, c.photo_url):
                    stats["candidates_added"] += 1

    db.commit()
    return stats


def _open_primary_runoff_poll_close(db: Session, office: Office, runoff_date: date) -> PollClose | None:
    """The calendar row for this office's runoff on `runoff_date` (ingestion/election_calendar.csv), matched like _real_runoff_poll_close: same state and date, "runoff" and the office's own label in its notes."""
    label = _OFFICE_TYPE_RUNOFF_LABELS.get(office.type)
    for row in db.query(PollClose).filter(PollClose.state_fips == office.state_fips, PollClose.election_date == runoff_date).all():
        notes = (row.notes or "").lower()
        if label and "runoff" in notes and label in notes:
            return row
    return None


def derive_open_primary_runoff(db: Session, office: Office, dry_run: bool) -> int | None:
    """The runoff election for a majority-or-runoff November contest (Louisiana's 2026 U.S. House open primary, runoff_states.GENERAL_RUNOFF_DATES), built the way the primary runoffs are
    (_create_or_update_runoff): a GENERAL runoff Race for the office on the calendar's runoff date, holding the first round's top two once BOTH are locked in -- the whole pair at once, never
    one name early -- or, when the first round is final with no majority, the top two by certified vote. No calendar row for that date, no candidates to lock, or a majority winner: nothing is
    created. A runoff already built is re-checked and never shrunk. Returns the runoff race id, else None."""
    if office.state is None:
        return None
    first = (
        db.query(Race).filter(Race.office_id == office.id, Race.election_type == ElectionType.GENERAL, Race.is_runoff.is_(False))
        .order_by(Race.election_date).first()
    )
    if first is None or first.status == RaceStatus.UPCOMING:
        return None
    runoff_date = runoff_states.general_runoff_date(office.state.abbr, office.type, first.election_date)
    if runoff_date is None:
        return None
    snapshots = race_calling_service.statewide_latest_snapshots(db, first.id)
    if len(snapshots) < 3 or any(s.winner for s in snapshots):
        return None
    votes = [s.votes for s in snapshots if s.votes is not None]
    final = all(s.is_final for s in snapshots)
    if not race_calling_service.is_majority_unreachable(votes, race_calling_service._majority_pct_reporting(snapshots), final):
        return None
    if final:
        ranked = sorted((s for s in snapshots if s.votes is not None), key=lambda s: -s.votes)
        if len(ranked) > 2 and ranked[1].votes == ranked[2].votes:
            return None                                                    # a tie for the second place needs the source's own word
        top_two = [s.candidate for s in ranked[:2]]
    else:
        if not race_calling_service.is_top_n_clinched_from_snapshots(snapshots, 2, lenient_progress=True):
            return None
        top_two = race_calling_service.clinched_advancers_from_snapshots(snapshots, 2, lenient_progress=True)
    poll_close = _open_primary_runoff_poll_close(db, office, runoff_date)
    if len(top_two) != 2 or poll_close is None:
        return None
    if dry_run:
        print(f"  [dry-run] {office.state.abbr} {office.type.value} {office.district}: runoff would be {top_two[0].name} vs {top_two[1].name} on {runoff_date}")
        return None
    race = db.query(Race).filter(Race.office_id == office.id, Race.is_runoff.is_(True), Race.election_date == runoff_date).first()
    if race is None:
        race = Race(office_id=office.id, election_type=ElectionType.GENERAL, party=None, election_date=runoff_date, is_runoff=True)
        db.add(race)
        db.flush()
    for c in top_two:
        _upsert_candidate(db, race, c.name, c.party, c.incumbent, c.photo_url)
    db.commit()
    return race.id


def derive(db: Session, dry_run: bool) -> dict:
    stats = {
        "general_races_touched": 0, "candidates_added": 0, "runoffs_touched": 0,
        "blanket_advancers_pruned": 0, "superseded_candidates_pruned": 0,
    }
    offices = db.query(Office).filter(Office.type.in_(_DERIVABLE_OFFICE_TYPES)).all()
    for office in offices:
        office_stats = derive_for_office(db, office, dry_run)
        stats["general_races_touched"] += office_stats["general_races_touched"]
        stats["candidates_added"] += office_stats["candidates_added"]
        stats["runoffs_touched"] += len(office_stats["runoff_race_ids"])
        stats["blanket_advancers_pruned"] += office_stats["blanket_advancers_pruned"]
        stats["superseded_candidates_pruned"] += office_stats["superseded_candidates_pruned"]
    for (state_abbr, office_type, _day) in runoff_states.GENERAL_RUNOFF_DATES:
        for office in db.query(Office).join(State, State.fips == Office.state_fips).filter(State.abbr == state_abbr, Office.type == OfficeType(office_type)).all():
            if derive_open_primary_runoff(db, office, dry_run) is not None:
                stats["runoffs_touched"] += 1
    return stats


def run_full_sweep(session_factory) -> dict:
    """Opens and closes its own DB session and runs a real, whole-DB
    derive() sweep -- shared by the manual CLI
    (ingestion/derive_general_candidates.py) and app/main.py's own
    once-per-boot startup catch-up (see this module's own docstring for
    why the startup call exists). `session_factory` is a zero-arg callable
    returning a new Session (this app's own SessionLocal)."""
    db = session_factory()
    try:
        return derive(db, dry_run=False)
    finally:
        db.close()

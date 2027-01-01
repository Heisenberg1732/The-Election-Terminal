"""Aggregate polling averages — a weighted mean across every Poll (or
GenericBallotPoll) row on file (see ingestion/load_polls.py and
ingestion/load_generic_ballot_polls.py). Not computed on the fly from
arbitrary web data — only ever reflects polls someone has actually loaded,
so a race (or the national generic ballot) nobody has researched yet
honestly reports unavailable rather than silently showing nothing.

A poll's weight in an average is the product of exactly TWO handicaps:
  - AGE: the poll's own real field_end_date (see recency_weight) — public
    opinion moves over a multi-month campaign, so an old poll is real data
    but an increasingly stale snapshot of where the race stands today.
  - ORGANIZATION: the polling organization's overall U.S. accuracy score from
    the Poll Grading ratings (see _accuracy_for_polls / pollster_ratings): a
    firm with a poor track record counts less, a strong one more; a firm that
    is not rated yet gets the neutral weight. The score already contains the
    firm's measured political lean, so there is NO separate house-effect
    correction any more (applying one would count the bias twice) — every
    poll is averaged exactly as published.
The same weights drive the margin of error (see margin_of_error): it is the
95% sampling margin of the weighted average, from the polls' own sample sizes.

average_polling (per-race, keyed by Candidate), average_generic_ballot
(national, keyed directly by party), and average_topic_poll (approval/
favorability trackers: age weight only, those series have no per-firm grades)
all share recency_weight.
"""
from __future__ import annotations

import math
from datetime import date, timedelta

from sqlalchemy.orm import Session

from app.models.election import (
    Candidate,
    ElectionType,
    GenericBallotPoll,
    GenericBallotResponse,
    Poll,
    PollResponse,
    Race,
    TopicPoll,
    TopicPollResponse,
)

# 95% two-sided normal quantile, and the design effect applied to every poll's sampling variance (weighting a real survey to its population typically inflates variance by
# about 1.3-1.6; 1.5 is the middle of that range). A poll's reported sample size is the only input -- nothing about a poll's own quality enters the margin.
Z_95 = 1.96
DESIGN_EFFECT = 1.5


def margin_of_error(shares_by_poll: dict, weights: dict, sizes: dict, averages: dict) -> dict:
    """{key: 95% margin of error as a 0-1 fraction, or None} for each key of `averages`.

    The average is sum(w_i * p_i) / sum(w_i) over the polls that report the key, so with independent polls
        Var = DESIGN_EFFECT * p * (1 - p) * sum(w_i^2 / n_i) / (sum(w_i))^2        (n_i = poll i's sample size)
    and the margin is Z_95 * sqrt(Var), with p the average itself. Only polls that publish a sample size can enter (a missing size is never guessed); the average is re-weighted
    over just those polls for this calculation. Returns None for a key none of whose polls published a size. This is SAMPLING error only: it does not include the shared
    miss every poll can make (see the Poll Grading pages for how far real polls have missed historically)."""
    out = {}
    for key, p in averages.items():
        numerator = denominator = 0.0
        for poll_id, shares in shares_by_poll.items():
            n, w = sizes.get(poll_id), weights.get(poll_id, 0.0)
            if key in shares and shares[key] is not None and n and n > 0 and w > 0:
                numerator += w * w / n
                denominator += w
        if denominator <= 0:
            out[key] = None
            continue
        p = min(max(p, 0.0), 1.0)
        out[key] = Z_95 * math.sqrt(DESIGN_EFFECT * p * (1 - p) * numerator / (denominator * denominator))
    return out


def poll_margin_of_error(sample_size: int | None) -> float | None:
    """One poll's 95% margin of error on a share near 50% as a 0-1 fraction (the figure a poll's own write-up gives), with the same design effect as the aggregate; None without a
    published sample size."""
    if not sample_size or sample_size <= 0:
        return None
    return Z_95 * math.sqrt(DESIGN_EFFECT * 0.25 / sample_size)


def with_systematic(sampling: dict, systematic_margin_pp: float | None) -> dict:
    """{key: {"margin_of_error", "margin_sampling", "margin_systematic"}} -- the sampling margin joined with the error polls share (see systematic_miss_pp): independent sources,
    so the variances add. The historical figure is on the MARGIN between the top two; each share carries half of it (a point one candidate is over-polled is a point another is under-
    polled). With no historical figure the total is the sampling margin alone."""
    systematic = None if systematic_margin_pp is None else Z_95 * (systematic_margin_pp / 100.0) / 2.0
    out = {}
    for key, s in sampling.items():
        if s is None and systematic is None:
            total = None
        else:
            total = math.sqrt((s or 0.0) ** 2 + (systematic or 0.0) ** 2) if (s is not None or systematic is not None) else None
        out[key] = {"margin_of_error": total, "margin_sampling": s, "margin_systematic": systematic}
    return out


def random_effects_margin(shares: list[float], sizes: list[int | None]) -> dict | None:
    """95% margin of a plain (equal-weight) average of `shares` (0-1 fractions, one per poll) when no historical record of how far such averages miss is available.

    Two parts, added as variances:
      sampling -- each poll's own sampling variance, DESIGN_EFFECT * p * (1 - p) / n, averaged the way the mean is: sum(v_i) / k^2;
      between polls -- how much more the polls disagree than their sample sizes explain (house effects, different methods, real movement during the window):
                       tau^2 = max(0, sample variance of the shares - mean(v_i)), and the mean carries tau^2 / k.
    Needs at least 3 polls with sample sizes; otherwise None (a margin is never made up). Returns margins as 0-1 fractions: margin_of_error (total), margin_sampling, margin_between."""
    pairs = [(p, n) for p, n in zip(shares, sizes) if p is not None and n and n > 0]
    k = len(pairs)
    if k < 3:
        return None
    variances = [DESIGN_EFFECT * min(max(p, 0.0), 1.0) * (1 - min(max(p, 0.0), 1.0)) / n for p, n in pairs]
    mean = sum(p for p, _ in pairs) / k
    observed = sum((p - mean) ** 2 for p, _ in pairs) / (k - 1)
    tau2 = max(0.0, observed - sum(variances) / k)
    sampling_var = sum(variances) / (k * k)
    between_var = tau2 / k
    return {
        "margin_of_error": Z_95 * math.sqrt(sampling_var + between_var),
        "margin_sampling": Z_95 * math.sqrt(sampling_var),
        "margin_between": Z_95 * math.sqrt(between_var),
        "polls": k,
    }


def equal_weight_average_margin(shares: list[float | None], sizes: list[int | None]) -> dict | None:
    """95% margin of an equal-weight average of polls (the way every country's headline average is built), for ANY number of polls -- the countries' averages often rest on fewer than the
    three polls random_effects_margin needs.

    * sampling: the mean's sampling variance over the polls that published a sample size, sum(DESIGN_EFFECT * p * (1 - p) / n_i) / k^2 (k = how many);
    * between polls: only estimated with 3 or more sized polls (random_effects_margin); with fewer it is not guessed and not added;
    * floor: never smaller than the AVERAGE of the polls' own published-size margins (poll_margin_of_error), what one typical poll in the average carries -- polls share errors that no
      sampling formula captures, so the average is not allowed to look much more certain than the polls it is made of.
    None when no poll in the average published a sample size (a margin is never made up). Returns margin_of_error, margin_sampling, margin_between (None when not estimated), polls."""
    pairs = [(p, n) for p, n in zip(shares, sizes) if p is not None and n and n > 0]
    if not pairs:
        return None
    k = len(pairs)
    clamp = lambda p: min(max(p, 0.0), 1.0)  # noqa: E731
    sampling_var = sum(DESIGN_EFFECT * clamp(p) * (1 - clamp(p)) / n for p, n in pairs) / (k * k)
    between = random_effects_margin(shares, sizes)
    statistical = between["margin_of_error"] if between else Z_95 * math.sqrt(sampling_var)
    own = [poll_margin_of_error(n) for _, n in pairs]
    floor = sum(own) / len(own)
    return {
        "margin_of_error": max(statistical, floor),
        "margin_sampling": Z_95 * math.sqrt(sampling_var),
        "margin_between": between["margin_between"] if between else None,
        "margin_poll_average": floor,
        "margin_statistical": statistical,
        "polls": k,
    }


def _accuracy_for_polls(db: Session, polls, context: str | None):
    """(per-poll accuracy info, weight-multiplier per poll id, metadata) for one aggregate -- one batch lookup, never a query per poll. The multiplier is the organization's
    score-based weight (continuous, 0.25 for the weakest score to 1.00 for the strongest); a poll whose pollster has no reviewed alias or no rating is 'not yet graded' and gets the
    neutral weight. A grade is never borrowed from another context or country. The multipliers are only applied when the weighting is on (it is, unless POLL_ACCURACY_WEIGHTING=0);
    the per-poll information is returned either way so detail pages can show grades."""
    from app.services import pollster_grading_service as grading
    from app.services import pollster_ratings

    enabled = pollster_ratings.accuracy_weighting_enabled()
    table, version = pollster_ratings.grade_lookup(db, context) if context else ({}, None)
    info: dict[int, dict] = {}
    multipliers: dict[int, float] = {}
    for p in polls:
        rating = table.get(p.pollster)
        grade = rating["grade"] if rating else None
        multiplier = rating["multiplier"] if rating and grade is not None else grading.UNGRADED_MULTIPLIER
        info[p.id] = {"grade": grade, "grade_score": rating.get("grade_score") if rating else None, "status": rating["status"] if rating else "NOT_YET_GRADED", "multiplier": multiplier,
                      "pollster_id": rating["pollster_id"] if rating else None, "applied": enabled}
        multipliers[p.id] = multiplier if enabled else 1.0
    return info, multipliers, pollster_ratings.weighting_metadata(version, enabled)


def party_family(party: str | None) -> str:
    """Source data mixes full party names ("Democratic", "Republican") from
    some ingestion paths with abbreviations ("DEM", "REP") from others —
    this normalizes either to one consistent family so party comparisons
    work regardless of which form a given Candidate row happens to use.
    Mirrors the frontend's partyColorFamily() in map_app.js.
    """
    if not party:
        return "OTHER"
    p = party.strip().lower()
    if p.startswith("dem"):
        return "DEM"
    if p.startswith("rep"):
        return "REP"
    return "OTHER"


# A poll taken within the last 3 weeks is treated as fully current
# (weight 1.0, no handicap at all) — the real news cycle rarely swings a
# race meaningfully inside that short a window, and de-weighting
# genuinely fresh polling would just add noise for no real benefit.
RECENCY_GRACE_DAYS = 21
# Past that grace window, weight decays exponentially with a 45-day
# half-life — a poll 45 days past the grace period counts half as much
# as a fresh one, 90 days past counts a quarter, and so on. Chosen to
# land in the middle of the real ~30-60 day half-life range established
# public polling aggregators (FiveThirtyEight, RealClearPolitics) use
# for their own recency weighting, appropriate for this app's own
# real election cycle (races run a multi-month primary-through-general
# window, not a fast up-or-down referendum). A poll is never fully
# DISCARDED for age alone, however old — its weight only ever
# asymptotically approaches (never reaches) zero, the same "never
# discard real data, only de-emphasize it" principle this app already
# applies elsewhere (see e.g. PARTY_FALLBACK_COLOR-style conventions
# throughout the country-map ingestion scripts).
RECENCY_HALF_LIFE_DAYS = 45


def recency_weight(field_end_date: date, as_of: date | None = None) -> float:
    """Real weight in (0, 1] for one poll's own real field_end_date — see
    RECENCY_GRACE_DAYS/RECENCY_HALF_LIFE_DAYS's own module-level
    docstrings for the real reasoning behind both numbers. `as_of`
    defaults to the real current date; only ever overridden by a test
    that needs a fixed, reproducible "today"."""
    as_of = as_of or date.today()
    age_days = (as_of - field_end_date).days
    if age_days <= RECENCY_GRACE_DAYS:
        return 1.0
    decayed_days = age_days - RECENCY_GRACE_DAYS
    return 0.5 ** (decayed_days / RECENCY_HALF_LIFE_DAYS)


# States whose general election ballot is the top four finishers of a blanket primary, decided by ranked-choice voting (Alaska since 2022). For these the polling page lists
# the whole ballot (polled or not) instead of only the candidates a pollster happened to ask about. Election-law rule, not election data.
FULL_FIELD_GENERAL_STATES = {"02"}


def shows_full_field(race: Race) -> bool:
    """True when the polling page should list every candidate on the ballot: a blanket (top-four/top-two) primary, or a general election in a top-four state."""
    if race.election_type.value == "PRIMARY":
        return race.party is None and len(race.candidates) > 1
    return race.office.state_fips in FULL_FIELD_GENERAL_STATES


def average_polling(db: Session, race: Race, *, as_of: date | None = None, window_days: int | None = None) -> dict | None:
    """Everything a caller might need from this race's polling: the
    per-poll breakdown (adjusted responses) and the sorted, averaged
    per-candidate toplines. Returns None if no Poll rows exist for the
    race — callers decide how to report that (e.g. race_polling's
    {"available": False}, or the ticker simply skipping this race).
    """
    query = db.query(Poll).filter(Poll.race_id == race.id)
    if window_days is not None:
        if window_days < 1:
            raise ValueError("window_days must be positive")
        as_of = as_of or date.today()
        query = query.filter(Poll.field_end_date >= as_of - timedelta(days=window_days), Poll.field_end_date <= as_of)
    polls = query.order_by(Poll.field_end_date.desc()).all()
    if not polls:
        return None

    poll_ids = [p.id for p in polls]
    responses = db.query(PollResponse).filter(PollResponse.poll_id.in_(poll_ids)).all()
    candidate_ids = {r.candidate_id for r in responses}
    candidates_by_id = {c.id: c for c in db.query(Candidate).filter(Candidate.id.in_(candidate_ids)).all()}
    return _aggregate_polling(db, race, polls, responses, candidates_by_id, as_of)


def average_polling_many(db: Session, races, *, as_of: date | None = None, window_days: int | None = None) -> dict:
    """The same averages for a directory, with three shared record queries.

    No cross-request cache: newly ingested polls and withdrawals are reflected
    immediately. All weighting, ranked-choice and missing-data rules below are
    shared with average_polling.
    """
    if window_days is not None and window_days < 1:
        raise ValueError("window_days must be positive")
    races = list(races)
    if not races:
        return {}
    query = db.query(Poll).filter(Poll.race_id.in_([race.id for race in races]))
    if window_days is not None:
        as_of = as_of or date.today()
        query = query.filter(Poll.field_end_date >= as_of - timedelta(days=window_days), Poll.field_end_date <= as_of)
    polls = query.order_by(Poll.field_end_date.desc()).all()
    responses = db.query(PollResponse).filter(PollResponse.poll_id.in_(query.with_entities(Poll.id))).all()
    candidates = {c.id: c for c in db.query(Candidate).filter(Candidate.id.in_({r.candidate_id for r in responses})).all()}
    polls_by_race = {}
    responses_by_poll = {}
    for poll in polls:
        polls_by_race.setdefault(poll.race_id, []).append(poll)
    for response in responses:
        responses_by_poll.setdefault(response.poll_id, []).append(response)
    result = {}
    for race in races:
        race_polls = polls_by_race.get(race.id, [])
        race_responses = [response for poll in race_polls for response in responses_by_poll.get(poll.id, [])]
        race_candidates = {r.candidate_id: candidates[r.candidate_id] for r in race_responses if r.candidate_id in candidates}
        result[race.id] = _aggregate_polling(db, race, race_polls, race_responses, race_candidates, as_of) if race_polls else None
    return result


def _aggregate_polling(db, race, polls, responses, candidates_by_id, as_of):
    responses_by_poll = {}
    for response in responses:
        responses_by_poll.setdefault(response.poll_id, []).append(response)
    # A candidate who's since dropped out of the race (see Candidate.withdrawn
    # — e.g. Graham Platner's July 2026 withdrawal from ME's Senate general)
    # shouldn't keep appearing in the CURRENT polling topline just because an
    # old poll tested him — same convention as _sorted_candidates/
    # _ballot_preview in routes_map.py. The old poll rows themselves stay in
    # the DB untouched (real, historical data), just excluded from this
    # aggregate.
    active_ids = {cid for cid, c in candidates_by_id.items() if not c.withdrawn}

    # Every poll is averaged exactly as published (no house-effect correction: the organization's score already carries its lean). The name `adjusted_by_poll` is kept for the
    # callers that already read it.
    adjusted_by_poll: dict[int, dict[int, float]] = {}
    for p in polls:
        adjusted_by_poll[p.id] = {r.candidate_id: r.pct for r in responses_by_poll.get(p.id, []) if r.candidate_id in active_ids}

    # A poll that no longer has at least 2 active candidates after the
    # withdrawn-candidate filter above (e.g. an old head-to-head poll of a
    # matchup where one side has since dropped out) can't represent a
    # meaningful comparison for the CURRENT race anymore — surfacing just
    # the remaining candidate's old number would read as current polling
    # when it isn't. Drop the whole poll from this aggregate rather than
    # show a one-sided fragment; the real poll data stays in the DB either
    # way, this only affects what this race's current topline reflects.
    polls = [p for p in polls if len(adjusted_by_poll[p.id]) >= 2]
    if not polls:
        return None
    # Keep adjusted_by_poll in sync with the filtered polls list — otherwise
    # the sums/counts pass below (which iterates adjusted_by_poll, not
    # polls) would still fold in the dropped one-sided fragments.
    adjusted_by_poll = {p.id: adjusted_by_poll[p.id] for p in polls}

    # Weighted (not plain) mean — see recency_weight's own docstring:
    # sums/weight_sums both accumulate pct*weight/weight per candidate,
    # stacking on top of the house-effect correction already baked into
    # adjusted_by_poll above. n_polls stays a plain, unweighted COUNT
    # (how many real polls this average draws on), never the weight sum
    # — that's still the real, meaningful number to show a caller,
    # weighting only ever changes how much each one counts internally.
    # Accuracy weighting (improvements.txt 2026-10-22 plan): final weight = the recency weight above x the survey's accuracy multiplier (a whole-survey factor; it never
    # scales a share). Off by default (POLL_ACCURACY_WEIGHTING) -- then every multiplier is 1.0 and the averages are exactly what they were.
    from app.services import pollster_ratings

    accuracy_by_poll, multipliers, accuracy_meta = _accuracy_for_polls(db, polls, pollster_ratings.context_for_race(race.office.type, race.election_type))
    systematic = pollster_ratings.systematic_margin_pp(db)

    def aggregate(subset):
        sums: dict[int, float] = {}
        weight_sums: dict[int, float] = {}
        counts: dict[int, int] = {}
        poll_weight: dict[int, float] = {}
        for p in subset:
            w = recency_weight(p.field_end_date, as_of) * multipliers[p.id]
            poll_weight[p.id] = w
            for cid, pct in adjusted_by_poll[p.id].items():
                sums[cid] = sums.get(cid, 0.0) + pct * w
                weight_sums[cid] = weight_sums.get(cid, 0.0) + w
                counts[cid] = counts.get(cid, 0) + 1
        moe = with_systematic(margin_of_error({p.id: adjusted_by_poll[p.id] for p in subset}, poll_weight, {p.id: p.sample_size for p in subset}, {cid: sums[cid] / weight_sums[cid] for cid in sums}), systematic)
        # A real, sourced photo always sorts first (see Candidate.photo_url and routes_map.py's _relevance_sort_key, the same convention used everywhere else a candidate list is
        # ranked); within that, by real average poll standing.
        return sorted(
            ({"name": candidates_by_id[cid].name, "party": candidates_by_id[cid].party, "photo_url": candidates_by_id[cid].photo_url, "avg_pct": sums[cid] / weight_sums[cid],
              "n_polls": counts[cid], **moe[cid]} for cid in sums),
            key=lambda c: (c["photo_url"] is None, -c["avg_pct"]),
        )

    # Ranked-choice polls come in two stages from one sample. The main average is every ordinary / first-choice poll; the after-reallocation (final round) polls are averaged on
    # their own and only reported when there are some -- the two are never mixed into one set of shares.
    # A ranked-choice poll's hypothetical rounds (ROUND_1, ROUND_2 ... up to FINAL_ROUND) are separate rows of one sample; only the last, FINAL_ROUND, is averaged on its own, and none of them
    # is a first-choice poll.
    rcv_stages = ("ROUND_1", "ROUND_2", "ROUND_3", "FINAL_ROUND")
    final_polls = [p for p in polls if p.rcv_stage == "FINAL_ROUND"]
    main_polls = [p for p in polls if p.rcv_stage not in rcv_stages] or polls
    averaged = aggregate(main_polls)
    final_round = aggregate(final_polls) if final_polls and len(main_polls) != len(polls) else []
    polled_ids = {candidates_by_id[cid].id for p in polls for cid in adjusted_by_poll[p.id]}
    unpolled = []
    if shows_full_field(race):
        polled_names = {c["name"] for c in averaged} | {c["name"] for c in final_round}
        # A candidate who withdrew is dropped from a GENERAL race's list (the ballot is set; the replacement is on it), and kept, flagged, in a primary's.
        unpolled = [{"name": c.name, "party": c.party, "photo_url": c.photo_url, "withdrawn": bool(c.withdrawn)} for c in race.candidates
                    if c.name not in polled_names and c.id not in polled_ids and not (c.withdrawn and race.election_type == ElectionType.GENERAL)]

    return {
        "polls": polls,
        "candidates_by_id": candidates_by_id,
        "adjusted_by_poll": adjusted_by_poll,
        "averaged": averaged,
        "final_round": final_round,
        "unpolled_candidates": unpolled,
        "accuracy_by_poll": accuracy_by_poll,
        "accuracy_weighting": accuracy_meta,
    }


GENERIC_BALLOT_PARTY_LABELS = {"DEM": "Generic Democrat", "REP": "Generic Republican", "OTHER": "Other/Undecided"}


def average_generic_ballot(db: Session) -> dict | None:
    """Same age- and organization-weighted averaging (with a margin of error) as average_polling, over
    GenericBallotPoll/GenericBallotResponse instead of a specific race's
    Poll/PollResponse — the national "would you vote for the Democrat or
    Republican in your district" tracker. Returns None if no
    GenericBallotPoll rows exist yet.
    """
    polls = db.query(GenericBallotPoll).order_by(GenericBallotPoll.field_end_date.desc()).all()
    if not polls:
        return None

    poll_ids = [p.id for p in polls]
    responses = db.query(GenericBallotResponse).filter(GenericBallotResponse.poll_id.in_(poll_ids)).all()
    responses_by_poll: dict[int, list[GenericBallotResponse]] = {}
    for r in responses:
        responses_by_poll.setdefault(r.poll_id, []).append(r)

    # A generic-ballot response's key IS already its party; every poll is averaged as published.
    adjusted_by_poll: dict[int, dict[str, float]] = {}
    for p in polls:
        adjusted_by_poll[p.id] = {r.party: r.pct for r in responses_by_poll.get(p.id, [])}

    # Weighted mean — same recency_weight stacking on top of the house-
    # effect correction as average_polling's own (see that function's
    # own comment).
    from app.services import pollster_ratings

    accuracy_by_poll, multipliers, accuracy_meta = _accuracy_for_polls(db, polls, pollster_ratings.GENERIC_BALLOT_CONTEXT)
    sums: dict[str, float] = {}
    weight_sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    poll_weight: dict[int, float] = {}
    for p in polls:
        w = recency_weight(p.field_end_date) * multipliers[p.id]
        poll_weight[p.id] = w
        for party, pct in adjusted_by_poll[p.id].items():
            sums[party] = sums.get(party, 0.0) + pct * w
            weight_sums[party] = weight_sums.get(party, 0.0) + w
            counts[party] = counts.get(party, 0) + 1
    moe = with_systematic(margin_of_error(adjusted_by_poll, poll_weight, {p.id: p.sample_size for p in polls}, {party: sums[party] / weight_sums[party] for party in sums}), pollster_ratings.systematic_margin_pp(db))

    averaged = sorted(
        (
            {
                "name": GENERIC_BALLOT_PARTY_LABELS.get(party, party),
                "party": party,
                "photo_url": None,
                "avg_pct": sums[party] / weight_sums[party],
                "n_polls": counts[party],
                **moe[party],
            }
            for party in sums
        ),
        key=lambda c: -c["avg_pct"],
    )

    return {
        "polls": polls,
        "adjusted_by_poll": adjusted_by_poll,
        "averaged": averaged,
        "accuracy_by_poll": accuracy_by_poll,
        "accuracy_weighting": accuracy_meta,
    }


def average_topic_polls(db: Session, topics: list[str]) -> dict[str, dict | None]:
    """average_topic_poll for several series, reading their polls and responses together."""
    polls: dict[str, list[TopicPoll]] = {topic: [] for topic in topics}
    for poll in db.query(TopicPoll).filter(TopicPoll.topic.in_(topics)).order_by(TopicPoll.field_end_date.desc()).all():
        polls[poll.topic].append(poll)
    ids = [p.id for group in polls.values() for p in group]
    responses = db.query(TopicPollResponse).filter(TopicPollResponse.poll_id.in_(ids)).all() if ids else []
    return {topic: _topic_average(group, responses) for topic, group in polls.items()}


def average_topic_poll(db: Session, topic: str) -> dict | None:
    """Same real-polls-only averaging as average_polling/average_generic_ballot,
    for a TopicPoll series (presidential approval, an organization's
    favorability among a named subgroup, etc.) instead of a race or the
    generic ballot. No house-effect correction here -- unlike a race's D-vs-R
    matchup or the generic ballot, a response label like "Approve"/
    "Favorable" isn't inherently a party, and this app doesn't have a real,
    disclosed per-pollster bias figure for these specific series to correct
    with (Poll.house_effect_pts fabricating one would violate the same
    no-guessing rule the correction itself exists to uphold) -- responses are
    otherwise averaged as published, still weighted by recency_weight (an
    approval tracker is just as real-time-sensitive as a horserace poll,
    even with no partisan-lean correction to stack it with here).
    """
    return average_topic_polls(db, [topic])[topic]


def _topic_average(polls: list[TopicPoll], responses: list[TopicPollResponse]) -> dict | None:
    if not polls:
        return None

    own = {p.id for p in polls}
    responses_by_poll: dict[int, dict[str, float]] = {}
    for r in responses:
        if r.poll_id in own:
            responses_by_poll.setdefault(r.poll_id, {})[r.label] = r.pct

    sums: dict[str, float] = {}
    weight_sums: dict[str, float] = {}
    counts: dict[str, int] = {}
    poll_weight: dict[int, float] = {}
    for p in polls:
        w = recency_weight(p.field_end_date)
        poll_weight[p.id] = w
        for label, pct in responses_by_poll.get(p.id, {}).items():
            sums[label] = sums.get(label, 0.0) + pct * w
            weight_sums[label] = weight_sums.get(label, 0.0) + w
            counts[label] = counts.get(label, 0) + 1
    moe = margin_of_error(responses_by_poll, poll_weight, {p.id: p.sample_size for p in polls}, {label: sums[label] / weight_sums[label] for label in sums})

    averaged = sorted(
        (
            {
                "name": label,
                "party": None,
                "photo_url": None,
                "avg_pct": sums[label] / weight_sums[label],
                "n_polls": counts[label],
                "margin_of_error": moe[label],                 # sampling only: there is no polling-miss history for approval-type series
            }
            for label in sums
        ),
        key=lambda c: -c["avg_pct"],
    )

    return {
        "polls": polls,
        "adjusted_by_poll": responses_by_poll,
        "averaged": averaged,
    }

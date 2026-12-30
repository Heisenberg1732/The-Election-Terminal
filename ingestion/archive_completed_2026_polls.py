"""Match stored, raw 2026 polls to provider-final, post-canvass-checked results.

No forecasts, winner calls, corrected averages or incomplete county sums are
outcome benchmarks. Exact candidate IDs, election stage and vote basis must match.
"""
from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.models.election import Candidate, ElectionType, GenericBallotPoll, GenericBallotResponse, Office, OfficeType, Poll, PollResponse, Race, ResultSnapshot, State
from app.models.polling_history import HistoricalOutcome, HistoricalQuestion, HistoricalSurvey, Pollster, PollsterAlias
from app.services.local_places import LOCAL_PLACE_FIPS

SOURCE = "terminal_2026_completed"
BALLOTS = {OfficeType.SENATE: "Sen", OfficeType.HOUSE: "House", OfficeType.HOUSE_SPECIAL: "House",
           OfficeType.GOVERNOR: "Gov", OfficeType.LIEUTENANT_GOVERNOR: "LG", OfficeType.ATTORNEY_GENERAL: "AG",
           OfficeType.SECRETARY_OF_STATE: "SoS", OfficeType.BALLOT_MEASURE: "Measure", OfficeType.OTHER_STATEWIDE: "Statewide",
           OfficeType.STATE_HOUSE: "StateLower", OfficeType.STATE_LEG_LOWER: "StateLower", OfficeType.STATE_LEG_UPPER: "StateUpper"}


def _utc(dt):
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, default=str).encode()).hexdigest()


def final_result(race, office, candidates, snapshots, now):
    """Return a complete, coherent final candidate list, or an explicit reason."""
    if race.is_rcv or (office.seats or 1) != 1:
        return None, "unsupported ranked-choice or multi-member vote basis"
    if race.final_check_completed_at is None or _utc(race.final_check_completed_at) > now:
        return None, "awaiting post-canvass result check"
    if _utc(race.final_check_completed_at).date() <= race.election_date:
        return None, "awaiting post-election result check"
    active = [c for c in candidates if not c.withdrawn]
    if len(active) < 2:
        return None, "fewer than two ballot candidates"
    rows = {s.candidate_id: s for s in snapshots}
    if any(c.id not in rows for c in active):
        return None, "missing candidate-level final results"
    selected = [(c, rows[c.id]) for c in active]
    for _, s in selected:
        if not s.is_final or s.pct_reporting < 1 or s.votes is None or s.vote_pct is None:
            return None, "awaiting provider-final complete vote totals"
        if s.votes < 0 or not 0 <= s.vote_pct <= 1 or _utc(s.timestamp) > now:
            return None, "invalid or future result data"
        if _utc(s.timestamp).date() < race.election_date:
            return None, "result predates its election"
    if not 0 < sum(s.votes for _, s in selected) or sum(s.vote_pct for _, s in selected) > 1.001:
        return None, "inconsistent final totals"
    if max(_utc(s.timestamp) for _, s in selected) > _utc(race.final_check_completed_at):
        return None, "new results require another post-canvass check"
    published = [s.source_published_at or s.timestamp for _, s in selected]
    if (max(_utc(t) for t in published) - min(_utc(t) for t in published)).total_seconds() > 5:
        return None, "candidate results are from different batches"
    selected.sort(key=lambda item: (-item[1].votes, item[0].id))
    if len(selected) > 2 and selected[1][1].votes == selected[2][1].votes:
        return None, "ambiguous top-two finishers"
    return selected, None


def collect(db, now: datetime):
    """Batch-load eligible records; latest non-final corrections block old finals."""
    context = db.execute(select(Poll, Race, Office, State).join(Race, Race.id == Poll.race_id).join(Office, Office.id == Race.office_id)
                         .join(State, State.fips == Office.state_fips).where(Race.election_date >= date(2026, 1, 1), Race.election_date < date(2027, 1, 1),
                                                               Office.state_fips.notin_(LOCAL_PLACE_FIPS))     # a city's mayor is not graded as a governor's race
                         .execution_options(all_election_years=True)).all()
    # All 435 regular districts are needed for a national generic-ballot benchmark,
    # including districts without any polling. A partial national sum is never used.
    house = db.execute(select(Race, Office, State).join(Office, Office.id == Race.office_id).join(State, State.fips == Office.state_fips)
                       .where(Race.election_date == date(2026, 11, 3), Race.election_type == ElectionType.GENERAL,
                              Office.type == OfficeType.HOUSE, State.abbr != "DC")
                       .execution_options(all_election_years=True)).all()
    race_ids = {r.id for _, r, _, _ in context} | {r.id for r, _, _ in house}
    candidates, snapshots, responses = defaultdict(list), defaultdict(list), defaultdict(dict)
    if race_ids:
        for c in db.scalars(select(Candidate).where(Candidate.race_id.in_(race_ids))):
            candidates[c.race_id].append(c)
        ranked = select(ResultSnapshot.id.label("id"), func.row_number().over(
            partition_by=(ResultSnapshot.race_id, ResultSnapshot.candidate_id),
            order_by=(ResultSnapshot.timestamp.desc(), ResultSnapshot.id.desc())).label("rank")).where(
                ResultSnapshot.race_id.in_(race_ids), ResultSnapshot.county_fips.is_(None), ResultSnapshot.round_number.is_(None)).subquery()
        for s in db.scalars(select(ResultSnapshot).join(ranked, ResultSnapshot.id == ranked.c.id).where(ranked.c.rank == 1)):
            snapshots[s.race_id].append(s)
        for response in db.scalars(select(PollResponse).join(Poll, Poll.id == PollResponse.poll_id).where(Poll.race_id.in_(race_ids))):
            responses[response.poll_id][response.candidate_id] = response.pct
    cache = {}
    for race, office, _ in [*(tuple(row[1:]) for row in context), *house]:
        if race.id not in cache:
            cache[race.id] = final_result(race, office, candidates[race.id], snapshots[race.id], now)
    pending, excluded, pairs = {}, Counter(), []
    for poll, race, office, state in context:
        if office.type not in BALLOTS or poll.rcv_stage not in (None, "FIRST_CHOICE"):
            excluded["unsupported poll vote basis"] += 1
            continue
        result, reason = cache[race.id]
        if result is None:
            if reason.startswith("unsupported") or reason == "fewer than two ballot candidates":
                excluded[reason] += 1
            else:
                pending[str(race.id)] = reason
            continue
        if poll.field_end_date > race.election_date or not poll.source_url.startswith(("https://", "http://")):
            excluded["post-election or unsourced poll"] += 1
            continue
        top = result[:2]
        shares = [responses[poll.id].get(c.id) for c, _ in top]
        if any(p is None or not 0 <= p <= 1 for p in shares) or sum(shares) > 1.001:
            excluded["poll missing comparable top-two responses"] += 1
            continue
        sample = _hash([poll.pollster, poll.source_url, str(poll.field_end_date), poll.sample_size, poll.population, state.abbr])
        pairs.append({"key": _hash([sample, race.id]), "survey": sample, "label": poll.pollster,
                      "field": str(poll.field_end_date), "sample_size": poll.sample_size, "url": poll.source_url,
                      "contest": f"terminal2026:race:{race.id}", "election": str(race.election_date),
                      "ballot": BALLOTS[office.type] + ("-P" if race.election_type == ElectionType.PRIMARY else "-G"),
                      "location": state.abbr + (f"-{office.district}" if office.district else ""),
                      "names": [c.name for c, _ in top], "parties": [c.party for c, _ in top],
                      "poll": shares, "actual": [s.vote_pct for _, s in top],
                      "known_on": max(_utc(s.timestamp).date() for _, s in result).isoformat(),
                      "evidence": f"Provider-final complete statewide/district rows {[s.id for _, s in result]}; post-canvass check {race.final_check_completed_at.isoformat()}."})
    generics = list(db.scalars(select(GenericBallotPoll).where(GenericBallotPoll.field_end_date >= date(2026, 1, 1), GenericBallotPoll.field_end_date <= date(2026, 11, 3))))
    if generics:
        districts = {(office.state_fips, office.district) for _, office, _ in house}
        complete = len(house) == len(districts) == 435 and all(cache[r.id][0] for r, _, _ in house)
        if not complete:
            pending["national_house"] = "awaiting all 435 coherent, post-canvass-checked House district totals"
        else:
            totals = Counter()
            for race, _, _ in house:
                for candidate, snapshot in cache[race.id][0]:
                    totals[candidate.party] += snapshot.votes
            # Missing write-in/other candidates cannot shrink the denominator.
            # Require the listed choices to account for the full source vote.
            if any(abs(sum(s.vote_pct for _, s in cache[r.id][0]) - 1) > .0001 for r, _, _ in house):
                pending["national_house"] = "House district denominator or write-in coverage is incomplete"
            elif totals["DEM"] and totals["REP"]:
                gr = defaultdict(dict)
                ids = {p.id for p in generics}
                for r in db.scalars(select(GenericBallotResponse).where(GenericBallotResponse.poll_id.in_(ids))):
                    gr[r.poll_id][r.party] = r.pct
                for poll in generics:
                    if not poll.source_url.startswith(("http://", "https://")):
                        excluded["unsourced generic poll"] += 1
                        continue
                    shares = [gr[poll.id].get(p) for p in ("DEM", "REP")]
                    if any(p is None or not 0 <= p <= 1 for p in shares) or sum(shares) > 1.001:
                        excluded["generic poll missing comparable responses"] += 1
                        continue
                    sample = _hash([poll.pollster, poll.source_url, str(poll.field_end_date), poll.sample_size, poll.population, "US"])
                    pairs.append({"key": _hash([sample, "national_house"]), "survey": sample, "label": poll.pollster,
                                  "field": str(poll.field_end_date), "sample_size": poll.sample_size, "url": poll.source_url,
                                  "contest": "terminal2026:house-national", "election": "2026-11-03", "ballot": "House-G-US", "location": "US",
                                  "names": ["Democratic candidates", "Republican candidates"], "parties": ["DEM", "REP"], "poll": shares,
                                  "actual": [totals[p] / sum(totals.values()) for p in ("DEM", "REP")],
                                  "known_on": max(_utc(s.timestamp).date() for r, _, _ in house for _, s in cache[r.id][0]).isoformat(),
                                  "evidence": "All 435 regular House districts have provider-final complete candidate counts and post-canvass checks; all parties included in denominator."})
    grouped = defaultdict(list)
    for pair in pairs:
        grouped[pair["key"]].append(pair)
    accepted = []
    for group in grouped.values():
        if len({tuple(p["poll"]) for p in group}) != 1:
            excluded["ambiguous variants of the same fielding and contest"] += len(group)
        else:
            accepted.append(group[0])
    accepted.sort(key=lambda p: p["key"])
    return accepted, {"pending": pending, "excluded": dict(excluded), "stored_race_polls": len(context),
                      "accepted_questions": len(accepted), "unique_fieldings": len({p["survey"] for p in accepted})}


def archive(db, pairs):
    """Upsert matched evidence; caller publishes ratings and commits atomically."""
    aliases = {a.label: a.pollster_id for a in db.query(PollsterAlias)}
    firms = {p.id: p for p in db.query(Pollster)}
    by_name = defaultdict(list)
    for p in firms.values():
        by_name[p.name].append(p.id)
    outcomes = {o.contest_id: o for o in db.query(HistoricalOutcome).filter_by(source=SOURCE)}
    surveys = {s.source_survey_id: s for s in db.query(HistoricalSurvey).filter_by(source=SOURCE)}
    questions = {q.source_question_id: q for q in db.query(HistoricalQuestion).filter_by(source=SOURCE)}
    for pair in pairs:
        label = pair["label"]
        pid = aliases.get(label)
        if pid is None:
            matches = by_name[label]
            if len(matches) > 1:
                raise ValueError(f"ambiguous exact pollster identity: {label}")
            pid = matches[0] if matches else "terminal:" + _hash(label)[:24]
            if pid not in firms:
                firm = Pollster(id=pid, name=label, kind="firm", country="USA", source=SOURCE)
                db.add(firm)
                db.flush()
                firms[pid] = firm
                by_name[label].append(pid)
            db.add(PollsterAlias(pollster_id=pid, label=label, evidence_type="exact_published_poll_label",
                                evidence_note=f"Exact organization label in sourced 2026 poll: {pair['url']}; no fuzzy merge."))
            aliases[label] = pid
        cid = pair["contest"]
        if cid not in outcomes:
            outcomes[cid] = HistoricalOutcome(contest_id=cid, cycle="2026", country="USA", source=SOURCE)
            db.add(outcomes[cid])
        outcome = outcomes[cid]
        outcome.election_date = date.fromisoformat(pair["election"])
        outcome.ballot, outcome.location = pair["ballot"], pair["location"]
        outcome.cand1_name, outcome.cand2_name = pair["names"]
        outcome.cand1_party, outcome.cand2_party = pair["parties"]
        outcome.cand1_actual, outcome.cand2_actual = pair["actual"]
        outcome.known_on = date.fromisoformat(pair["known_on"])
        outcome.source_note = pair["evidence"] + " Source-reported vote shares, never normalized to the two leaders; provider-final is not independently asserted to be legal certification."
        sid = pair["survey"]
        if sid not in surveys:
            survey = HistoricalSurvey(source=SOURCE, source_survey_id=sid, pollster_id=pid, label=label,
                                      field_date=date.fromisoformat(pair["field"]), field_date_kind="field_end_date", sample_size=pair["sample_size"],
                                      source_file_sha256=_hash([sid, pair["url"]]))
            db.add(survey)
            db.flush()
            surveys[sid] = survey
        if pair["key"] not in questions:
            questions[pair["key"]] = HistoricalQuestion(source=SOURCE, source_question_id=pair["key"], survey_id=surveys[sid].id, contest_id=cid)
            db.add(questions[pair["key"]])
        questions[pair["key"]].cand1_pct, questions[pair["key"]].cand2_pct = pair["poll"]
    db.flush()

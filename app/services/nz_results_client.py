"""Free Electoral Commission XML results, separate from Wikipedia polling.

Reviewed 2026 identities: official 9 October release lists 17 parties / 530
candidates (469 electorate, 61 list-only). The 71 electorates match existing
geometry after the three explicit Mt/Mount aliases. No fuzzy geographic joins.
"""
from __future__ import annotations

from datetime import datetime, timezone, timedelta
from xml.etree import ElementTree as ET
from zoneinfo import ZoneInfo
import re

# The Commission's official results (declared 27 November 2026, special votes included). The election-night count lived in a separate
# "_preliminary" directory with the same document shapes; it was withdrawn when the official results were published.
BASE = "https://electionresults.govt.nz/electionresults_2026/xml/"
OFFICIAL_DIRECTORY = "/electionresults_2026/"          # only this directory's counts may be called final
CLOSE = datetime(2026, 11, 7, 6, tzinfo=timezone.utc)
NZ = ZoneInfo("Pacific/Auckland")
ELECTORATE_ALIASES = {"Mt Albert": "Mount Albert", "Mt Maunganui": "Mount Maunganui", "Mt Roskill": "Mount Roskill"}
PARTY_ALIASES = {
    "National Party": "National", "Labour Party": "Labour", "Green Party": "Greens",
    "ACT New Zealand": "ACT", "New Zealand First Party": "NZ First",
    "Opportunity Party": "Opportunity", "Te Pāti Māori": "Māori Party",
}


def xml_root(content: bytes, tag: str):
    if len(content) > 5_000_000 or re.search(br"<!\s*(?:DOCTYPE|ENTITY)", content, re.I):
        raise ValueError("Oversized XML or entity declaration")
    root = ET.fromstring(content)
    if root.tag != tag:
        raise ValueError(f"Expected {tag} XML, received {root.tag}")
    if any(str(root.get(k, "")).lower() in {"true", "test", "demo", "rehearsal"} for k in ("test", "is_test", "environment")):
        raise ValueError("Test/rehearsal feed cannot supply live results")
    return root


def integer(parent, path, *, optional=False):
    value = parent.findtext(path)
    if value is None and optional:
        return None
    if value is None or not re.fullmatch(r"\d+", value.strip()):
        raise ValueError(f"Missing/invalid non-negative integer: {path}")
    return int(value)


def source_time(root, now):
    stamp = datetime.fromisoformat(root.get("updated", ""))
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=NZ)
    stamp = stamp.astimezone(timezone.utc)
    if stamp.year != 2026 or stamp > now.astimezone(timezone.utc) + timedelta(minutes=5):
        raise ValueError("Wrong election year or future source timestamp")
    return stamp


def candidate_name(value):
    surname, separator, given = value.partition(",")
    return f"{given.strip()} {surname.strip().title()}" if separator else value.strip()


def metadata(electorates_xml, parties_xml, candidates_xml, geometry_names):
    electorates = {}
    for e in xml_root(electorates_xml, "electorates"):
        key, name = e.get("e_no"), e.findtext("electorate_name")
        name = ELECTORATE_ALIASES.get(name, name)
        if not key or not key.isdigit() or name not in geometry_names or key in electorates:
            raise ValueError(f"Unresolved/duplicate electorate {key}: {name}")
        electorates[key] = {"id": key, "name": name}
    if len(electorates) != 71 or len({e['name'] for e in electorates.values()}) != 71:
        raise ValueError("Expected all 71 unique reviewed electorates")
    parties = {"0": {"id": "0", "name": "Independent", "abbrev": None, "registered": False}}
    for p in xml_root(parties_xml, "parties"):
        key, official = p.get("p_no"), p.findtext("party_name")
        if not key or not key.isdigit() or not official or key in parties:
            raise ValueError("Invalid/duplicate party metadata")
        parties[key] = dict(id=key, name=PARTY_ALIASES.get(official, official), officialName=official,
            abbrev=p.findtext("abbrev"), registered=p.findtext("registered") == "yes")
    if sum(p['registered'] for p in parties.values()) != 17:
        raise ValueError("Party roster changed; review official metadata before publication")
    candidates = {}
    for c in xml_root(candidates_xml, "candidates"):
        key, electorate, party = c.get("c_no"), c.findtext("electorate"), c.findtext("party")
        if not key or not key.isdigit() or key in candidates or party not in parties or (electorate != "0" and electorate not in electorates):
            raise ValueError("Unresolved candidate/party/electorate identity")
        name = c.findtext("candidate_name")
        if not name:
            raise ValueError("Candidate without a name")
        rank = integer(c, "list_no", optional=True)
        candidates[key] = dict(id=key, name=candidate_name(name), sourceName=name, electorate=electorate,
            partyId=party, party=parties[party]['name'], listRank=rank if rank and rank > 0 else None)
    if len(candidates) != 530 or sum(c['electorate'] != '0' for c in candidates.values()) != 469:
        raise ValueError("Candidate roster changed; review official 2026 identities")
    return dict(electorates=electorates, parties=parties, candidates=candidates)


def progress(root):
    done = integer(root, "./statistics/total_voting_places_counted")
    total = integer(root, "./statistics/total_voting_places", optional=True)
    percent = root.findtext("./statistics/percent_voting_places_counted")
    percent = float(percent) if percent is not None else None
    if percent is not None and not 0 <= percent <= 100:
        raise ValueError("Invalid source counting percentage")
    if total is not None and done > total:
        raise ValueError("More counted places than total places")
    return dict(placesCounted=done, placesTotal=total, reportingPct=percent,
        reportingBasis="voting_places", specialVotesComplete=False)


def official_count_complete(votes, counted):
    """This document's count is the whole result: published in the official directory, with votes in it and every voting place counted."""
    return OFFICIAL_DIRECTORY in BASE and votes > 0 and counted['reportingPct'] == 100


def _validate_live_time(stamp, votes, now):
    if votes > 0 and (now < CLOSE or stamp < CLOSE):
        raise ValueError("Pre-close/stale positive counts cannot be published")


def national(content, meta, now):
    root = xml_root(content, "election")
    stamp = source_time(root, now)
    parties = {}
    for p in root.findall("./partystatus/party"):
        key = p.get("p_no")
        if key not in meta['parties'] or key in parties:
            raise ValueError(f"Unresolved/duplicate national party {key}")
        parties[key] = dict(votes=integer(p, "votes"), listSeats=integer(p, "party_seats", optional=True),
            electorateSeats=integer(p, "candidate_seats", optional=True), seats=integer(p, "total_seats", optional=True))
        seats = parties[key]
        if all(seats[x] is not None for x in ('listSeats','electorateSeats','seats')) and seats['listSeats']+seats['electorateSeats'] != seats['seats']:
            raise ValueError("Inconsistent source seat allocation")
    if set(parties) != {k for k,p in meta['parties'].items() if p['registered']}:
        raise ValueError("Incomplete national party roster")
    total = sum(p['votes'] for p in parties.values())
    _validate_live_time(stamp, total, now)
    allocation = all(p['seats'] is not None for p in parties.values()) and 120 <= sum(p['seats'] for p in parties.values()) <= 200
    reported_turnout=root.findtext('./statistics/percent_votes_cast')
    reported_turnout=float(reported_turnout) if reported_turnout is not None else None
    if reported_turnout is not None and not 0<=reported_turnout<=100:
        raise ValueError('Invalid source turnout percentage')
    counted = progress(root)
    final = bool(allocation and official_count_complete(total, counted)
                 and integer(root, './statistics/total_electorates_final', optional=True) == len(meta['electorates']))
    counted['specialVotesComplete'] = final
    return dict(sourceUpdated=stamp.isoformat(), totalVotes=total, parties=parties, available=total > 0,
        countedBallots=integer(root, './statistics/total_votes_cast', optional=True),
        reportedTurnoutPct=reported_turnout,
        allocationAvailable=bool(total > 0 and allocation), isFinal=final, **counted)


def election_statistics(content, now):
    root=xml_root(content,'statistics')
    stamp=source_time(root,now)
    registered=integer(root,'total_electors')
    if not 0<registered<=20_000_000:
        raise ValueError('Invalid official registered-elector total')
    return dict(registeredElectors=registered,sourceUpdated=stamp.isoformat(),sourceUrl=BASE+'statistics.xml')


def electorate(content, key, meta, now):
    root = xml_root(content, "electorate")
    if root.get('e_no') != key or key not in meta['electorates']:
        raise ValueError("Wrong electorate identity")
    stamp = source_time(root, now)
    candidates, parties = {}, {}
    for c in root.findall('./candidatevotes/candidate'):
        cid = c.get('c_no')
        if cid in candidates or cid not in meta['candidates'] or meta['candidates'][cid]['electorate'] != key:
            raise ValueError(f"Unresolved candidate {cid} in electorate {key}")
        candidates[cid] = integer(c,'votes')
    expected = {cid for cid,c in meta['candidates'].items() if c['electorate'] == key}
    if set(candidates) != expected:
        raise ValueError("Incomplete electorate candidate roster")
    for p in root.findall('./partyvotes/party'):
        pid = p.get('p_no')
        if pid in parties or pid not in meta['parties']:
            raise ValueError("Unknown/duplicate local party")
        parties[pid] = integer(p,'votes')
    if set(parties) != {pid for pid,p in meta['parties'].items() if p['registered']}:
        raise ValueError("Incomplete electorate party-vote roster")
    _validate_live_time(stamp, max(sum(candidates.values()),sum(parties.values())), now)
    counted = progress(root)
    final = root.get('final') == 'true' and official_count_complete(sum(candidates.values()), counted)
    counted['specialVotesComplete'] = final
    return dict(id=key, sourceUpdated=stamp.isoformat(), candidateVotes=candidates, partyVotes=parties,
        available=sum(candidates.values()) > 0, sourceFinal=root.get('final') == 'true', isFinal=final, **counted)

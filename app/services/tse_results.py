"""Brazil: the Tribunal Superior Eleitoral's (TSE) official unified result files (the "EA20" layout), parsed strictly.

What this reads (verified 2026-10-25 against the real 2026 files, see tests/fixtures/tse/):
    https://resultados.tse.jus.br/oficial/ele2026/<election code>/dados/<uf>/<uf>-c0001-e<election code, 6 digits>-u.json
with `br` for the national total, a lower-case state code for each of the 27 units, and `zz` for votes cast abroad. 6257 is the 2026 first round and 6258 the runoff
(from the official configuration, oficial/comum/config/ele-c.json -- see country_sources.py). The older "dados-simplificados ... -r.json" files with a top-level `cand` list are a
different, retired layout and are NOT read here.

Layout of one file (field names are TSE's own):
    header   ele (election code) t (round) f (environment: o = official) sup tpabr/cdabr (scope type and code) dg/hg (generation date/time, Brasilia time) idg (generation id)
             dt/ht (date/time of totalisation, empty until then) tf ("s" once totalisation is final) and ("f" when the count is finished) dv
    carg[]   one per office; the presidency is cd "1" -- agr[] (parties and coalitions) -> par[] (parties) -> cand[] (candidates):
             n ballot number, sqcand the candidate's stable id, nm/nmu registered and ballot names, vap votes counted, pvapn share of valid votes (decimal comma), e "s" when
             elected/advancing, st status text, vs[] running mate
    s        sections:   ts total, st totalised, snt not totalised, ...
    e        electorate: te registered, est registered in totalised sections, esnt registered in sections not yet totalised, c turnout (people who voted), a abstentions
    v        votes:      tv total, vvc valid, vb blank, tvn null (valid + blank + null = total), vnom nominal

Rules this module enforces, none of them optional:
  - identity first: the election code, round, environment, office and scope in the file must match what was asked for, or nothing in it is used (a 200 with plausible numbers
    from another round or a test environment is rejected);
  - counts are exact non-negative integers (never floats), percentages are decimal-comma Decimals; a missing or malformed required number raises, it never becomes zero;
  - every agr -> par -> cand is walked, so a file with no top-level `cand` is not "empty";
  - candidates are identified by (election, office, sqcand), never by name, rank or their position in an earlier round;
  - the stage of the count (not started / counting / totalised / final) comes from the file's own flags and section counts, not from a date or a share threshold.
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal, InvalidOperation
from zoneinfo import ZoneInfo

TSE_BASE = "https://resultados.tse.jus.br/oficial"
BRASILIA = ZoneInfo("America/Sao_Paulo")

UF_CODES: tuple[str, ...] = (
    "ac", "al", "ap", "am", "ba", "ce", "df", "es", "go", "ma", "mt", "ms", "mg", "pa", "pb", "pr", "pe", "pi", "rj", "rn", "rs", "ro", "rr", "sc", "sp", "se", "to",
)
OVERSEAS_CODE = "zz"
PRESIDENT_OFFICE = "1"

STAGES = ("not_started", "counting", "totalized", "final")


class TseError(ValueError):
    """Base class: a file that must not be used."""


class TseSchemaError(TseError):
    """A required field is missing or malformed."""


class TseIdentityError(TseError):
    """The file is valid but is not the election/round/office/scope that was requested (or is not the official environment)."""


@dataclass(frozen=True)
class TseExpectation:
    election_code: int
    round: int
    scope: str = "br"                    # "br", a lower-case state code, or "zz"
    office: str = PRESIDENT_OFFICE
    environment: str = "o"


def result_url(year: int, election_code: int, scope: str = "br", office: str = PRESIDENT_OFFICE) -> str:
    """The unified result file of one scope. `dados/<uf>/<uf>-c<office, 4 digits>-e<election, 6 digits>-u.json`."""
    scope = scope.lower()
    return f"{TSE_BASE}/ele{year}/{election_code}/dados/{scope}/{scope}-c{int(office):04d}-e{election_code:06d}-u.json"


# ---- strict scalars -------------------------------------------------------------------------------------------------------------------------------------------------
_INT_RE = re.compile(r"\d+")
_DECIMAL_COMMA_RE = re.compile(r"\d+(?:,\d+)?")


def parse_count(value, field: str) -> int:
    """An exact non-negative integer from a TSE string. Anything else (missing, empty, signed, decimal, thousands separators) is an error, not zero."""
    if isinstance(value, bool) or value is None:
        raise TseSchemaError(f"{field}: missing count")
    text = str(value).strip()
    if not _INT_RE.fullmatch(text):
        raise TseSchemaError(f"{field}: {value!r} is not a non-negative integer")
    return int(text)


def parse_percent(value, field: str) -> Decimal:
    """A decimal-comma percentage ("47,027772356" or "100") as an exact Decimal."""
    text = "" if value is None else str(value).strip()
    if not _DECIMAL_COMMA_RE.fullmatch(text):
        raise TseSchemaError(f"{field}: {value!r} is not a decimal-comma number")
    try:
        return Decimal(text.replace(",", "."))
    except InvalidOperation as exc:  # pragma: no cover - the regex already rules this out
        raise TseSchemaError(f"{field}: {value!r}") from exc


def parse_generated_at(date_text: str | None, time_text: str | None) -> datetime | None:
    """dd/mm/yyyy + hh:mm:ss in Brasilia time -> an aware datetime (UTC is derived from it, never assumed); None when TSE leaves them empty."""
    if not date_text or not time_text:
        return None
    try:
        return datetime.strptime(f"{date_text} {time_text}", "%d/%m/%Y %H:%M:%S").replace(tzinfo=BRASILIA)
    except ValueError as exc:
        raise TseSchemaError(f"bad timestamp {date_text!r} {time_text!r}") from exc


# ---- parsed shapes --------------------------------------------------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class TseCandidate:
    source_id: str                       # sqcand -- the identity
    ballot_number: str
    name: str                            # registered name (nm)
    ballot_name: str                     # nmu
    party: str                           # party abbreviation (sg)
    party_name: str
    coalition: str                       # the group's own name (agr.nm)
    running_mate: str
    votes: int
    share_valid: Decimal                 # share of valid votes, percent (pvapn)
    elected: bool                        # "e" == "s": elected / advancing, as TSE publishes it
    status: str                          # TSE's own status text ("Eleito", "2º turno", "Não eleito")


@dataclass(frozen=True)
class TseSections:
    total: int
    totalized: int
    not_totalized: int
    pct_totalized: Decimal


@dataclass(frozen=True)
class TseElectorate:
    registered: int
    registered_totalized: int            # registered voters in sections already totalised
    registered_not_totalized: int        # registered voters in sections NOT yet totalised -- the official inventory of who could still add votes
    turnout: int
    abstentions: int


@dataclass(frozen=True)
class TseVotes:
    total: int
    valid: int
    blank: int
    null: int
    nominal: int


@dataclass(frozen=True)
class TseResult:
    election_code: int
    round: int
    scope: str
    office: str
    generation_id: str
    generated_at: datetime | None        # TSE's own generation time (Brasilia, aware)
    totalized_at: datetime | None
    stage: str                           # one of STAGES
    totalization_final: bool             # tf == "s"
    count_finished: bool                 # and == "f"
    sections: TseSections
    electorate: TseElectorate
    votes: TseVotes
    candidates: tuple[TseCandidate, ...]
    content_hash: str                    # sha256 of the raw bytes: unchanged payloads add no new evidence


def _identity(data: dict, expected: TseExpectation) -> None:
    if str(data.get("ele", "")).strip() != str(expected.election_code):
        raise TseIdentityError(f"election {data.get('ele')!r} is not the requested {expected.election_code}")
    if str(data.get("t", "")).strip() != str(expected.round):
        raise TseIdentityError(f"round {data.get('t')!r} is not the requested {expected.round}")
    if str(data.get("f", "")).strip().lower() != expected.environment:
        raise TseIdentityError(f"environment {data.get('f')!r} is not the official one ({expected.environment!r})")
    scope = str(data.get("cdabr", "")).strip().lower()
    if scope != expected.scope.lower():
        raise TseIdentityError(f"scope {scope!r} is not the requested {expected.scope!r}")
    if str(data.get("sup", "n")).strip().lower() not in ("n", ""):
        raise TseIdentityError(f"sup={data.get('sup')!r}: not a plain results file")


def _office(data: dict, expected: TseExpectation) -> dict:
    offices = data.get("carg")
    if not isinstance(offices, list):
        raise TseSchemaError("carg is missing")
    for office in offices:
        if str(office.get("cd", "")).strip() == expected.office:
            return office
    raise TseIdentityError(f"office {expected.office} is not in this file (it has {[o.get('cd') for o in offices]})")


def _candidates(office: dict) -> tuple[TseCandidate, ...]:
    out: list[TseCandidate] = []
    seen: set[str] = set()
    groups = office.get("agr")
    if not isinstance(groups, list) or not groups:
        raise TseSchemaError("agr is missing or empty: no candidates")
    for group in groups:
        parties = group.get("par")
        if not isinstance(parties, list):
            raise TseSchemaError(f"group {group.get('n')!r} has no par")
        for party in parties:
            for cand in party.get("cand") or []:
                source_id = str(cand.get("sqcand", "")).strip()
                if not source_id:
                    raise TseSchemaError("candidate without sqcand")
                if source_id in seen:
                    raise TseSchemaError(f"candidate {source_id} listed twice")
                seen.add(source_id)
                mates = cand.get("vs") or []
                out.append(TseCandidate(
                    source_id=source_id,
                    ballot_number=str(cand.get("n", "")).strip(),
                    name=str(cand.get("nm", "")).strip(),
                    ballot_name=str(cand.get("nmu", "")).strip(),
                    party=str(party.get("sg", "")).strip(),
                    party_name=str(party.get("nm", "")).strip(),
                    coalition=str(group.get("nm", "")).strip(),
                    running_mate=str(mates[0].get("nmu") or mates[0].get("nm") or "").strip() if mates else "",
                    votes=parse_count(cand.get("vap"), f"candidate {source_id} vap"),
                    share_valid=parse_percent(cand.get("pvapn"), f"candidate {source_id} pvapn"),
                    elected=str(cand.get("e", "")).strip().lower() == "s",
                    status=str(cand.get("st", "")).strip(),
                ))
    if not out:
        raise TseSchemaError("no candidate in any group")
    return tuple(out)


def _stage(sections: TseSections, totalization_final: bool, count_finished: bool, votes: TseVotes) -> str:
    """not_started: nothing totalised and no votes. final: TSE says totalisation is final AND the count finished AND every section is in. totalized: TSE says totalisation is final
    but the count is not flagged finished. counting: anything in between. Never inferred from a date or from 99.9%."""
    if sections.totalized == 0 and votes.total == 0:
        return "not_started"
    if totalization_final and count_finished and sections.totalized >= sections.total > 0:
        return "final"
    if totalization_final:
        return "totalized"
    return "counting"


def parse_unified(raw: bytes | str | dict, expected: TseExpectation) -> TseResult:
    """One unified result file -> a validated TseResult, or TseError. `raw` is the response body (bytes are hashed as received)."""
    import json

    if isinstance(raw, dict):
        data, digest = raw, hashlib.sha256(json.dumps(raw, sort_keys=True).encode("utf-8")).hexdigest()
    else:
        body = raw if isinstance(raw, bytes) else raw.encode("utf-8")
        digest = hashlib.sha256(body).hexdigest()
        try:
            data = json.loads(body.decode("utf-8-sig"))
        except ValueError as exc:
            raise TseSchemaError(f"not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise TseSchemaError("top level is not an object")
    _identity(data, expected)
    office = _office(data, expected)
    s, e, v = data.get("s"), data.get("e"), data.get("v")
    if not all(isinstance(block, dict) for block in (s, e, v)):
        raise TseSchemaError("s/e/v statistics blocks are missing")
    sections = TseSections(
        total=parse_count(s.get("ts"), "s.ts"), totalized=parse_count(s.get("st"), "s.st"), not_totalized=parse_count(s.get("snt"), "s.snt"),
        pct_totalized=parse_percent(s.get("pstn", s.get("pst")), "s.pst"),
    )
    electorate = TseElectorate(
        registered=parse_count(e.get("te"), "e.te"), registered_totalized=parse_count(e.get("est"), "e.est"), registered_not_totalized=parse_count(e.get("esnt"), "e.esnt"),
        turnout=parse_count(e.get("c"), "e.c"), abstentions=parse_count(e.get("a"), "e.a"),
    )
    votes = TseVotes(
        total=parse_count(v.get("tv"), "v.tv"), valid=parse_count(v.get("vvc"), "v.vvc"), blank=parse_count(v.get("vb"), "v.vb"), null=parse_count(v.get("tvn"), "v.tvn"),
        nominal=parse_count(v.get("vnom"), "v.vnom"),
    )
    candidates = _candidates(office)
    # Internal consistency: the parts must add up to the whole, or the file is not trusted.
    if votes.valid + votes.blank + votes.null != votes.total:
        raise TseSchemaError(f"valid {votes.valid} + blank {votes.blank} + null {votes.null} != total {votes.total}")
    if sum(c.votes for c in candidates) != votes.nominal:
        raise TseSchemaError(f"candidate votes {sum(c.votes for c in candidates)} != nominal {votes.nominal}")
    if sections.totalized + sections.not_totalized > sections.total:
        raise TseSchemaError("totalised + not totalised sections exceed the total")
    totalization_final = str(data.get("tf", "")).strip().lower() == "s"
    count_finished = str(data.get("and", "")).strip().lower() == "f"
    return TseResult(
        election_code=expected.election_code, round=expected.round, scope=expected.scope.lower(), office=expected.office,
        generation_id=str(data.get("idg", "")).strip(), generated_at=parse_generated_at(data.get("dg"), data.get("hg")),
        totalized_at=parse_generated_at(data.get("dt"), data.get("ht")), stage=_stage(sections, totalization_final, count_finished, votes),
        totalization_final=totalization_final, count_finished=count_finished, sections=sections, electorate=electorate, votes=votes, candidates=candidates, content_hash=digest,
    )

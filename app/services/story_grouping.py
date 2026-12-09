"""Which headlines report the same story, and which one of them to show.

The ticker shows one headline per story: several publishers writing up one event
("Eisenkot forms a government") count once. No headline is rewritten or composed
here -- the one shown is a publisher's own, the report in the group that says the
most of what the others say, preferring what has happened over what might, and a
statement over a question or explainer.

Two headlines are one story when any of these holds:
  * most of the shorter one's telling words are in the other;
  * both are about putting a government together, in the same country;
  * they name the same person and the same kind of event (a win, a retirement,
    a resignation, a death, a hearing, an appointment, a meeting);
  * they name the same two people and share another telling word.
Words every headline of a country carries (its name, "government", "election")
tell stories apart badly and count for little or nothing.
"""
from __future__ import annotations

import math
import re
import unicodedata
from datetime import timedelta

from app.services.news_sources import ALIASES, ELSEWHERE

# Aliases that are people, not places: they do identify a story.
_PEOPLE = {"Milei", "Lula", "Bukele", "Macron", "Le Pen", "Orbán", "Orban", "Netanyahu", "Meloni", "Tokayev", "Ruto", "Sheinbaum", "Tusk", "Putin",
           "Vučić", "Vucic", "Fico", "Sánchez", "Merz", "Trump", "Eisenkot", "Albanese", "Burnham"}

_STOP = set("""
a an and are as at be been being before but by can could did do does for from had has have he her his how in into is it its may might more most new
next no not now of off on one only or our out over own say says said she should so some than that the their them then there these they this those to
too two under until up upon us was we were what when where which while who whom why will with would year years after about again against all also
amid among any because between both during each few first following here just latest like make makes much other others per same still such through
very via vows urges calls call plans plan amp set sets get gets back backs take takes seen see sees key points
""".split())

# Titles, institutions and everyday political words: shared by unrelated stories, so never a "name" and of little weight.
_GENERIC = set("""
government govt govern minister ministry ministers president presidential prime pm mp mps party parties election elections electoral elect vote votes
voter voters voting parliament parliamentary senate senator house congress assembly court supreme white national state states leader leaders lawmakers
cabinet coalition opposition policy law bill political politics democratic democrats democrat republican republicans labour liberal conservative
mayor governor ambassador council committee commission week today days day month public country countries europe european eu un nato west east north
south central africa asia america january february march april june july august september october november december monday tuesday wednesday thursday
friday saturday sunday far right left wing
""".split())

_PARTICLES = {"le", "la", "de", "da", "van", "von", "der", "bin", "al"}
_PLACES = {"gaza", "west", "bank", "channel", "baltic", "balkans", "europe", "africa", "asia", "pacific", "sahara"}

# Different words for the same thing.
_SYNONYMS = {
    "govt": "govern", "government": "govern", "governing": "govern", "governments": "govern", "kills": "kill", "killed": "kill", "killing": "kill",
    "retires": "retire", "retiring": "retire", "retirement": "retire", "envoy": "ambassador", "envoys": "ambassador", "deploy": "send",
    "deploys": "send", "chief": "commander", "wins": "win", "won": "win", "winner": "win", "victory": "win", "reelected": "win",
    "meets": "meet", "meeting": "meet", "met": "meet", "talks": "talk", "troops": "force", "troop": "force",
}

# Putting a government together: one running story in a country, however it is worded.
_FORMATION = re.compile(
    r"\bform(?:s|ed|ing)?\b[^.:;]{0,40}\b(?:government|govt|coalition|cabinet)\b|"
    r"\b(?:government|coalition)[- ](?:formation|talks|negotiations|deal|bid|government)\b|"
    r"\btalks to form\b|\bnew (?:govt|government) without\b|\bannounces new government\b|"
    r"\b(?:replace|oust|unseat)s? (?:netanyahu|(?:the )?(?:prime minister|pm))\b", re.I)
_BECOMING_LEADER = re.compile(r"\b(?:next (?:prime minister|pm)|to become [^.:;]{0,30}(?:prime minister|pm)\b|rule\b|coalition\b)", re.I)

# Kinds of event. Two reports of one, naming the same person, are the same story.
_EVENTS = {
    "win": r"\b(?:wins?|won) (?:re-?election|(?:a |the )?(?:presidential )?(?:election|presidency|term)\b)|\b(?:wins?|won|secures?) (?:a )?(?:second|third|fourth|fifth) term|"
           r"\bdeclared (?:the )?winner\b|\bre-?elected\b|president-elect|\b(?:second|third|fourth|fifth) (?:presidential )?term\b|\bconcede",
    "exit": r"\bretir\w+|\bnot (?:to )?(?:seek|run for|stand for) (?:re-?election|another term)|\bstep(?:s|ping)? down\b",
    "resign": r"\bresign\w*|\bquits?\b",
    "death": r"\bdies\b|\bdied\b|\bdead\b|\bkill\w*",
    "hearing": r"\bhearing\b|\bgrilling\b|\btestif\w+",
    "appointment": r"\bappoint\w+|\bnamed (?:as )?\b|\bnew [^.:;]{0,40}(?:secretary|minister|spokes\w+|chief)\b",
    "meeting": r"\bmeets?\b|\bmeeting\b|\breunion\b|\balliances?\b",
    "ruling": r"\bacquit\w*|\bconvict\w*|\bsentence[ds]?\b|\bjail\w*|\bupholds?\b",
}
_EVENT_PATTERNS = {name: re.compile(pattern, re.I) for name, pattern in _EVENTS.items()}

_QUESTION = re.compile(r"\?|^(?:what|why|how|who|can|could|is|will|has|are|where|when)\b|\bwhat (?:we|you) |\bexplain|\bkey points\b|\bfact check\b|\bthe latest$|^context\b", re.I)
_PENDING = re.compile(r"\b(?:seek(?:s|ing)?|bid(?:s|ding)?|rac(?:e|es|ing) to|faces?|near(?:s|ing)?|poised|verge|could|may|might|deadline|ahead of|eve|hopes?|ready to|discuss\w*|threaten\w*|ultimatum)\b", re.I)

_TOKEN = re.compile(r"[^\W_]+(?:['’][^\W\d_]+)?")


def _fold(word: str) -> str:
    return "".join(c for c in unicodedata.normalize("NFKD", word.lower()) if not unicodedata.combining(c))


def _stem(word: str) -> str:
    if word in _SYNONYMS:
        return _SYNONYMS[word]
    for suffix, keep in (("ies", "y"), ("ing", ""), ("ed", ""), ("es", "e"), ("s", "")):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)] + keep
            break
    return _SYNONYMS.get(word, word)


_PLACE_WORDS = {_fold(part) for names in list(ALIASES.values()) + [ELSEWHERE] for name in names if name not in _PEOPLE
                for part in re.findall(r"[^\W_]+", name)} | _PLACES


def _tokens(headline: str) -> list[str]:
    out = []
    for raw in _TOKEN.findall(headline.replace("-", " ")):
        out.append(re.sub(r"['’](?:s|S)$", "", raw))
    return out


def _name_runs(headline: str, lower_seen: set[str]) -> list[list[str]]:
    """The runs of capitalised words that are never seen in small letters in any headline held: people and other proper names."""
    runs: list[list[str]] = []
    end = None
    for match in _TOKEN.finditer(headline):
        token = re.sub(r"['’](?:s|S)$", "", match.group(0))
        folded = _fold(token)
        named = token[:1].isupper() and not token.isupper() and (folded in _PARTICLES or (
            len(token) > 2 and folded not in lower_seen and folded not in _STOP and folded not in _GENERIC and folded not in _PLACE_WORDS))
        if not named:
            end = None
            continue
        if end is not None and headline[end:match.start()] == " ":
            runs[-1].append(folded)
        else:
            runs.append([folded])
        end = None if match.group(0) != token else match.end()          # "Pen's Meloni" is two names
    return [run for run in runs if run[-1] not in _PARTICLES]


def _title_case(headline: str) -> bool:
    """Every Word Capitalised, as some publishers write: capitals then say nothing about what is a name."""
    long = [t for t in _tokens(headline) if len(t) > 3 and t[:1].isalpha()]
    return len(long) >= 4 and sum(t[:1].isupper() for t in long) / len(long) > 0.7


_TERM = re.compile(r"(?:second|third|fourth|fifth) (?:presidential )?term", re.I)


class _Story:
    __slots__ = ("row", "text", "words", "names", "maybe_names", "events", "formation", "leader_talk", "term")

    def __init__(self, row, lower_seen: set[str], known_names: set[str]):
        self.row = row
        self.text = row.headline
        tokens = _tokens(self.text)
        country = {_fold(part) for name in ALIASES.get(getattr(row, "country", ""), ()) if name not in _PEOPLE for part in re.findall(r"[^\W_]+", name)}
        if _title_case(self.text):
            self.names = {_fold(t) for t in tokens} & known_names                  # only names an ordinary headline also uses
            # Any word never seen in small letters may be a name: enough to match two reports of one event, no more.
            self.maybe_names = {part for run in _name_runs(self.text, lower_seen) for part in run if part not in _PARTICLES}
            first_names = set()
        else:
            runs = _name_runs(self.text, lower_seen)
            self.names = {run[-1] for run in runs}                                  # a person is their last name
            self.maybe_names = self.names
            first_names = {part for run in runs for part in run[:-1]} - self.names
        self.term = bool(_TERM.search(self.text))
        self.words = {_stem(_fold(t)) for t in tokens if _fold(t) not in _STOP and _fold(t) not in country and _fold(t) not in first_names
                      and (len(t) > 2 or t.isdigit() or t.isupper())}
        self.events = {name for name, pattern in _EVENT_PATTERNS.items() if pattern.search(self.text)}
        self.formation = bool(_FORMATION.search(self.text))
        self.leader_talk = bool(_BECOMING_LEADER.search(self.text))


def _telling(words: set[str]) -> int:
    return sum(1 for w in words if w not in _GENERIC and w not in _PLACE_WORDS and w != "govern")


def _same(a: _Story, b: _Story, weight) -> bool:
    if getattr(a.row, "source_url", None) and a.row.source_url == getattr(b.row, "source_url", None):
        return True
    shared = a.words & b.words
    if a.words and a.words == b.words:
        return True
    if _telling(shared) >= 3:
        smaller = min(sum(map(weight, a.words)), sum(map(weight, b.words)))
        if smaller and sum(map(weight, shared)) / smaller >= 0.5:
            return True
    same_country = getattr(a.row, "country", None) == getattr(b.row, "country", None)
    names = a.names & b.names
    if same_country and (a.formation and (b.formation or (names and b.leader_talk)) or b.formation and names and a.leader_talk):
        return True
    if a.events & b.events and a.maybe_names & b.maybe_names:
        return True
    if same_country and a.term and b.term and not (a.names and b.names):       # "President wins third term", unnamed
        return True
    return len(names) >= 2 and _telling(shared - names) >= 1       # two people alone may be in two different stories


def _weights(stories):
    counts: dict[str, int] = {}
    for story in stories:
        for word in story.words:
            counts[word] = counts.get(word, 0) + 1
    total = len(stories) + 1

    def weight(word):
        value = math.log(1 + total / counts.get(word, 1))
        return value * 0.3 if word in _GENERIC or word in _PLACE_WORDS or word == "govern" else value

    return weight


def _moment(row):
    return getattr(row, "moment", None) or getattr(row, "published_at", None)


def _best(group: list[_Story], weight) -> _Story:
    """The one headline that speaks for the group."""
    if len(group) == 1:
        return group[0]
    newest = max(story.row.published_at for story in group)
    recent = [story for story in group if newest - story.row.published_at <= timedelta(days=1)]
    outcome_known = any(story.events and not _PENDING.search(story.text) and not _QUESTION.search(story.text) for story in recent)

    def score(story: _Story):
        covered = sum(sum(map(weight, story.words & other.words)) for other in group if other is not story)
        value = covered / math.sqrt(max(len(story.words), 4))
        if _QUESTION.search(story.text):
            value *= 0.35
        if _PENDING.search(story.text):
            value *= 0.6
        if outcome_known and not story.events:
            value *= 0.6
        return value

    return max(recent, key=score)          # `recent` is in newest-first order, so a tie goes to the newest


def _read(rows, lower_seen: set[str], vocabulary: list | None = None) -> list[_Story]:
    known = {run[-1] for row in list(rows) + (vocabulary or []) if not _title_case(row.headline) for run in _name_runs(row.headline, lower_seen)}
    return [_Story(row, lower_seen, known) for row in rows]


def _grouped(stories: list[_Story], weight) -> list[list[_Story]]:
    """The reports of each story, newest first, the stories in the order of their newest report."""
    groups: list[list[_Story]] = []
    for story in stories:
        matches = [group for group in groups if any(_same(story, other, weight) for other in group)]
        if not matches:
            groups.append([story])
            continue
        home = matches[0]
        home.append(story)
        for extra in matches[1:]:          # this report joins two groups into one
            home.extend(extra)
            groups.remove(extra)
    order = {id(story): index for index, story in enumerate(stories)}
    return [sorted(group, key=lambda s: order[id(s)]) for group in groups]


# The same headlines are asked about by every open page, so each answer is kept (as positions in the list asked about).
_answers: dict[tuple, list[int]] = {}
_ANSWERS_KEPT = 300


def one_per_story(rows: list, vocabulary: list | None = None, preferred=None) -> list:
    """`rows` (newest first) with each story told once: for every group of reports, the one headline that stands for it,
    in the order of the group's newest report. `vocabulary` is any wider set of headlines, used only to tell names from
    ordinary words. `preferred(row)` marks the reports to choose from where a story has any (those still current)."""
    rows = list(rows)
    liked = tuple(bool(preferred(row)) for row in rows) if preferred else ()
    key = (tuple((row.headline, getattr(row, "country", None), getattr(row, "source_url", None), row.published_at) for row in rows),
           liked, len(vocabulary or ()))
    chosen = _answers.get(key)
    if chosen is None:
        lower_seen = {_fold(token) for row in list(vocabulary or []) + rows for token in _tokens(row.headline) if token[:1].islower()}
        stories = _read(rows, lower_seen, vocabulary)
        weight = _weights(stories)
        position = {id(story): index for index, story in enumerate(stories)}
        chosen = []
        for group in _grouped(stories, weight):
            current = [story for story in group if liked and liked[position[id(story)]]]
            chosen.append(position[id(_best(current or group, weight))])
        if len(_answers) >= _ANSWERS_KEPT:
            _answers.clear()
        _answers[key] = chosen
    return [rows[index] for index in chosen]

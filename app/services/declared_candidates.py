"""Who has declared for an upcoming election, read from English Wikipedia (owner, 2026-12-08: every declared candidate is listed, no official ballot needed).

Only people an article puts under a "Declared" / "Announced" (or, once a party has chosen, "Nominee") heading are listed. Potential, interested,
filed-paperwork-only, declined and withdrawn people are not. A name is shown as the article writes it; a party is what the article says (the parentheses after
the name, else the party heading above the list). Nothing here downloads a picture or writes to the database: see declared_candidates_us / _world.

Articles are fetched through wikipedia_revisions._get (serialised, spaced, honours maxlag and Retry-After) under a generic client name.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

import requests

from app.services import wikipedia_revisions

USER_AGENT = "election-map-builder/1.0"
BATCH = 20                      # whole articles are large; a smaller batch than the revision check's keeps each answer complete

HEADING = re.compile(r"^(={2,6})\s*(.+?)\s*\1\s*$", re.M)
DECLARED = re.compile(r"^(declared|announced|confirmed)( candidates?| presidential candidates?)?$|^candidates? declared$|^(presumptive )?(party )?nominees?$", re.I)
# Once the ballot is set, an article may drop the "Declared" heading for a plain "Candidates" list that says so in its first line
# ("Nine candidates made the final ballot:", 2027 Kyrgyz presidential election). Without that sentence a plain list is not read.
BALLOT_LIST = re.compile(r"^(registered )?candidates$", re.I)
FINAL_BALLOT = re.compile(r"\b(made|are on|will be on|qualified for|appear(ed|ing)? on) the (final )?ballot\b|\bfinal ballot\b", re.I)
NOT_RUNNING = re.compile(r"speculat|potential|possible|prospective|declin|withdr|dropped out|eliminat|ineligib|pending|filed|filing|explor|interest|disqualif|"
                         r"endorse|poll|results?\b|deceased|suspended|rejected|barred|previous|vice.?president|running mate|see also", re.I)
PARTY_BULLET = re.compile(r"\b(party|movement|alliance|front|coalition|union|congress|league|rally)\b", re.I)
LINK = re.compile(r"\[\[([^\[\]|]*)(?:\|((?:[^\[\]]|\[[^\[\]]*\])*))?\]\]")
SUFFIX = re.compile(r"^\s*,?\s*(Jr\.?|Sr\.?|II|III|IV)(?=$|[\s,;:(])")
NOBODY = {"none", "tbd", "tba", "vacant", "to be announced", "to be determined", "unknown", "others"}


class WikipediaUnavailable(RuntimeError):
    """The articles could not all be read. Nothing is changed on a failed read: it is never evidence that somebody left a race."""


@dataclass(frozen=True)
class Person:
    name: str
    article: str | None             # the person's own article, when the list links one
    paren: str | None               # what stands in parentheses after the name (usually the party)
    headings: tuple[str, ...]       # the headings above the list, outermost first
    group: str | None = None        # the party bullet the person is listed under
    note: str = ""


# ---------- fetching ----------

def _generic_get(url, *, params, headers, timeout):
    return requests.get(url, params=params, headers={"User-Agent": USER_AGENT}, timeout=timeout)


def fetch_articles(titles: Iterable[str], *, get=_generic_get) -> dict[str, tuple[str, str] | None]:
    """{asked title: (title of the page that answered, wikitext)} -- None for a page that does not exist. Raises when any page could not be read."""
    wanted = list(dict.fromkeys(titles))
    out: dict[str, tuple[str, str] | None] = {}
    for start in range(0, len(wanted), BATCH):
        chunk = wanted[start:start + BATCH]
        params = {"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "redirects": 1, "titles": "|".join(chunk)}
        moved, pages, extra = {}, {}, {}
        for _ in range(BATCH + 1):                                   # a large batch is answered in parts
            try:
                data = wikipedia_revisions._get({**params, **extra}, get=get)
            except wikipedia_revisions.RevisionCheckError as exc:
                raise WikipediaUnavailable(str(exc)) from exc
            query = data.get("query", {})
            moved.update({item["from"]: item["to"] for item in query.get("normalized", []) + query.get("redirects", [])})
            for page in query.get("pages", []):
                held = pages.setdefault(page["title"], page)
                if page.get("revisions"):
                    held["revisions"] = page["revisions"]
            extra = data.get("continue") or {}
            if not extra:
                break
        for title in chunk:
            target = title
            for _ in range(3):
                target = moved.get(target, target)
            page = pages.get(target)
            if page is None or page.get("missing") or page.get("invalid"):
                out[title] = None
                continue
            try:
                out[title] = (target, page["revisions"][0]["slots"]["main"]["content"])
            except (KeyError, IndexError) as exc:
                raise WikipediaUnavailable(f"{title}: no text in the answer") from exc
    return out


# ---------- wikitext ----------

def drop_templates(text: str, names: str | None = None) -> str:
    """Removes {{templates}}, nested ones included -- every template, or only those whose name matches `names`. An unclosed one is cut to the end."""
    out, i = [], 0
    wanted = re.compile(rf"\{{\{{\s*(?:{names})\s*(?=[|}}])", re.I) if names else None
    while True:
        start = text.find("{{", i)
        if start < 0:
            return "".join(out) + text[i:]
        if wanted and not wanted.match(text, start):
            out.append(text[i:start + 2])
            i = start + 2
            continue
        out.append(text[i:start])
        depth, j = 0, start
        while j < len(text):
            pair = text[j:j + 2]
            if pair == "{{":
                depth, j = depth + 1, j + 2
            elif pair == "}}":
                depth, j = depth - 1, j + 2
                if not depth:
                    break
            else:
                j += 1
        i = j


def clean(text: str) -> str:
    text = re.sub(r"<!--.*?-->", "", text, flags=re.S)
    text = re.sub(r"<ref[^>]*/>", "", text)
    text = re.sub(r"<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"<gallery[^>]*>.*?</gallery>", "", text, flags=re.S | re.I)
    return drop_templates(text, r"efn|sfn|refn|cite [a-z]+|excerpt")


def plain(text: str) -> str:
    text = LINK.sub(lambda m: m.group(2) or m.group(1), drop_templates(text))
    text = re.sub(r"\[https?://\S*\s*([^\]]*)\]", r"\1", text)
    return re.sub(r"\s+", " ", re.sub(r"'{2,}|<[^>]+>|&nbsp;", " ", text)).strip()


def sections(text: str) -> list[tuple[int, str, tuple[str, ...], str]]:
    """(level, title, headings above and including it, own text up to the next heading) for every section."""
    found, stack, out = list(HEADING.finditer(text)), [], []
    for i, m in enumerate(found):
        level, title = len(m.group(1)), plain(m.group(2))
        while stack and stack[-1][0] >= level:
            stack.pop()
        stack.append((level, title))
        body = text[m.end():found[i + 1].start() if i + 1 < len(found) else len(text)]
        out.append((level, title, tuple(t for _l, t in stack), body))
    return out


def _unwrap(line: str) -> str:
    """The templates that carry a name become the name; every other template goes."""
    line = re.sub(r"\{\{\s*(?:ill|interlanguage link)\s*\|([^{}]*)\}\}", lambda m: "[[" + _ill_name(m.group(1)) + "]]", line, flags=re.I)
    line = re.sub(r"\{\{\s*sortname\s*\|([^|{}]*)\|([^|{}]*)[^{}]*\}\}", lambda m: f"[[{m.group(1).strip()} {m.group(2).strip()}]]", line, flags=re.I)
    line = re.sub(r"\{\{\s*(?:nowrap|nobr)\s*\|((?:[^{}]|\{\{[^{}]*\}\})*)\}\}", r"\1", line, flags=re.I)
    return drop_templates(line)


def _ill_name(args: str) -> str:
    parts = args.split("|")
    shown = next((p.split("=", 1)[1] for p in parts if re.match(r"\s*lt\s*=", p) and p.split("=", 1)[1].strip()), None)
    return plain(shown or parts[0]).strip()


def _valid(name: str) -> bool:
    return (2 < len(name) <= 60 and len(name.split()) <= 7 and not re.search(r"\d|[{}\[\]|=<>]", name)
            and name.casefold().strip(" .") not in NOBODY and (name[0].isupper() or not name[0].isascii()))


def person_of(line: str) -> tuple[str, str | None, str | None, str] | None:
    """(name, own article, parentheses, rest of the line) of one list entry; None when it does not name a person."""
    if re.search(r"<s>|<strike>|\{\{\s*(?:s|strikethrough)\s*\|", line, re.I):
        return None
    line = _unwrap(line.lstrip("*#: ").strip())
    line = re.sub(r"\[\[\s*(?:File|Image):(?:[^\[\]]|\[\[[^\[\]]*\]\])*\]\]", "", line, flags=re.I)
    line = re.sub(r"'{2,}", "", re.sub(r"<span[^>]*display:\s*none[^>]*>.*?</span>", "", line, flags=re.I | re.S)).strip()
    line = re.sub(r"</?(?:span|small|big|sup|sub|abbr)[^>]*>", "", line).strip()
    article = None
    m = LINK.match(line)
    if m:
        target = m.group(1).strip().lstrip(":")
        name = re.sub(r"\s*\([^)]*\)$", "", (m.group(2) or target).strip())
        article = target if target and "#" not in target else None
        rest = line[m.end():]
    else:
        cut = re.search(r",|\(|;|:|\s[–—-]\s|[–—]|<|\[https?:", line)
        name, rest = (line[:cut.start()], line[cut.start():]) if cut else (line, "")
        name = LINK.sub(lambda x: x.group(2) or x.group(1), name)
    suffix = SUFFIX.match(rest)
    if suffix:
        name, rest = f"{name.strip()} {suffix.group(1)}", rest[suffix.end():]
    name = re.sub(r"\s+", " ", plain(name)).strip(" .,'") + ("." if re.search(r"\b(?:Jr|Sr)\.\s*$", plain(name)) else "")
    if not _valid(name):
        return None
    paren, opened = None, re.match(r"\s*\(((?:[^()]|\([^()]*\))*)\)", rest)
    if opened:
        inside = plain(opened.group(1))
        if inside and not re.search(r"\d{4}|\bage\b|born|\bformer", inside, re.I):
            paren = inside
        rest = rest[opened.end():]
    note = re.sub(r"\s*\.$", "", plain(rest).lstrip(",;:–— -").strip())
    return name, article, paren, note[:200]


def _list_entries(body: str) -> list[tuple[str, str | None]]:
    """(line, party bullet it stands under) for each person-level entry of a bulleted list. Bullets inside tables are not a list of candidates."""
    lines = re.sub(r"^\s*\{\|.*?^\s*\|\}", "", body, flags=re.M | re.S).splitlines()
    out, group = [], None
    for i, line in enumerate(lines):
        if line.startswith("**") and not line.startswith("***"):
            if group:
                out.append((line, group))
            continue
        if not line.startswith("*") or line.startswith("**"):
            continue
        group = None
        parent = i + 1 < len(lines) and lines[i + 1].startswith("**")
        head = plain(_unwrap(line.lstrip("* ")))
        if parent and (PARTY_BULLET.search(head) or re.match(r"^\*\s*'''.+'''\s*:?\s*$", line)):
            group = re.sub(r"\s*\([A-Z0-9/ -]+\)\s*:?$|\s*:$", "", head).strip()
            continue
        out.append((line, None))
    return out


def _table_entries(body: str) -> list[str]:
    """The names a candidate table sets in bold."""
    found = []
    for table in re.findall(r"^\s*\{\|.*?^\s*\|\}", body, re.M | re.S):
        for m in re.finditer(r"'''\s*(\[\[[^\]]+\]\])\s*'''|(\[\[[^\]|]+\|\s*'''[^\]]+'''\s*\]\])|(\{\{\s*sortname\s*\|[^{}]+\}\})", table, re.I):
            found.append(next(g for g in m.groups() if g))
    return found


def declared_people(text: str, *, under: str | None = None) -> list[Person]:
    """Everybody the article lists as declared. `under` limits it to sections below a heading matching that pattern (e.g. the presidential part of a
    general-election article)."""
    found = sections(clean(text))
    people: dict[tuple[str, tuple[str, ...]], Person] = {}

    def add(entry: str, headings: tuple[str, ...], group: str | None = None) -> bool:
        parsed = person_of(entry)
        if not parsed:
            return False
        name, article, paren, note = parsed
        above = tuple(h for h in headings if not DECLARED.match(h))
        people.setdefault((name.casefold(), above), Person(name, article, paren, above, group, note))
        return True

    def read(body: str, headings: tuple[str, ...], tables: bool) -> int:
        entries = _list_entries(body)
        count = sum(add(line, headings, group) for line, group in entries)
        if not count and tables:
            count = sum(add(cell, headings) for cell in _table_entries(body))
        return count

    for index, (level, title, headings, body) in enumerate(found):
        final_ballot = BALLOT_LIST.match(title) and FINAL_BALLOT.search(re.split(r"^\s*(?:\*|\{\|)", body, maxsplit=1, flags=re.M)[0])
        if not (DECLARED.match(title) or final_ballot) or any(NOT_RUNNING.search(h) for h in headings):
            continue
        if under and not any(re.search(under, h, re.I) for h in headings):
            continue
        if read(body, headings, True):
            continue
        for deeper_level, deeper_title, deeper_headings, deeper_body in found[index + 1:]:       # a list split under one sub-heading per party
            if deeper_level <= level:
                break
            if any(NOT_RUNNING.search(h) for h in deeper_headings[len(headings):]) or DECLARED.match(deeper_title):
                continue
            read(deeper_body, deeper_headings, False)
    return list(people.values())

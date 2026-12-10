"""Which parties formed the government after each parliamentary election, and the daily check that finds out.

Once a government has formed, the party lists drop LARGEST PARTY / MAJORITY / MINORITY and say GOVERNMENT or OPPOSITION instead
(static/js/result_presentation.js). "Government" means the parties holding cabinet posts; a party that only supports it from outside is opposition.

Two places hold the answer:
  * ingestion/government_formations.json -- governments checked by hand, each with its sources, and the elections still waiting for one.
  * data/government_status.json -- what the running check has found since (it belongs to the server, like everything in data/).

The check (government_formation_updater.py runs `check_pass` every hour): from the day after an election, each waiting one is looked up once every
24 hours until a government is found, then never again. The lookup is Wikipedia's cabinet pages that name that election. It publishes only when it is
sure: the cabinet is dated after the election, every party in it matches a party on the map, and a second look a day later says the same. Anything it
cannot read completely is noted under "review" in the status file and nothing is shown -- a half-read coalition would call a governing party opposition.
It cannot confirm a government that simply carries on after an election (it goes to "review"), nor Switzerland's, whose council is re-elected rather
than formed: those rows are written by hand.
"""
from __future__ import annotations

import json
import logging
import re
import unicodedata
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

from app.db import DATA_DIR
from app.services import declared_candidates, wikipedia_revisions
from ingestion.atomic_write import atomic_write_json

logger = logging.getLogger(__name__)

ROOT = Path(__file__).resolve().parents[2]
REGISTRY_PATH = ROOT / "ingestion" / "government_formations.json"
STATUS_PATH = DATA_DIR / "government_status.json"
PARTY_FILE_DIRS = (ROOT / "app" / "static" / "data", ROOT / "ingestion")
RECHECK = timedelta(hours=24)


def _read(path: Path) -> dict:
    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    except ValueError:
        logger.exception("%s could not be read", path)
        return {}


def load_registry(path: Path | None = None) -> dict:
    return _read(path or REGISTRY_PATH)


def load_status(path: Path | None = None) -> dict:
    status = _read(path or STATUS_PATH)
    for part in ("checks", "pending", "formed", "review"):
        status.setdefault(part, {})
    return status


def election_date(key: str) -> date:
    """The date inside a key: "HUN:2026-04-12", "DEU:2026-09-20:DE3"."""
    return date.fromisoformat(key.split(":")[1])


def overview(registry: dict, status: dict) -> dict:
    """{election key: {formedOn, government, opposition}} for every election whose government has formed."""
    out = {}
    for key, found in status.get("formed", {}).items():
        out[key] = {"formedOn": found["formedOn"], "government": found["government"], "opposition": []}
    for row in registry.get("elections", []):
        if row.get("formedOn"):                              # a hand-checked row wins over what the check found
            out[row["key"]] = {"formedOn": row["formedOn"], "government": row["government"], "opposition": row.get("opposition", [])}
    return out


# ---------- which parties the map knows ----------

def normalise(name: str) -> str:
    text = unicodedata.normalize("NFKD", name)
    text = "".join(c for c in text if not unicodedata.combining(c)).casefold()
    text = re.sub(r"\([^()]*\)", " ", text).replace("'", "").replace("’", "")
    text = " ".join(re.sub(r"[^\w]+", " ", text).split())
    return text.removeprefix("the ")


def party_aliases(row: dict) -> dict[str, set[str]]:
    """{the label the map shows: every name Wikipedia might use for that party}."""
    names: dict[str, set[str]] = {}

    def add(label: str, *others) -> None:
        names.setdefault(label, set()).update(n for n in (normalise(x) for x in (label, *others) if x) if n)

    source = row.get("partiesFrom")
    if source:
        data = next((found for found in (_read(folder / source) for folder in PARTY_FILE_DIRS) if found), {})
        listed = data.get("parties", [])
        if isinstance(listed, list):                             # [{abbr, name, target}]
            for party in listed:
                label = party.get("abbr") or party.get("name")
                if label:
                    add(label, party.get("name"), party.get("target"))
        for key in ("parties", "partyNames"):                    # {label: {name}}
            if isinstance(data.get(key), dict):
                for label, party in data[key].items():
                    add(label, party.get("name"))
    for label, others in row.get("parties", {}).items():
        if not source or label in names:
            add(label, *others)
    return names


# ---------- reading a cabinet page ----------

LINK_RE = re.compile(r"\[\[([^\[\]|]*)(?:\|([^\[\]]*))?\]\]")
SUPPORT_RE = re.compile(r"confidence[ -]and[ -]supply|supply and confidence|supported by|support(?:ed)? from|with (?:the )?support|outside support|external support", re.I)
LIST_TEMPLATES = {"ubl", "ubil", "ublist", "unbulleted list", "plainlist", "plain list", "flatlist", "flat list", "hlist", "bulleted list", "collapsible list"}
WRAPPERS = {"nowrap", "nobr", "small", "nobold", "unbold", "unbolded", "white", "avoid wrap"}
DROPPED = ("color", "colour", "party color", "party colour", "legend inline", "composition bar", "spaces", "flagicon", "increase", "decrease", "steady", "break", "clear")


def infobox(wikitext: str) -> dict[str, str] | None:
    """The fields of the page's cabinet infobox, or None."""
    text = re.sub(r"<!--.*?-->", "", wikitext, flags=re.S)
    text = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", text, flags=re.S)
    start = re.search(r"\{\{\s*Infobox[ _]+government[ _]+cabinet\b", text, re.I)
    if not start:
        return None
    fields, current, depth, i = [], [], 0, start.start()
    while i < len(text):
        pair = text[i:i + 2]
        if pair in ("{{", "[["):
            depth += 1
            if depth > 1:
                current.append(pair)
            i += 2
        elif pair in ("}}", "]]"):
            depth -= 1
            if depth == 0:
                break
            current.append(pair)
            i += 2
        elif text[i] == "|" and depth == 1:
            fields.append("".join(current))
            current = []
            i += 1
        else:
            current.append(text[i])
            i += 1
    fields.append("".join(current))
    out = {}
    for field in fields[1:]:
        name, equals, value = field.partition("=")
        if equals:
            out[name.strip().lower()] = value.strip()
    return out


def _template(body: str) -> str:
    """What a template inside a party field shows, as lines of text. An unknown one becomes a line that matches nothing, so the page goes to review."""
    parts = body.split("|")
    name = " ".join(parts[0].replace("_", " ").split()).casefold()
    args = [p.strip() for p in parts[1:] if not re.match(r"\s*[\w -]+\s*=", p)]
    if name in ("canadian party colour", "canadian party color"):
        return f"\n{args[1]}\n" if len(args) > 2 and "name" in args[2] else ""
    if name == "legend":
        return f"\n{args[1]}\n" if len(args) > 1 else "\n"
    if name in LIST_TEMPLATES:
        return "\n" + "\n".join(args) + "\n"
    if name in WRAPPERS:
        return args[0] if args else ""
    if name.startswith("party name with") or name == "party link":
        return f"\n{args[0]}\n" if args else ""
    if name.startswith(DROPPED):
        return ""
    return f"\nunknown template {name}\n"


def party_items(field: str) -> list[list[str]]:
    """The parties a cabinet infobox field lists, each as the names it is called there. Support parties (listed after "Supported by" and the like) are left out."""
    text = declared_candidates.drop_templates(field, r"efn[\w-]*|sfn|refn|cite[^|{}]*")
    support = SUPPORT_RE.search(text)
    if support:
        text = text[:support.start()]
    links: list[tuple[str, str]] = []

    def hold(match: re.Match) -> str:
        target = match.group(1).strip()
        links.append((target, (match.group(2) or target).strip()))
        return f"\x00{len(links) - 1}\x00"

    text = LINK_RE.sub(hold, text)
    while True:
        text, replaced = re.subn(r"\{\{([^{}]*)\}\}", lambda m: _template(m.group(1)), text)
        if not replaced:
            break
    text = re.sub(r"\{\{[^|{}\n]*\|?|\}\}", "\n", text)           # what is left of a list cut off at its support section
    text = re.sub(r"(?i)<\s*(?:br|hr)\b[^>]*>", "\n", text)
    text = re.sub(r"<[^>]*>|&nbsp;|'{2,}", " ", text)
    items = []
    for line in re.split(r"[\n|,•·*]+", text):
        found = [links[int(n)] for n in re.findall(r"\x00(\d+)\x00", line)]
        if found:
            items.extend([target, shown] for target, shown in found)
            continue
        plain = re.sub(r"\([^()]*\)|[\[\]{}:;]", " ", line).strip(" -–—/")
        if re.search(r"[^\W\d_]{2,}", plain):
            items.append([" ".join(plain.split())])
    return [item for item in items if not any(normalise(n).startswith(("independent", "non partisan", "nonpartisan")) for n in item)]


def parse_date(value: str) -> date | None:
    template = re.search(r"\{\{\s*start[ -]date[^|{}]*\|\s*(\d{4})\s*\|\s*(\d{1,2})\s*\|\s*(\d{1,2})", value, re.I)
    try:
        if template:
            return date(*map(int, template.groups()))
        written = re.search(r"(\d{1,2})\s+([A-Z][a-z]+)\s+(\d{4})", value)
        if written:
            return datetime.strptime(" ".join(written.groups()), "%d %B %Y").date()
        written = re.search(r"([A-Z][a-z]+)\s+(\d{1,2}),\s*(\d{4})", value)
        if written:
            return datetime.strptime(f"{written.group(2)} {written.group(1)} {written.group(3)}", "%d %B %Y").date()
    except ValueError:
        return None
    return None


def read_cabinet(title: str, wikitext: str, row: dict, today: date, *, canonical=lambda names: {}) -> tuple[str, object] | None:
    """("ok", answer) for a government formed after this election, ("review", why) for one that cannot be read completely, None for any other page."""
    if re.search(r"shadow|frontbench|opposition|next cabinet", title, re.I):
        return None
    box = infobox(wikitext)
    if box is None:
        return None
    wanted = {normalise(a) for a in (row["article"], *row.get("otherArticles", []))}
    if not any(normalise(target) in wanted for target, _ in LINK_RE.findall(box.get("election", ""))):
        return None
    formed = parse_date(box.get("date_formed", ""))
    if formed is None or formed > today:
        return None
    ended = box.get("date_dissolved", "")
    if ended and "present" not in ended.casefold():
        return None
    if formed < election_date(row["key"]):
        # A re-elected government often keeps its old page and date (New Zealand, Canadian provinces): only a person can say it was re-formed.
        return "review", f"{title}: the same cabinet carries on from {formed.isoformat()}; add the row by hand"
    if re.search(r"caretaker|interim|provisional|acting", f"{box.get('legislature_status', '')} {box.get('cabinet_name', '')}", re.I):
        return None
    field = next((box[name] for name in ("political_party", "political_parties", "governing_party", "coalition_parties") if box.get(name)), "")
    items = party_items(field)
    if not items:
        return "review", f"{title}: no governing parties listed"
    aliases = party_aliases(row)

    def label_for(names: list[str]) -> str | None:
        keys = {normalise(n) for n in names}
        return next((label for label, known in aliases.items() if keys & known), None)

    unmatched = [item for item in items if label_for(item) is None]
    moved = canonical([item[0] for item in unmatched]) if unmatched else {}          # a link may point at a redirect: ask what the page is really called
    government, unknown = [], []
    for item in items:
        label = label_for(item) or label_for([moved[item[0]]] if item[0] in moved else [])
        if label is None:
            unknown.append(item[-1])
        elif label not in government:
            government.append(label)
    if unknown:
        return "review", f"{title}: parties not matched to the map: {', '.join(unknown)}"
    source = "https://en.wikipedia.org/wiki/" + quote(title.replace(" ", "_"))
    return "ok", {"formedOn": formed.isoformat(), "government": government, "cabinet": title, "source": source}


# ---------- the daily check ----------

def search_cabinets(article: str) -> list[str]:
    """Titles of the cabinet pages that mention this election."""
    params = {"action": "query", "list": "search", "srlimit": 10, "srsearch": f'hastemplate:"Infobox government cabinet" insource:"{article}"'}
    data = wikipedia_revisions._get(params, get=declared_candidates._generic_get)
    return [hit["title"] for hit in data.get("query", {}).get("search", [])]


def look_up(row: dict, today: date, *, search=search_cabinets, fetch=declared_candidates.fetch_articles) -> tuple[str, object] | None:
    titles = []
    for article in (row["article"], *row.get("otherArticles", [])):
        titles.extend(t for t in search(article) if t not in titles)
    if not titles:
        return None

    def canonical(names: list[str]) -> dict[str, str]:
        return {asked: page[0] for asked, page in fetch(names).items() if page}

    results = [read_cabinet(page[0], page[1], row, today, canonical=canonical) for page in fetch(titles).values() if page]
    found = sorted((r[1] for r in results if r and r[0] == "ok"), key=lambda a: a["formedOn"], reverse=True)
    review = [r[1] for r in results if r and r[0] == "review"]
    if found:
        return "ok", found[0]
    return ("review", "; ".join(review)) if review else None


def waiting(registry: dict, status: dict, now: datetime) -> list[dict]:
    """Elections that have been held, have no government on record, and were not looked up in the last 24 hours."""
    due = []
    for row in registry.get("elections", []):
        if row.get("formedOn") or row["key"] in status["formed"] or now.date() <= election_date(row["key"]):
            continue
        last = status["checks"].get(row["key"])
        if last is None or now - datetime.fromisoformat(last) >= RECHECK:
            due.append(row)
    return due


def check_pass(now: datetime | None = None, *, registry: dict | None = None, status_path: Path | None = None,
               search=search_cabinets, fetch=declared_candidates.fetch_articles) -> list[str]:
    """Looks up every waiting election that is due. Returns the keys whose government is now published."""
    now = now or datetime.now(timezone.utc)
    registry = load_registry() if registry is None else registry
    status_path = status_path or STATUS_PATH
    status = load_status(status_path)
    due = waiting(registry, status, now)
    published = []
    for row in due:
        key = row["key"]
        try:
            result = look_up(row, now.date(), search=search, fetch=fetch)
        except Exception:                                        # Wikipedia unreachable: not marked, so it is tried again next hour
            logger.warning("The government after %s could not be looked up; trying again next pass", key, exc_info=True)
            continue
        status["checks"][key] = now.isoformat(timespec="seconds")
        status["review"].pop(key, None)
        seen = status["pending"].pop(key, None)
        if result is None:
            continue
        kind, answer = result
        if kind == "review":
            status["review"][key] = answer
            logger.warning("A government after %s needs checking by hand: %s", key, answer)
        elif seen and seen["formedOn"] == answer["formedOn"] and set(seen["government"]) == set(answer["government"]):
            status["formed"][key] = {**answer, "foundAt": now.isoformat(timespec="seconds")}
            published.append(key)
            logger.info("Government formed after %s: %s (%s)", key, ", ".join(answer["government"]), answer["source"])
        else:
            status["pending"][key] = answer                      # published if tomorrow's look agrees
    if due:
        status_path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write_json(status_path, status)
    return published

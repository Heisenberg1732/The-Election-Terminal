"""Builds app/static/data/leg_<key>_parties.json: the parties (with leaders, portraits, colours and OUTGOING seat counts) that English Wikipedia's article
for an upcoming national legislative election lists in its infobox (`partyN`, `leaderN`, `current_seatsN` / `seats_beforeN`).

These are the parties of the OUTGOING parliament as the article states them -- not election results (none exist yet) and not a forecast. The sidebar
therefore calls the list "Outgoing Parliament" or "Party Leaders" and never "National Results". A party with no resolvable portrait gets the app's
placeholder; with no resolvable colour, neutral grey; with no abbreviation, its name stands alone. Nothing is guessed: a field the article does not
give stays null. A country whose article lists no parties (the UAE's Federal National Council has none) is not built here.

Usage: python -m ingestion.build_legislature_parties [key ...]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

from ingestion import expected_parties_2027
from ingestion.atomic_write import atomic_write_json
from ingestion.build_italy_parties import NEUTRAL, article_texts, leader_photos, party_colors, party_name

ROOT = Path(__file__).resolve().parent.parent
DATA = ROOT / "app" / "static" / "data"

CUTOUTS_ONLY = {"south_korea", "argentina:deputies"}          # leader photos only from approved cutouts (portrait_tool); no opaque thumbnail is stored
ARTICLES = {
    "mexico": "2027 Mexican legislative election",
    "greece": "Next Greek legislative election",
    "montenegro": "Next Montenegrin parliamentary election",
    "fiji": "Next Fijian general election",
    "png": "Next Papua New Guinean general election",
    "lesotho": "Next Lesotho general election",
    "finland": "2027 Finnish parliamentary election",
    "south_korea": "Next South Korean legislative election",
}
LINK = re.compile(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]")


def infobox(text: str) -> str:
    start = text.find("{{Infobox")
    end = text.find("\n}}", start)
    return text[start:end] if start >= 0 and end > start else ""


def field(box: str, name: str) -> str | None:
    m = re.search(rf"^\|[ \t]*{re.escape(name)}[ \t]*=[ \t]*(\S[^\n]*)$", box, re.M)
    return re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?(?:</ref>|$)", "", m.group(1)).strip() if m else None


def plain(value: str) -> str:
    value = re.sub(r"\{\{ill\|([^|}]*)[^}]*\}\}", r"\1", value)
    return re.sub(r"\s+", " ", re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|<[^>]*>|\{\{[^}]*\}\}|'''|''", lambda m: m.group(1) or "", value)).strip()


def looks_like_abbr(label: str) -> bool:
    return 1 < len(label) <= 8 and (label.upper() == label or sum(c.isupper() for c in label) >= 2) and " " not in label


def parse_party(value: str) -> dict:
    """{article, label, abbr} from an infobox party value: `Title`, `[[Title]]`, `[[Title|ABBR]]`, or a coalition `[[A|X]]—[[B|Y]]`."""
    links = LINK.findall(value)
    if not links:
        return {"article": plain(value), "label": plain(value), "abbr": None}
    article = links[0][0].strip()
    labels = [(b or a).strip() for a, b in links]
    if len(links) > 1:        # a coalition of two articles: shown joined, coloured by the first
        return {"article": article, "label": "—".join(labels), "abbr": "—".join(labels) if all(looks_like_abbr(x) for x in labels) else None}
    label = labels[0]
    return {"article": article, "label": label, "abbr": label if looks_like_abbr(label) and label != article else None}


def parse_leader(value: str | None) -> tuple[str | None, str | None]:
    """(article title or None, display name) -- None name for vacant / a dash."""
    if not value or plain(value).strip("–-—").lower() in ("", "vacant"):
        return None, None
    ill = re.search(r"\{\{ill\|([^|}]*)", value)
    if ill and not LINK.search(value):
        return None, ill.group(1).strip()
    m = LINK.search(value)
    if m:
        return m.group(1).strip(), (m.group(2) or re.sub(r"\s*\(.*?\)\s*$", "", m.group(1))).strip()
    return None, plain(value)


def template_block(text: str, start: int) -> str:
    """The balanced {{...}} template that opens at `start`."""
    depth, i = 0, start
    while i < len(text) - 1:
        pair = text[i:i + 2]
        if pair == "{{":
            depth += 1
            i += 2
        elif pair == "}}":
            depth -= 1
            i += 2
            if depth == 0:
                return text[start:i]
        else:
            i += 1
    return text[start:]


def legislative_module(text: str, election_name: str | None) -> str:
    """The `{{Infobox legislative election}}` (possibly embedded as a module of a general-election infobox) whose own election_name matches; its own
    fields only -- a nested module (the Senate inside the Deputies box) is cut out. None name: the first such template."""
    for m in re.finditer(r"\{\{Infobox legislative election", text):
        block = template_block(text, m.start())
        inner = block.find("| module", 10)
        own = block[:inner] if inner > 0 else block
        if election_name is None or (field(own, "election_name") or "").strip() == election_name:
            return own
    return ""


def parse_infobox_parties(text: str, box: str | None = None) -> list[dict]:
    box = infobox(text) if box is None else box
    out = []
    for n in range(1, 60):
        raw = field(box, f"party{n}")
        if not raw:
            continue
        leader = field(box, f"leader{n}") or field(box, f"candidate{n}")
        seats = field(box, f"current_seats{n}") or field(box, f"seats_before{n}")
        digits = re.search(r"\d+", plain(seats)) if seats else None
        title, name = parse_leader(leader)
        out.append({**parse_party(raw), "leaderTitle": title, "leaderName": name, "outgoingSeats": int(digits.group()) if digits else None})
    return out


def abbreviation_of(article_text: str, lead_ok: bool = True) -> str | None:
    """A party's usual abbreviation from its own article: the infobox `abbreviation` field ({{langx|fi|Kok}}, `Kesk (Finnish)`, `PASOK-KINAL`), else the
    first all-capitals token inside parentheses of the lead sentence ("... (Spanish: Partido Verde Ecologista de Mexico, PVEM) ...")."""
    m = re.search(r"^\|[ \t]*abbreviation[ \t]*=[ \t]*(\S[^\n]*)$", article_text, re.M)
    if m:
        value = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?</ref>", "", m.group(1))
        lang = re.search(r"\{\{lang[x]?\|[^|}]*\|([^|}]+)", value)
        first = lang.group(1) if lang else re.split(r"<br\s*/?>|;", value)[0]
        first = re.sub(r"\s*\([^)]*\)\s*", "", plain(first)).strip()
        if first and " " not in first and len(first) <= 8:
            return first
    if not lead_ok:
        return None
    body = re.sub(r"\{\{[^{}]*\}\}", "", article_text[article_text.find("\n}}") + 3:])[:1500]
    for group in re.findall(r"\(([^()]*(?:\([^()]*\)[^()]*)*)\)", body):
        # only the "(Spanish: Partido ..., PVEM)" / "(PVEM)" shapes, where the acronym closes the parenthesis -- never a party merely mentioned inside one
        m2 = re.fullmatch(r"(?:[^()]*[,;]\s*)?([A-ZÁÉÍÓÚÑ]{2,8})\s*", group.strip())
        if m2 and m2.group(1) not in ("IPA", "UK", "US", "EU"):
            return m2.group(1)
    return None


# COMBINED presidential + parliamentary countries: one legislative infobox per chamber, files com_<country>_<chamber>_parties.json
COMBINED = {
    "argentina:deputies": ("2027 Argentine general election", "Chamber of Deputies"),
    "guatemala:congress": ("2027 Guatemalan general election", "Legislative election"),
    "palestine:council": ("2027 Palestinian legislative election", None),
}
BUILT_COMBINED = ("argentina:deputies",)        # the combined countries whose chambers are on the site (the others are parked)
# Argentina's Senate has no party list of its own in the article: it is the Deputies' list without the parties of a province that elects no senator in 2027.
ARGENTINA_NO_SENATE_RACE = ("Innovación Federal", "For San Juan", "La Neuquinidad")       # Salta and allies, San Juan, Neuquén


def build(key: str) -> None:
    combined = COMBINED.get(key)
    title = combined[0] if combined else ARTICLES[key]
    text = article_texts([title])[title]
    box = legislative_module(text, combined[1]) if combined else None
    parties = parse_infobox_parties(text, box)
    if not parties:
        raise RuntimeError(f"{key}: no infobox parties parsed; keeping the existing file")
    seats_for = field(box if combined else infobox(text), "seats_for_election")
    out_name = f"com_{key.replace(':', '_')}_parties.json" if combined else f"leg_{key}_parties.json"
    photo_key = key.replace(":", "_") if combined else key
    articles = [p["article"] for p in parties if p["article"]]
    texts = article_texts(articles)
    colors = party_colors(articles)
    leaders = {p["leaderTitle"]: p["leaderName"] for p in parties if p["leaderTitle"]}
    photos = leader_photos(leaders, photo_dir=ROOT / "app" / "static" / "images" / f"leg_{photo_key}_leaders", url_prefix=f"/static/images/leg_{photo_key}_leaders", download=key not in CUTOUTS_ONLY) if leaders else {}
    rows = []
    field_abbr = {p["article"]: abbreviation_of(texts.get(p["article"], ""), lead_ok=False) for p in parties}
    lead_abbr = {p["article"]: abbreviation_of(texts.get(p["article"], "")) for p in parties}
    chosen = {a: p_abbr or (None) for a, p_abbr in field_abbr.items()}
    # A lead-sentence guess is used only when it names exactly one party in the list (the same token for several parties is a wrong pick).
    counts = {}
    for a, v in lead_abbr.items():
        counts[v] = counts.get(v, 0) + 1
    for a, v in lead_abbr.items():
        if not chosen[a] and v and counts[v] == 1 and v not in set(x for x in chosen.values() if x):
            chosen[a] = v
    # Where the country has a polling page, its own column headers are the authoritative abbreviations ("SOMOS", "KOK"), and keep the sidebar and the
    # polling block keyed the same way.
    poll_abbr = {}
    try:
        from app.services import legislature_polling_client as polling
        if key in polling.PAGES:
            poll_text = polling.fetch_wikitext(polling.PAGES[key])
            poll_abbr = polling.party_targets(poll_text, key) if poll_text else {}
    except Exception:
        poll_abbr = {}
    for p in parties:
        art = texts.get(p["article"], "")
        if poll_abbr.get(p["article"]):
            chosen[p["article"]] = poll_abbr[p["article"]]
            p["abbr"] = None
        name = (party_name(art, p["article"]) if art else p["label"]).replace("&nbsp;", " ").strip()
        if re.search(r"[|=<]", name) or not name:           # an infobox field the name regex caught by mistake: fall back to the article title
            name = re.sub(r"\s*\(.*?\)\s*$", "", p["article"]).replace("&nbsp;", " ").strip()
        leader = (p["leaderName"] or "").replace("&nbsp;", " ").strip() or None
        if leader and leader.lower() in ("alliance", "coalition", "vacant"):       # a note in the leader field, not a person
            leader = None
        rows.append({
            "name": name,
            "abbr": p["abbr"] or chosen.get(p["article"]),
            "article": p["article"],
            "color": colors.get(p["article"], NEUTRAL),
            "leader": leader,
            "photo": photos.get(p["leaderTitle"]) if p["leaderTitle"] else None,
            "outgoingSeats": p["outgoingSeats"],
        })
    if key.startswith("argentina:"):          # a party leader who is also a presidential candidate keeps that approved portrait
        held = json.loads((DATA / "com_argentina_president_candidates.json").read_text(encoding="utf-8"))["candidates"]
        approved = {c["name"]: c.get("photo") for c in held}
        for row in rows:
            row["photo"] = row["photo"] or approved.get(row["leader"])
    rows = expected_parties_2027.corrected(out_name, rows)          # hand-checked fixes the article does not carry yet
    atomic_write_json(DATA / out_name, {
        "sourceUrl": "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"), "sourceTitle": title,
        "seatsForElection": plain(seats_for) if seats_for else None, "parties": rows})
    if key == "argentina:deputies":
        atomic_write_json(DATA / "com_argentina_senate_parties.json", {
            "sourceUrl": "https://en.wikipedia.org/wiki/" + title.replace(" ", "_"), "sourceTitle": title, "seatsForElection": "24 of the 72 seats in the Senate",
            "parties": [r for r in rows if r["name"] not in ARGENTINA_NO_SENATE_RACE]})
    print(f"{key}: {len(rows)} parties, {sum(1 for r in rows if r['photo'])} portraits, {sum(1 for r in rows if r['abbr'])} abbreviations", flush=True)


def main_all() -> None:
    """Rebuild every country's file; one failing country must not stop the rest."""
    for k in (*ARTICLES, *BUILT_COMBINED):
        try:
            build(k)
        except Exception as exc:
            print(f"{k}: FAILED {exc}", flush=True)


if __name__ == "__main__":
    for k in (sys.argv[1:] or [*ARTICLES, *BUILT_COMBINED]):
        try:
            build(k)
        except Exception as exc:
            print(f"{k}: FAILED {exc}", flush=True)

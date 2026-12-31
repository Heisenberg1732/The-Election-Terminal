"""Builds app/static/data/italy_parties.json (and leader photos) for the parties Italy's polling tables list.

Which parties are polled comes from the polling page's own 2026 table headers
(app/services/italy_polling_client.party_targets); for each, the party's own English Wikipedia article supplies
its name and leader (infobox `leader`), Wikipedia's {{party color}} template supplies the colour (expanded
through the MediaWiki API), and the leader's article image is saved under app/static/images/italy_candidates/.
Nothing is hardcoded: a party that joins the polls, or changes leader, shows up on the next run. A party with
no leader photo gets the standard placeholder; with no resolvable colour, neutral grey.

Usage: python -m ingestion.build_italy_parties
"""
from __future__ import annotations

import html
import re
import time
import unicodedata
from pathlib import Path

import requests

from app.services import italy_polling_client as client
from ingestion import portrait_manifest
from ingestion.atomic_write import atomic_write_json
from ingestion.load_wikipedia_polls import fetch_wikitext

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "app" / "static" / "data" / "italy_parties.json"
PHOTO_DIR = ROOT / "app" / "static" / "images" / "italy_candidates"
API = "https://en.wikipedia.org/w/api.php"
HEADERS = {"User-Agent": "election-map-builder/1.0"}
NEUTRAL = "#8a8f98"


def slug(text: str) -> str:
    ascii_text = unicodedata.normalize("NFKD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "_", ascii_text).strip("_")


def _api(params: dict) -> dict:
    """The API's answer. Raises when there is none: an empty answer let a builder write grey colours, bare names and placeholders over a good file
    (Switzerland, December 2026), and a builder that raises leaves its file as it was."""
    problem = ""
    for attempt in range(5):
        r = requests.get(API, params={**params, "format": "json"}, headers=HEADERS, timeout=60)
        if r.status_code == 200:
            data = r.json()
            if "error" not in data:                    # MediaWiki reports some refusals (rate limit, lag) inside a 200
                return data
            problem = str(data["error"].get("code") or "error")
        else:
            problem = f"HTTP {r.status_code}"
        time.sleep(10 * (attempt + 1))  # Wikimedia rate limits (429): back off generously
    raise RuntimeError(f"Wikipedia did not answer ({problem})")


def party_colors(titles: list[str]) -> dict[str, str]:
    """{article title: "#RRGGBB"} for every title in ONE expandtemplates call (one request, not one per party)."""
    text = "\n".join(f"{i}|{{{{party color|{t}}}}}" for i, t in enumerate(titles))
    out = _api({"action": "expandtemplates", "text": text, "prop": "wikitext"})
    result = {}
    for line in html.unescape((out.get("expandtemplates") or {}).get("wikitext", "")).split("\n"):
        idx, _, value = line.partition("|")
        if idx.isdigit() and int(idx) < len(titles) and re.fullmatch(r"#[0-9A-Fa-f]{6}", value.strip()):
            result[titles[int(idx)]] = value.strip()
    if len(titles) > 1 and not result:                 # not one of several parties has a colour: the lookup failed, not the parties
        raise RuntimeError("no party colour was returned")
    return result


def article_texts(titles: list[str]) -> dict[str, str]:
    """{requested title: wikitext} for many articles in one API request (redirects/normalisation mapped back)."""
    out = _api({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main", "redirects": 1,
                "titles": "|".join(titles)})
    q = out.get("query") or {}
    rename = {}
    for key in ("normalized", "redirects"):
        for m in q.get(key, []):
            rename[m["from"]] = m["to"]
    by_final = {p["title"]: ((p.get("revisions") or [{}])[0].get("slots", {}).get("main", {}).get("*", ""))
                for p in (q.get("pages") or {}).values()}
    result = {}
    for t in titles:
        final = t
        for _ in range(3):
            final = rename.get(final, final)
        result[t] = by_final.get(final, "")
    return result


def infobox_leaders(wikitext: str) -> list[tuple[str, str]]:
    """[(page title, display name)] from the party infobox's `leader` field (a co-leadership lists several)."""
    # Party infoboxes use `leader` or, increasingly, `leader1_name` (the first leadership post, e.g. Secretary).
    # `leader`, else `leader1_name`, else `secretary` / `president`; [ \t]* (not \s*) so an empty field never swallows
    # the next line.
    value = None
    for field in ("leader", "leader1_name", "secretary", "president"):
        m = re.search(rf"^\|[ \t]*{field}[ \t]*=[ \t]*(\S[^\n]*)$", wikitext, re.M)
        if m:
            value = m.group(1)
            break
    if not value:
        return []
    # A source citation or {{nowrap|..}} wrapper must never be mistaken for the leader (its links are not people).
    value = re.sub(r"<ref[^>]*/>|<ref[^>]*>.*?(?:</ref>|$)", "", value)
    value = re.sub(r"\{\{nowrap\|([^{}]*)\}\}", r"\1", value)
    out: list[tuple[str | None, str]] = []
    for link in re.finditer(r"\[\[([^\]|]+)(?:\|([^\]]+))?\]\]", value):
        title = link.group(1).strip()
        out.append((title, (link.group(2) or re.sub(r"\s*\(.*?\)\s*$", "", title)).strip()))
    if not out:  # a bare name with no article link: no page title, so no photo
        plain = re.sub(r"<[^>]*>|\{\{[^}]*\}\}|'''|''|\[\[|\]\]", "", value).strip()
        if plain:
            out.append((None, plain))
    return out[:2]


def party_name(wikitext: str, fallback: str) -> str:
    m = re.search(r"^\|\s*name\s*=\s*(.*)$", wikitext, re.M)
    name = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]|<[^>]*>|\{\{[^}]*\}\}|'''|''", lambda g: g.group(1) or "", m.group(1)).strip() if m else ""
    return name or re.sub(r"\s*\(.*?\)\s*$", "", fallback)


def co_leaders(leaders: list[tuple[str | None, str]], photos: dict[str, str | None]) -> list[dict] | None:
    """[{name, photo}] for a party with several leaders (photo None where no portrait exists: the app shows its placeholder there),
    None for a party with one leader or none."""
    if len(leaders) < 2:
        return None
    return [{"name": name, "photo": photos.get(title) if title else None} for title, name in leaders]


def leader_photos(leaders: dict[str, str], photo_dir: Path = PHOTO_DIR,
                  url_prefix: str = "/static/images/italy_candidates", download: bool = True) -> dict[str, str | None]:
    """{leader page title: local /static path}: one pageimages request for all, then the image downloads.
    photo_dir/url_prefix let other countries' builders (e.g. El Salvador) reuse this. download=False keeps only approved portraits (cutouts from portrait_tool):
    no opaque thumbnail is fetched or stored."""
    out = _api({"action": "query", "prop": "pageimages", "piprop": "thumbnail", "pithumbsize": 300, "redirects": 1,
                "titles": "|".join(leaders)})
    q = out.get("query") or {}
    rename = {m["from"]: m["to"] for k in ("normalized", "redirects") for m in q.get(k, [])}
    thumbs = {p["title"]: (p.get("thumbnail") or {}).get("source") for p in (q.get("pages") or {}).values()}
    result: dict[str, str | None] = {}
    photo_dir.mkdir(parents=True, exist_ok=True)
    for title, name in leaders.items():
        final = title
        for _ in range(3):
            final = rename.get(final, final)
        src = thumbs.get(final)
        result[title] = None
        # An approved portrait of this person (a processed cutout in the portrait manifest) is kept: a routine roster refresh must not replace it with a fresh opaque thumbnail.
        approved = portrait_manifest.canonical_for(name) or portrait_manifest.approved_for(photo_dir, slug(name), url_prefix)
        if approved:
            result[title] = approved
            continue
        if src and download:
            img = requests.get(src, headers=HEADERS, timeout=60)
            if img.status_code == 200 and img.content:
                path = photo_dir / f"{slug(name)}.jpg"
                path.write_bytes(img.content)
                result[title] = f"{url_prefix}/{path.name}"
    return result


def main() -> None:
    text = fetch_wikitext(client.PAGE_TITLE)
    if not text:
        raise RuntimeError("could not fetch the Italian polling page")
    targets = client.party_targets(text)
    articles = article_texts(list(targets.values()))
    colors = party_colors(list(targets.values()))
    leaders = {a: infobox_leaders(articles.get(t, "")) for a, t in targets.items()}
    photos = leader_photos({t: n for ls in leaders.values() for t, n in ls if t})
    parties = [{
        "abbr": abbr, "name": party_name(articles.get(title, ""), title), "target": title,
        "color": colors.get(title, NEUTRAL),
        "leader": " & ".join(n for _t, n in leaders[abbr]) or None,
        "photo": photos.get(leaders[abbr][0][0]) if leaders[abbr] and leaders[abbr][0][0] else None,
        "coLeaders": co_leaders(leaders[abbr], photos),
    } for abbr, title in targets.items()]
    complete = [p for p in parties if p["leader"] and p["color"] != NEUTRAL]
    if not parties or len(complete) < len(parties) / 2:
        # rate-limited or a changed page: never replace a good file with a mostly empty one
        raise RuntimeError("too few parties resolved (leader + colour); keeping the existing italy_parties.json")
    atomic_write_json(OUT, {"sourceUrl": client.SOURCE_URL, "parties": parties})
    print(f"Wrote italy_parties.json ({len(parties)} parties, {sum(1 for p in parties if p['photo'])} leader photos)")


if __name__ == "__main__":
    main()

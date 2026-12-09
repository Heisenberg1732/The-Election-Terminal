"""Portraits for the sitting senators and governors who have declared for 2028 and have none on their 2028 race yet.

Members of Congress: the public-domain official photograph from github.com/unitedstates/images, picked by Bioguide id -- the id is checked against congress-legislators (same surname, same state, a Senate
term) before anything is downloaded, so a name alone never chooses a picture. A governor who never sat in Congress: the official portrait on Wikimedia Commons named in OTHER, with its recorded
author and licence. The same cutout pipeline as every portrait; each staged result is looked at before `publish`.

  python -m ingestion.us_2028_incumbent_portraits stage      # data/us_2028_portraits/stage (local work; delete before publishing the site)
  python -m ingestion.us_2028_incumbent_portraits publish    # copy into app/static/images/portraits/us_2028, then apply
  python -m ingestion.us_2028_incumbent_portraits apply      # give every 2028 (and later) candidate of that name and state the portrait, add credits (also run on the server)
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import time
import urllib.parse
from pathlib import Path

import yaml

from ingestion import portrait_pipeline as pp
from ingestion.atomic_write import atomic_write_json
from ingestion.territory_portraits import download, drop_specks

ROOT = Path(__file__).resolve().parents[1]
WORK = ROOT / "data" / "us_2028_portraits"
STATIC = ROOT / "app" / "static" / "images" / "portraits" / "us_2028"
CREDITS = ROOT / "app" / "static" / "data" / "portrait_credits.json"
DB = ROOT / "data" / "election.db"
ROSTERS = "https://unitedstates.github.io/congress-legislators/legislators-{}.yaml"
PHOTO = "https://raw.githubusercontent.com/unitedstates/images/gh-pages/congress/450x550/{}.jpg"
PERMISSIONS = "https://github.com/unitedstates/images#public-domain"

# name in the database -> (state, Bioguide id)
MEMBERS = {
    "Richard Blumenthal": ("CT", "B001277"), "John Kennedy": ("LA", "K000393"), "Ted Budd": ("NC", "B001305"), "Ron Wyden": ("OR", "W000779"), "Tim Scott": ("SC", "S001184"),
    "Patty Murray": ("WA", "M001111"), "Mike Braun": ("IN", "B001310"),
}
# name in the database -> (state, Commons file, author, licence)
OTHER: dict[str, tuple[str, str, str, str]] = {
    "Mike Kehoe": ("MO", "Mike_Kehoe_2025_(cropped).jpg", "State of Missouri", "CC0"),
    # Thune: the Bioguide photograph is an old close-up with no shoulders; this is his 2020 official portrait (U.S. Senate Photographic Studio, public domain).
    "John Thune": ("SD", "John_Thune_117th_Congress_portrait.jpg", "U.S. Senate Photographic Studio", "Public domain"),
}
MODELS = {"Ted Budd": "isnet-general-use", "John Thune": "isnet-general-use"}      # the default model left a piece of the wall on Budd's hair and a patch of flag beside Thune
# Reviewed head-and-shoulders frames (left, top, right, bottom as fractions of the source), so the head fills about as much of the canvas as the other senators' portraits.
FRAMES = {"Ted Budd": (10 / 450, 85 / 550, 440 / 450, 395 / 550), "John Thune": (0.0, 130 / 2400, 1608 / 1920, 1820 / 2400)}
# Looked at, 2026-12-03: posed official portraits with clean cutouts. Only these are copied and applied.
APPROVED: set[str] = {"Richard Blumenthal", "John Kennedy", "Ted Budd", "Ron Wyden", "Tim Scott", "John Thune", "Patty Murray", "Mike Braun", "Mike Kehoe"}


def slug(name: str) -> str:
    return name.lower().replace(" ", "-").replace(".", "")


def verify_members() -> None:
    """Each Bioguide id belongs to a person of that surname who sat in the Senate (or House) for that state."""
    people = {}
    for kind in ("current", "historical"):
        path = WORK / f"legislators-{kind}.yaml"
        if not path.exists():
            path.write_bytes(download(ROSTERS.format(kind)))
        for person in yaml.load(path.read_text(encoding="utf-8"), Loader=getattr(yaml, "CSafeLoader", yaml.SafeLoader)):
            people[person["id"]["bioguide"]] = person
        if all(bio in people for _s, bio in MEMBERS.values()):
            break
    for name, (state, bioguide) in MEMBERS.items():
        person = people.get(bioguide)
        assert person, f"{name}: no member {bioguide}"
        assert person["name"]["last"].casefold() == name.split()[-1].casefold(), (name, person["name"])
        assert any(term["state"] == state for term in person["terms"]), (name, state)


def stage(only: list[str] | None = None) -> None:
    (WORK / "stage").mkdir(parents=True, exist_ok=True)
    verify_members()
    sources = {name: PHOTO.format(bio) for name, (_s, bio) in MEMBERS.items()} | {name: item[1] for name, item in OTHER.items()}
    for name, source in sources.items():
        if only and name not in only:
            continue
        path = WORK / f"{slug(name)}.source"
        if not path.exists():
            path.write_bytes(download(source))
            time.sleep(1)
        data = path.read_bytes()
        override = None
        if name in FRAMES:
            width, height = pp.decode(data)[0].size
            left, top, right, bottom = FRAMES[name]
            override = (round(left * width), round(top * height), round(right * width), round(bottom * height))
        result = pp.process(data, segmenter=pp.Segmenter(MODELS.get(name, pp.DEFAULT_MODEL)), override=override, stage=WORK / "stage", name=slug(name), min_long_edge=300)
        if result.image is not None:
            cleaned = drop_specks(result.image)
            cleaned.save(WORK / "stage" / f"{slug(name)}.png", format="PNG", optimize=True)
            pp.contact_sheet(cleaned).save(WORK / "stage" / f"{slug(name)}_preview.png")
        print(f"{name:20} {result.verdict:13} {result.issues}")


def publish() -> None:
    STATIC.mkdir(parents=True, exist_ok=True)
    for name in sorted(APPROVED):
        (STATIC / f"{slug(name)}.png").write_bytes((WORK / "stage" / f"{slug(name)}.png").read_bytes())
    apply()


def apply() -> None:
    credits = json.loads(CREDITS.read_text(encoding="utf-8"))
    db = sqlite3.connect(DB, timeout=60)
    for name in sorted(APPROVED):
        if not (STATIC / f"{slug(name)}.png").exists():
            raise SystemExit(f"{name}: portrait file missing in {STATIC}")
        url = f"/static/images/portraits/us_2028/{slug(name)}.png"
        state = MEMBERS[name][0] if name in MEMBERS else OTHER[name][0]
        rows = db.execute("""update candidates set photo_url=? where name=? and (photo_url is null or photo_url like '%placeholder%' or photo_url like '%Missing_avatar%')
                             and race_id in (select r.id from races r join offices o on o.id=r.office_id join states s on s.fips=o.state_fips where s.abbr=? and r.election_date>='2027-01-01')""",
                          (url, name, state)).rowcount
        credit_id = f"USA-{state}-2028-{slug(name)}"
        if True:                                  # rewritten every time: a portrait whose source changed (Thune) must not keep the old credit
            credits["credits"] = [c for c in credits["credits"] if c["id"] != credit_id]
            if name in MEMBERS:
                entry = {"author": "U.S. Congress / Government Publishing Office (collection)", "license": "Public domain", "license_url": PERMISSIONS,
                         "source_page": f"https://bioguide.congress.gov/search/bio/{MEMBERS[name][1]}"}
            else:
                _state, file_name, author, licence = OTHER[name]
                entry = {"author": author, "license": licence, "license_url": "https://commons.wikimedia.org/wiki/Commons:Licensing",
                         "source_page": "https://commons.wikimedia.org/wiki/File:" + urllib.parse.quote(file_name)}
            credits["credits"].append({"person": name, "id": credit_id, **entry, "modification": "Background alpha mask only; original photographic RGB preserved before crop and resize. No generative edits."})
        print(f"{name}: {rows} candidate rows -> {url}")
    db.commit()
    db.close()
    atomic_write_json(CREDITS, credits)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["stage", "publish", "apply"])
    parser.add_argument("names", nargs="*")
    args = parser.parse_args()
    {"stage": lambda: stage(args.names), "publish": publish, "apply": apply}[args.command]()

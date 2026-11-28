"""Condensed party names and leader photos for the New Zealand map and polling
pages.

Several parties have long official names that wrap into unreadable vertical
text in the narrow polling-table columns. These are the parties' common short
names, applied to the final JSON (keys and values alike) so the map, sidebar
and polls all use the same one. Leader photos are the lead images of each
leader's English Wikipedia article (Wikimedia Commons), cropped square; The
Opportunity Party has no leader named in the source data, so it has no photo.
"""
from __future__ import annotations

SHORT_NAMES = {
    "New Zealand National Party": "National",
    "New Zealand Labour Party": "Labour",
    "Green Party of Aotearoa New Zealand": "Greens",
    "ACT New Zealand": "ACT",
    "New Zealand First": "NZ First",
    "The Opportunity Party": "Opportunity",
    "Opportunity Party (New Zealand)": "Opportunity",
    "Te Pāti Māori": "Māori Party",
}

_DIR = "/static/images/nz_candidates/"
# First-named leader of each party -> photo file (co-led parties use the
# first name the source lists).
LEADER_PHOTOS = {
    "Christopher Luxon": "christopher_luxon",
    "Chris Hipkins": "chris_hipkins",
    "Marama Davidson": "marama_davidson",
    "David Seymour": "david_seymour",
    "Winston Peters": "winston_peters",
    "Debbie Ngarewa-Packer": "debbie_ngarewa_packer",
}


def shorten(obj):
    """Recursively replace every long party name (as a dict key or a string
    value) with its short form."""
    if isinstance(obj, str):
        return SHORT_NAMES.get(obj, obj)
    if isinstance(obj, list):
        return [shorten(x) for x in obj]
    if isinstance(obj, dict):
        return {shorten(k): shorten(v) for k, v in obj.items()}
    return obj


def clean_leader(leader: str | None) -> str | None:
    """Co-leaders arrive as "A<br/>B" -- shown as "A & B"."""
    if not leader:
        return leader
    parts = [p.strip() for p in leader.replace("<br/>", "\n").replace("<br />", "\n").splitlines() if p.strip()]
    return " & ".join(parts)


def photo_for(leader: str | None) -> str | None:
    """Photo of the first-named leader."""
    if not leader:
        return None
    first = clean_leader(leader).split(" & ")[0]
    from ingestion import portrait_manifest

    approved = portrait_manifest.canonical_for(first)          # an approved processed cutout wins over the legacy opaque photo
    if approved:
        return approved
    slug = LEADER_PHOTOS.get(first)
    return f"{_DIR}{slug}.jpg" if slug else None


def finish(results: dict) -> dict:
    """Tidy leaders, attach photos and shorten party names across the whole
    results JSON."""
    for party in results["partyVote"]["parties"]:
        party["photo"] = photo_for(party.get("leader"))
        party["leader"] = clean_leader(party.get("leader"))
    return shorten(results)

"""Reviewed portrait display policy for U.S. federal and governor races.

Public accessibility alone is not a reuse license. Importers may copy only a
reviewed local photographic derivative with recorded source evidence. A specific
owner-requested use can remain unverified; it is never relabeled a free license.
This policy does not fetch images or make name-based identity assignments.
"""
from functools import lru_cache
from pathlib import Path

from ingestion import portrait_manifest as pm

PLACEHOLDER = "/static/images/portraits/placeholder.svg"
OFFICES = frozenset({"SENATE", "SENATE_SPECIAL", "HOUSE", "HOUSE_SPECIAL", "GOVERNOR"})
# "Copyrighted free use" is Wikimedia Commons' tag for a work whose holder lets anyone use it for any purpose (e.g. the Iowa General Assembly's official portraits, on a permission ticket).
LICENSES = frozenset({"Public domain", "CC0", "CC BY 2.0", "CC BY-SA 2.0",
                      "CC BY 3.0", "CC BY-SA 3.0", "CC BY 4.0", "CC BY-SA 4.0", "Copyrighted free use"})


def owner_selected_source(source: dict, rights: dict) -> bool:
    """An explicit, source-specific display decision is not a copyright grant."""
    decision = rights.get('owner_display_decision', {})
    return bool(rights.get('status') == 'unverified_owner_selected'
                and rights.get('license') == 'Reuse rights unverified'
                and isinstance(decision, dict) and decision.get('explicit_user_request') is True
                and decision.get('recorded_at') and decision.get('reason')
                and source.get('sha256') and decision.get('source_sha256') == source['sha256']
                and source.get('file_page') and decision.get('source_page') == source['file_page'])


def reviewed_paths(manifest: dict) -> frozenset[str]:
    approved = set()
    for url, asset in manifest.get("assets", {}).items():
        if not url.startswith("/static/images/") or not pm.is_verified_portrait(url, manifest):
            continue
        person = manifest.get("people", {}).get(asset.get("person"), {})
        source, rights = person.get("source", {}), person.get("rights", {})
        if not isinstance(source, dict) or not isinstance(rights, dict):
            continue
        # Tie permission to this source, not another photograph of the person.
        if (person.get("country", "").upper() == "USA"
                and (rights.get("license") in LICENSES or
                     (asset.get('owner_use_approved') is True and owner_selected_source(source, rights)))
                and rights.get("author")
                and source.get("url") and source.get("file_page")
                and (source.get("sha256") or source.get("sha1"))
                and asset.get("source") == source["file_page"]
                and asset.get("rights") == rights["license"]
                and asset.get("sha256") and asset.get("width") == 512 and asset.get("height") == 256):
            approved.add(url)
    return frozenset(approved)


@lru_cache(maxsize=1)
def _reviewed_paths(path: str, modified_ns: int, size: int) -> frozenset[str]:
    return reviewed_paths(pm.load(Path(path)))


def approved_paths() -> frozenset[str]:
    try:
        stamp = pm.MANIFEST_PATH.stat()
        return _reviewed_paths(str(pm.MANIFEST_PATH), stamp.st_mtime_ns, stamp.st_size)
    except OSError:
        return frozenset()


def public_photo(photo_url: str | None, *, allowed: frozenset[str] | None = None) -> str:
    if photo_url == PLACEHOLDER:
        return PLACEHOLDER
    # Queries/fragments do not establish a different approved image.
    base = (photo_url or "").split("?", 1)[0].split("#", 1)[0]
    return base if base in (approved_paths() if allowed is None else allowed) else PLACEHOLDER


def sqlite_public_photo(connection, candidate_id: int, photo_url: str | None, *, allowed=None) -> str | None:
    """The same rule for maintenance tools that intentionally use raw SQLite."""
    row = connection.execute(
        'select o.type from candidates c join races r on r.id=c.race_id '
        'join offices o on o.id=r.office_id where c.id=?', (candidate_id,)).fetchone()
    if row is None:
        raise ValueError(f'Unknown candidate {candidate_id}')
    return public_photo(photo_url, allowed=allowed) if row[0] in OFFICES else photo_url


def enforce_pending(session) -> None:
    """One batched office lookup only when a candidate photo is being written.

    Both inserts and updates are covered, including new Race/Office objects in
    the same flush. Vote/result-only flushes do no extra database work.
    """
    from sqlalchemy import inspect, select
    from app.models.election import Candidate, Office, Race

    pending = [obj for obj in session.new.union(session.dirty)
               if isinstance(obj, Candidate)
               and (obj in session.new or inspect(obj).attrs.photo_url.history.has_changes())
               and obj.photo_url]
    if not pending:
        return
    race_ids = {c.race_id for c in pending if c.race_id is not None}
    race_objects = [r for r in session.new if isinstance(r, Race)]
    race_objects += [c.__dict__["race"] for c in pending if c.__dict__.get("race") is not None]
    races = {r.id: r for r in race_objects if r.id is not None}
    office_ids = {r.office_id for r in race_objects if r.office_id is not None}
    known = {}
    if race_ids:
        known.update(session.connection().execute(
            select(Race.id, Office.type).join(Office, Race.office_id == Office.id)
            .where(Race.id.in_(race_ids))
        ).all())
    office_types = dict(session.connection().execute(
        select(Office.id, Office.type).where(Office.id.in_(office_ids))
    ).all()) if office_ids else {}
    allowed = None
    for candidate in pending:
        kind = known.get(candidate.race_id)
        race = candidate.__dict__.get("race") or races.get(candidate.race_id)
        if kind is None and race is not None:
            office = race.__dict__.get("office")
            kind = office.type if office is not None else office_types.get(race.office_id)
            if kind is None and race.office_id is not None:
                kind = session.connection().execute(select(Office.type).where(Office.id == race.office_id)).scalar()
        if getattr(kind, "value", kind) in OFFICES:
            if allowed is None:
                allowed = approved_paths()
            candidate.photo_url = public_photo(candidate.photo_url, allowed=allowed)

"""Shared atomic-publish helper for every ingestion builder that writes
a real, publicly-served static JSON/GeoJSON file into app/static/data/.

Confirmed-live bug this fixes (code-bug review, 2026-10-05, B06): every
builder previously did a plain `open(path, "w")`, which truncates the
real file in place BEFORE json.dump finishes writing it. A real
concurrent request (routes_map._load_static_json, or a browser's own
direct /static/ fetch) landing in that window can observe an empty or
truncated real file; a build that crashes mid-write leaves that broken
file as the permanently-served version until the next successful run.

Fix: serialize to a real temporary file in the SAME destination
directory first (so the final rename is a same-filesystem, same-volume
operation, not a cross-filesystem copy), then atomically replace the
real destination with os.replace -- confirmed cross-platform atomic
(POSIX rename(2) semantics; on Windows, os.replace specifically (unlike
os.rename) is documented to succeed by atomically overwriting an
existing destination rather than raising). A reader either sees the
complete prior file or the complete new one, never a partial write. A
failure before the final os.replace leaves the prior real file
untouched -- last-good data is preserved automatically, not just on
purpose in caller code.
"""
from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path
from typing import Any


def _upgrade_portraits(data: Any) -> Any:
    """Point photo references at manifest-approved cutouts (see portrait_manifest.upgrade_refs). Never blocks a publish: any failure leaves the data as the builder produced it."""
    try:
        from ingestion import portrait_manifest

        return portrait_manifest.upgrade_refs(data)[0]
    except Exception:
        return data


JSON_SUFFIXES = (".json", ".geojson")


def is_published_data(path: Path) -> bool:
    """True for a file under a static/data directory: one the web server hands to visitors' browsers."""
    parts = path.parts
    return any(parts[i] == "static" and parts[i + 1] == "data" for i in range(len(parts) - 1))


def _without_markup(data: Any) -> Any:
    """Published data never carries an HTML tag (SECURITY_AUDIT.md): the pages write names and notes into their markup, so a tag copied from a scraped
    source page -- Wikipedia's "<i>(withdrawn)</i>", or something hostile -- is removed here, at the one door every builder's output goes through.
    The text itself is kept. Raises nothing of its own: a value it cannot walk is published as the builder produced it."""
    try:
        from app.services.security import neutralize_markup

        return neutralize_markup(data)
    except Exception:
        return data


def _check_shares(data: Any, path: Path) -> Any:
    """Vote shares in a published results file add to 100 (app/services/share_guard.py): a rounding miss is put right in the copy written, anything bigger is
    recorded in data/share_check.json. Never blocks a publish."""
    try:
        import copy

        from app.services import share_guard

        checked = copy.deepcopy(data)
        share_guard.guard(checked, path.name)
        return checked
    except Exception:
        return data


def atomic_write_json(path: Path | str, data: Any, *, ensure_ascii: bool = False) -> None:
    """Writes `data` as JSON to `path` atomically -- see this module's
    own docstring. Raises (and leaves the real prior file at `path`
    untouched) if serialization or the write itself fails."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.parent.name == "data" and path.parent.parent.name == "static" and path.suffix == ".json" and path.name != "portrait_credits.json":
        data = _upgrade_portraits(data)
    if path.suffix in JSON_SUFFIXES and is_published_data(path):
        data = _without_markup(data)
    if path.suffix in JSON_SUFFIXES and is_published_data(path):          # map files carry results too
        data = _check_shares(data, path)
    fd, tmp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=ensure_ascii)
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def _generation_value(name: str, value: Any) -> Any:
    """One file of a generation with the published-data markup rule applied (see `_without_markup`); files that are not JSON pass through."""
    if not name.endswith(JSON_SUFFIXES):
        return value
    try:
        from app.services.security import neutralize_json_bytes, neutralize_json_text

        if isinstance(value, bytes):
            return neutralize_json_bytes(value)
        if isinstance(value, str):
            return neutralize_json_text(value)
    except Exception:
        return value
    return _check_shares(_without_markup(value), Path(name))


def publish_generation(data_dir: Path | str, group: str, files: dict[str, Any], *, validate=None, meta=None) -> str:
    """Publishes several related static files as ONE generation (CODEBASE_AUDIT.md A23): staged, validated, then activated with a single manifest replacement, so a
    request never sees new geometry with old results. `files` maps a file name under `data_dir` to its content (JSON-serializable value, str or bytes).

    The plain files in `data_dir` are then refreshed (each atomically) as a compatibility copy for code that still reads the directory directly, and for
    the template's content-version hashes; the web server itself answers /static/data/<file> from the active generation. Raises PublishError, leaving the previous
    generation (and the plain files) untouched, if staging or validation fails."""
    from app.services.data_generations import GenerationStore

    data_dir = Path(data_dir)
    files = {name: _generation_value(name, value) for name, value in files.items()}       # the generation copy is the one the web server answers with
    generation = GenerationStore(data_dir).publish(group, files, validate=validate, meta=meta)
    for name, value in files.items():
        target = data_dir / name
        if isinstance(value, bytes):
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".{target.name}.{generation}.tmp")
            tmp.write_bytes(value)
            os.replace(tmp, target)
        elif isinstance(value, str):
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(f".{target.name}.{generation}.tmp")
            tmp.write_text(value, encoding="utf-8")
            os.replace(tmp, target)
        else:
            atomic_write_json(target, value)
    return generation

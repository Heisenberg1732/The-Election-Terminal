"""Loads Israel's per-locality (or per-polling-station) results from a CSV saved by hand in data/israel_cec_manual/, for election night when the CEC's own site and data.gov.il cannot be fetched from this
machine (they answered 404 / geo-blocked here). The file is the CEC's own export, in the same column layout its data.gov.il per-locality and per-ballot-box datasets use:

    שם ישוב, סמל ישוב, [קלפי,] בזב, מצביעים, פסולים, כשרים, <one column per list letter ...>

(`קלפי`, the polling-station number, is present only in a per-station file.) A per-station file is summed up per locality; the list letters are named from the "electoral symbols" table on the Wikipedia
page of the election (the letters the CEC assigned each list). Nothing here invents a number: a locality row that does not add up (valid + invalid more than ballots cast) is rejected by the same strict
parser the live feed uses, and a letter with no known list is carried as unresolved votes. The result feeds exactly what the live CEC feed feeds: the national count, the call label, and -- by where each
locality is -- the district shading.

CSV and XLSX exports are supported. Register an export with this module's CLI
to verify its election/source and write an atomic manifest. Current source times
are compared as timezone-aware instants. Legacy unregistered CSVs remain readable
by this parser but are not promoted by the automatic collector.
"""
from __future__ import annotations

import csv
import argparse
import hashlib
import io
import json
import re
import zipfile
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from app.services import israel_cec_client as cec
from ingestion.atomic_write import atomic_write_json

ROOT = Path(__file__).resolve().parent.parent
MANUAL_DIR = ROOT / "data" / "israel_cec_manual"
STATION_COLUMN = "קלפי"
SUMMED = (cec.COL_ELIGIBLE_VOTERS, cec.COL_VOTES_CAST, cec.COL_DISQUALIFIED, cec.COL_VALID_VOTES)
# columns that describe a row but are not a list's votes (and not summed as such)
EXTRA_NON_PARTY = {STATION_COLUMN, "סמל ועדה", "ברזל", "ריכוז", "שופט", "_id"}
HEBREW_SYMBOL = re.compile(r"\{\{Script/Hebrew\|([^}|]+)\}\}")
MAX_BYTES = 32 * 1024 * 1024
MAX_ROWS = 30000


def parse_timestamp(value: str | None) -> datetime | None:
    """Compare instants, not ISO strings with potentially different offsets."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.utcoffset() is None:
            raise ValueError("timezone required")
        return parsed.astimezone(timezone.utc)
    except (ValueError, TypeError, AttributeError):
        raise cec.CecSchemaError(f"invalid offset-aware as-of time: {value!r}") from None


def parse_list_symbols(wikitext: str) -> dict[str, str]:
    """{letters: list name} from the "electoral symbols" table of the election's Wikipedia page ("Submitted parties": a name cell then the Hebrew letters)."""
    start = wikitext.find("=== Submitted parties ===")
    if start < 0:
        return {}
    end = wikitext.find("\n=== ", start + 10)
    out: dict[str, str] = {}
    for block in wikitext[start:end if end > 0 else start + 12000].split("\n|-"):
        symbol = HEBREW_SYMBOL.search(block)
        if not symbol:
            continue
        cells = [line[1:].strip() for line in re.split(r"\n(?=\|)", block.strip("\n")) if line.startswith("|")]
        names = [c for c in cells if c and not c.lstrip().startswith(("style", "{{Script")) and "Script/Hebrew" not in c]
        if not names:
            continue
        label = re.sub(r"\[\[(?:[^|\]]*\|)?([^\]]*)\]\]", r"\1", names[0])
        label = re.sub(r"<[^>]+>|\{\{[^{}]*\}\}|''+", "", label).strip()
        if label:
            out[symbol.group(1).strip()] = label
    return out


def _read_rows(path: Path) -> list[dict]:
    if path.stat().st_size > MAX_BYTES:
        raise cec.CecSchemaError("export exceeds size limit")
    return read_export_bytes(path.read_bytes(), path.name)


def read_export_bytes(raw: bytes, filename: str = "export.csv") -> list[dict]:
    """Read bounded CSV/XLSX exports; HTML challenges are never vote data."""
    if len(raw) > MAX_BYTES:
        raise cec.CecSchemaError("export exceeds size limit")
    if raw.startswith(b"PK") or filename.lower().endswith(".xlsx"):
        from openpyxl import load_workbook

        try:
            with zipfile.ZipFile(io.BytesIO(raw)) as archive:
                if sum(i.file_size for i in archive.infolist()) > MAX_BYTES * 4:
                    raise cec.CecSchemaError("expanded workbook exceeds size limit")
            workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=True)
            try:
                if workbook.active.max_column and workbook.active.max_column > 200:
                    raise cec.CecSchemaError("too many export columns")
                matrix = workbook.active.iter_rows(values_only=True)
                header = next(matrix, ())
                if len(header) > 200:
                    raise cec.CecSchemaError("too many export columns")
                names = [str(v or "").strip() for v in header]
                rows = []
                for values in matrix:
                    if not any(v is not None for v in values):
                        continue
                    rows.append(dict(zip(names, values)))
                    if len(rows) > MAX_ROWS:
                        raise cec.CecSchemaError("too many export rows")
            finally:
                workbook.close()
        except (zipfile.BadZipFile, KeyError, ValueError, OSError) as exc:
            raise cec.CecSchemaError(f"invalid XLSX export: {exc}") from None
        _validate_headers(names)
        return rows
    head = raw[:400].lstrip(b"\xef\xbb\xbf \r\n\t").lower()
    if head.startswith((b"<", b"{", b"[")):
        raise cec.CecSchemaError(f"{filename}: this is a web page or JSON, not a CSV (an access challenge saved in place of the export?)")
    for encoding in ("utf-8-sig", "cp1255"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise cec.CecSchemaError(f"{filename}: not UTF-8 or Windows-1255 text")
    first = text.splitlines()[0] if text else ""
    delimiter = max((",", ";", "\t"), key=first.count)
    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    names = [str(k or "").strip() for k in (reader.fieldnames or [])]
    _validate_headers(names)
    rows = []
    for row in reader:
        if None in row or any(v is None for v in row.values()):
            raise cec.CecSchemaError("export row has a different number of columns")
        rows.append({k.strip(): v for k, v in row.items()})
        if len(rows) > MAX_ROWS:
            raise cec.CecSchemaError("too many export rows")
    return rows


def _validate_headers(names: list[str]) -> None:
    required = {cec.COL_LOCALITY_NAME, cec.COL_LOCALITY_CODE, *SUMMED}
    if len(names) != len(set(names)) or not required.issubset(names):
        raise cec.CecSchemaError("export lacks unique required locality/count columns")


def parse_export_rows(rows: list[dict]) -> list[cec.LocalityResult]:
    records = _to_locality_records(rows)
    records = [{k: v for k, v in rec.items() if k not in EXTRA_NON_PARTY} for rec in records]
    return cec._parse_locality_records(records)


def _strict_count(value, where: str) -> int:
    """A vote count: digits (with optional thousands commas) only. A fractional or textual figure is an error, never truncated."""
    if isinstance(value, float) and value.is_integer():
        value = int(value)
    text = str(value).strip().replace(",", "")
    if not text:
        return 0
    if not re.fullmatch(r"-?\d+", text):
        raise cec.CecSchemaError(f"{where}: {value!r} is not a whole number")
    return int(text)


def _to_locality_records(rows: list[dict]) -> list[dict]:
    """One record per locality: a per-station file (it has the station column) is summed per locality code, a per-locality file passes through. Station identity is checked FIRST: a repeated station, a
    station with no id beside others, or a locality-total row mixed in with that locality's stations would double count, so any of them rejects the file."""
    if not rows:
        return []
    if STATION_COLUMN not in rows[0]:
        return rows
    grouped: dict[str, dict] = {}
    stations: set[tuple[str, str]] = set()
    for row in rows:
        code = str(cec._parse_int(row.get(cec.COL_LOCALITY_CODE), cec.COL_LOCALITY_CODE))
        value = row.get(STATION_COLUMN)
        station = str(value if value is not None else "").strip()         # an identifier, kept as text ("41.1" and "41.10" are different stations)
        if not station:
            raise cec.CecSchemaError(f"locality {code}: a row with no station id in a per-station file (a locality total mixed with its stations?)")
        if (code, station) in stations:
            raise cec.CecSchemaError(f"locality {code}: station {station} appears twice")
        stations.add((code, station))
        for name, value in row.items():
            if name not in (cec.COL_LOCALITY_NAME, cec.COL_LOCALITY_CODE) and name not in EXTRA_NON_PARTY:
                _strict_count(value, f"{code}/{station}/{name}")
        # Validate each station BEFORE summing, so one impossible/negative row
        # cannot be cancelled out by a different station in the same locality.
        cec._parse_locality_records([{k: v for k, v in row.items() if k not in EXTRA_NON_PARTY}])
        record = grouped.setdefault(code, {name: 0 for name in row if name not in (cec.COL_LOCALITY_NAME, cec.COL_LOCALITY_CODE)} | {cec.COL_LOCALITY_NAME: row.get(cec.COL_LOCALITY_NAME), cec.COL_LOCALITY_CODE: code})
        for name, value in row.items():
            if name in (cec.COL_LOCALITY_NAME, cec.COL_LOCALITY_CODE) or name in EXTRA_NON_PARTY:
                continue
            record[name] = int(record.get(name) or 0) + _strict_count(value, f"{code}/{station}/{name}")
    return list(grouped.values())


def _manifest(directory: Path) -> dict | None:
    path = directory / "manifest.json"
    if not path.exists():
        return None
    try:
        result = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(result, dict) or not isinstance(result.get("files"), dict):
            raise ValueError("files must be an object")
        return result
    except ValueError as exc:
        raise cec.CecSchemaError(f"manifest.json is not valid JSON: {exc}") from None


def select_snapshot(directory: Path, knesset_number: int = 26) -> tuple[Path, dict] | None:
    """The file to import and what is known about it. With a manifest.json ({"files": {name: {"election": 26, "asOf": ISO time, "sourceUrl": ..., "sha256": ..., "grain": "station"|"locality"}}}) only
    listed files qualify, each must be this election's and match its recorded hash, and the NEWEST asOf wins -- a file's modification time says nothing about which count it holds. Without a manifest the newest
    file by modification time is used and is marked unverified."""
    files = sorted((p for p in directory.iterdir() if p.is_file() and p.suffix.lower() in (".csv", ".xlsx")), key=lambda p: p.stat().st_mtime, reverse=True) if directory.exists() else []
    if not files:
        return None
    manifest = _manifest(directory)
    if manifest is None:
        return files[0], {"file": files[0].name, "manifest": False, "asOf": None, "grain": None}
    listed = []
    for path in files:
        meta = (manifest.get("files") or {}).get(path.name)
        if meta is None:
            continue
        if not isinstance(meta, dict):
            raise cec.CecSchemaError("manifest file metadata must be an object")
        if meta.get("election") != knesset_number:
            raise cec.CecSchemaError(f"{path.name}: the manifest says election {meta.get('election')}, not {knesset_number}")
        digest = hashlib.sha256(path.read_bytes()).hexdigest()
        if meta.get("sha256") and meta["sha256"] != digest:
            raise cec.CecSchemaError(f"{path.name}: its content does not match the hash in the manifest")
        stamp = parse_timestamp(meta.get("asOf")) or parse_timestamp(meta.get("retrievedAt"))
        listed.append((stamp or datetime.min.replace(tzinfo=timezone.utc), path, {**meta, "file": path.name, "manifest": True, "sha256": digest, "method": "manual"}))
    if not listed:
        return None
    listed.sort(key=lambda item: item[0], reverse=True)
    return listed[0][1], listed[0][2]


def load_manual_summary(wikitext: str, directory: Path = MANUAL_DIR, knesset_number: int = 26):
    """A LiveNationalSummary from the selected CSV (None when there is none), with `.source_info` describing it. Raises CecSchemaError for a file that does not parse -- the caller then keeps its last good result."""
    chosen = select_snapshot(directory, knesset_number)
    if chosen is None:
        return None
    path, info = chosen
    rows = _read_rows(path)
    grain = "station" if rows and STATION_COLUMN in rows[0] else "locality"
    if info.get("grain") and info["grain"] != grain:
        raise cec.CecSchemaError("manifest grain does not match export columns")
    localities = parse_export_rows(rows)
    if not localities or sum(loc.valid_votes for loc in localities) <= 0:
        return None                                                     # a header-only file (the site serves one before any votes) or all zeros is not a count
    summary = cec.summarize_national(localities, parse_list_symbols(wikitext), knesset_number)
    return replace(summary, source_info={**info, "grain": grain})


def register_snapshot(path: Path, election: int, source_url: str, as_of: str | None = None, directory: Path = MANUAL_DIR) -> Path:
    """Explicitly identify a browser export; stage it before atomic activation."""
    from app.services.israel_cec_sources import official_url, _check_election_host

    if not official_url(source_url):
        raise cec.CecSchemaError("source URL must identify an official CEC/government resource")
    _check_election_host(source_url, election)
    if path.suffix.lower() not in (".csv", ".xlsx") or path.stat().st_size > MAX_BYTES:
        raise cec.CecSchemaError("use a CSV/XLSX export within the size limit")
    parse_timestamp(as_of)
    raw = path.read_bytes()
    rows = read_export_bytes(raw, path.name)
    localities = parse_export_rows(rows)
    if not localities or not sum(loc.valid_votes for loc in localities):
        raise cec.CecSchemaError("export has no counted party votes")
    digest = hashlib.sha256(raw).hexdigest()
    name = f"cec{election}_{digest[:16]}{path.suffix.lower()}"
    manifest = _manifest(directory) or {"files": {}}
    directory.mkdir(parents=True, exist_ok=True)
    target = directory / name
    temp = directory / (name + ".tmp")
    temp.write_bytes(raw)
    temp.replace(target)
    manifest["files"][name] = {"election": election, "sourceUrl": source_url, "asOf": as_of,
        "retrievedAt": datetime.now(timezone.utc).isoformat(), "sha256": digest,
        "grain": "station" if STATION_COLUMN in rows[0] else "locality", "electionVerified": True}
    atomic_write_json(directory / "manifest.json", manifest)
    return target


def main() -> None:
    parser = argparse.ArgumentParser(description="Register an official browser-downloaded CEC CSV/XLSX for the running updater.")
    parser.add_argument("file", type=Path)
    parser.add_argument("--election", type=int, required=True)
    parser.add_argument("--source-url", required=True)
    parser.add_argument("--as-of", help="Source publication time including timezone; omit if unknown")
    args = parser.parse_args()
    print(register_snapshot(args.file, args.election, args.source_url, args.as_of))


if __name__ == "__main__":
    main()

"""Stage 11 of CODEBASE_AUDIT.md (A14): a reproducible, split dependency graph with the advisory fixes in it, and a vendored D3 so the map does not depend on a CDN.
Static checks on the repository files; the clean-environment install itself is verified by hand (see the stage report)."""
import ast
import hashlib
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def parse_requirements(path: Path) -> dict[str, str]:
    """{normalized name: specifier text} for the non-comment, non-include lines of a requirements/constraints file."""
    out = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        if not line or line.startswith("-"):
            continue
        m = re.match(r"([A-Za-z0-9_.\-]+)(\[[^\]]*\])?\s*(.*)", line)
        out[re.sub(r"[-_.]+", "-", m.group(1)).lower()] = m.group(3)
    return out


def version_tuple(text: str) -> tuple:
    return tuple(int(p) for p in re.findall(r"\d+", text)[:4])


def test_every_direct_dependency_is_pinned_in_the_lock():
    lock = parse_requirements(ROOT / "constraints.txt")
    assert lock, "constraints.txt is empty"
    assert all(spec.startswith("==") for spec in lock.values()), [n for n, s in lock.items() if not s.startswith("==")]
    for name in ("requirements.txt", "requirements-ingestion.txt", "requirements-dev.txt"):
        for dep in parse_requirements(ROOT / name):
            assert dep in lock, f"{dep} (from {name}) is not pinned in constraints.txt"


def test_the_advisory_fixes_are_in_the_lock():
    lock = {n: version_tuple(s) for n, s in parse_requirements(ROOT / "constraints.txt").items()}
    # soupsieve and pypdf (SECURITY_AUDIT.md, 2026-11-22): both parse files fetched from the web -- results pages (beautifulsoup4's selectors) and
    # pollsters' PDF toplines (ingestion/collect_us_polls.py) -- and the older versions could be stalled by a hostile file.
    minimum = {"certifi": "2026.10.19", "urllib3": "2.8.0", "cryptography": "50.0.0", "pillow": "13.0.0", "soupsieve": "4.0.0", "pypdf": "7.2.0"}
    for name, version in minimum.items():
        assert lock[name] >= version_tuple(version), (name, lock[name])


def test_runtime_requirements_cover_what_the_app_imports():
    """Every third-party module imported anywhere under app/ is declared in requirements.txt (or is part of a declared package's own stack)."""
    from importlib.metadata import packages_distributions

    declared = set(parse_requirements(ROOT / "requirements.txt"))
    provided_by_declared = {"starlette", "pandas", "numpy"}              # installed with fastapi / geopandas, imported directly by app code
    # The Metternich voice (app/services/metternich_*.py) imports its speech engines inside functions and checks for them first (`importlib.util.find_spec`), so the site runs
    # without them; they are installed on the machine that speaks, not declared for the image.
    optional_voice_engines = {"edge_tts", "kokoro_onnx", "onnxruntime", "piper"}
    dists = packages_distributions()
    imported = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                imported |= {a.name.split(".")[0] for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                imported.add(node.module.split(".")[0])
    missing = []
    for module in sorted(imported - set(sys.stdlib_module_names) - {"app", "ingestion"} - optional_voice_engines):
        names = {re.sub(r"[-_.]+", "-", d).lower() for d in dists.get(module, [])}
        if not names & (declared | provided_by_declared):
            missing.append(module)
    assert missing == [], missing


def test_the_image_installs_from_the_lock():
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    assert "constraints.txt" in dockerfile and re.search(r"pip install[^\n]*-r requirements\.txt[^\n]*-c constraints\.txt", dockerfile)


# ---- vendored D3 -------------------------------------------------------------------------------------------------------------------------------------------
D3 = ROOT / "app" / "static" / "vendor" / "d3" / "d3.v7.9.0.min.js"


def test_d3_is_vendored_with_its_license_and_recorded_hash():
    readme = (D3.parent / "README.md").read_text(encoding="utf-8")
    digest = hashlib.sha256(D3.read_bytes()).hexdigest()
    assert digest in readme                                             # the recorded hash is the file's actual hash
    assert (D3.parent / "LICENSE").read_text(encoding="utf-8").startswith("Copyright 2010-2023 Mike Bostock")
    assert D3.read_text(encoding="utf-8").startswith("// https://d3js.org v7.9.0")


def test_pages_load_d3_from_the_app_not_a_cdn_and_with_the_matching_integrity_hash():
    import base64

    sri = "sha384-" + base64.b64encode(hashlib.sha384(D3.read_bytes()).digest()).decode()
    for template in ("map.html", "race_polling.html"):
        html = (ROOT / "app" / "templates" / template).read_text(encoding="utf-8")
        assert "unpkg.com" not in html, template
        assert f'src="/static/vendor/d3/d3.v7.9.0.min.js" integrity="{sri}"' in html, template


def test_the_served_d3_file_is_reachable_without_any_external_request():
    from fastapi.testclient import TestClient

    from app.main import app

    response = TestClient(app).get("/static/vendor/d3/d3.v7.9.0.min.js")
    assert response.status_code == 200 and response.content == D3.read_bytes()
    assert "javascript" in response.headers["content-type"]

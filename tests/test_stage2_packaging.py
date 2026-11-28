"""Stage 2 of CODEBASE_AUDIT.md: the container must carry every package the app imports (A04), and the optional boot check must never be able to abort startup (A17).
Docker is not available in the test environment, so the image contract is verified statically from the Dockerfile and .dockerignore."""
import ast
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]


def _imported_local_packages() -> set[str]:
    found = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = [a.name for a in node.names] if isinstance(node, ast.Import) else [node.module or ""] if isinstance(node, ast.ImportFrom) and node.level == 0 else []
            found |= {n.split(".")[0] for n in names if n.split(".")[0] in {"app", "ingestion", "scripts", "tests"}}
    return found


def test_app_really_does_import_ingestion():
    """Guards the next test from being vacuous: `import app.main` fails when the ingestion package is not importable (the audit's simulation)."""
    code = ("import sys\nclass Block:\n    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'ingestion' or name.startswith('ingestion.'):\n            raise ModuleNotFoundError(name)\n"
            "sys.meta_path.insert(0, Block())\nimport app.main\n")
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=300)
    assert out.returncode != 0 and "ingestion" in out.stderr


@pytest.mark.parametrize("package", sorted(_imported_local_packages() - {"app"}))
def test_a04_image_contains_every_package_the_app_imports(package):
    dockerfile = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    ignored = [l.strip() for l in (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith(("#", "!"))]
    assert re.search(rf"^COPY\s+{package}/\s+{package}/", dockerfile, re.M), f"Dockerfile does not COPY {package}/"
    assert f"{package}/" not in ignored and package not in ignored, f".dockerignore excludes {package}/"


def test_a04_image_still_leaves_out_heavy_and_dev_only_content():
    ignored = (ROOT / ".dockerignore").read_text(encoding="utf-8")
    for line in ("tests/", "scripts/", ".env", "ingestion/ak_raw/"):
        assert line in ignored, line                       # scripts/ stays out so the AI boot check cannot run inside the container


def test_a17_failed_boot_check_launch_does_not_raise_or_count_as_a_run(tmp_path, monkeypatch):
    from app.services import boot_check

    prompt = tmp_path / "prompt.md"
    prompt.write_text("check", encoding="utf-8")
    monkeypatch.setattr(boot_check, "PROMPT_FILE", prompt)
    monkeypatch.setattr(boot_check, "MARKER_FILE", tmp_path / "marker")
    monkeypatch.setattr(boot_check, "LOG_DIR", tmp_path / "logs")

    def boom(*args, **kwargs):
        raise FileNotFoundError("claude is not installed")

    monkeypatch.setattr(boot_check.subprocess, "Popen", boom)
    assert boot_check.maybe_trigger_boot_check() is False       # raised FileNotFoundError and aborted startup
    assert not (tmp_path / "marker").exists()                    # a launch that never happened must not start the 20-hour cooldown


def test_a17_successful_launch_still_records_the_run(tmp_path, monkeypatch):
    from app.services import boot_check

    prompt = tmp_path / "prompt.md"
    prompt.write_text("check", encoding="utf-8")
    monkeypatch.setattr(boot_check, "PROMPT_FILE", prompt)
    monkeypatch.setattr(boot_check, "MARKER_FILE", tmp_path / "marker")
    monkeypatch.setattr(boot_check, "LOG_DIR", tmp_path / "logs")
    launched = []
    monkeypatch.setattr(boot_check.subprocess, "Popen", lambda *a, **k: launched.append(a) or object())
    assert boot_check.maybe_trigger_boot_check() is True and launched
    assert (tmp_path / "marker").exists()
    assert boot_check.maybe_trigger_boot_check() is False       # inside the cooldown: not launched twice

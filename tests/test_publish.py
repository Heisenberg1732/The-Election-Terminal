"""The publish command's rules (scripts/server/publish_server.py): live data on the server is never overwritten, the database never touched, and a
publish that leaves the website unhealthy is undone."""
import io
import json
import os
import sys
import tarfile
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts" / "server"))
import publish_server as ps  # noqa: E402


def write(root, path, text, mtime=None):
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    if mtime:
        os.utime(target, (mtime, mtime))


class Site:
    """A laptop folder, a server folder set up from it, and a server object whose restart and health check are recorded instead of run."""

    def __init__(self, tmp_path):
        self.laptop, self.root = tmp_path / "laptop", tmp_path / "server"
        self.restarts, self.healthy = 0, [True]
        self.server = ps.Server(self.root, restart=self._restart, health=lambda root, restarted: self.healthy.pop(0) if self.healthy else True, pip=lambda root: None)
        files = {"app/main.py": "v1", "app/static/js/map.js": "v1", "app/static/data/results.json": "r1", "app/old.py": "old"}
        for path, text in files.items():
            write(self.laptop, path, text)
            write(self.root, path, text, mtime=1_000_000)
        (self.root / "logs").mkdir(parents=True)
        self.publish()                                      # records the starting point

    def _restart(self):
        self.restarts += 1

    def inventory(self):
        hasher = ps.Hasher(self.laptop)
        files = {}
        for path in self.laptop.rglob("*"):
            if path.is_file():
                name = path.relative_to(self.laptop).as_posix()
                files[name] = None if ps.is_data(name) else hasher(name)
        return {"files": files}

    def publish(self, tmp_name="package.tar.gz"):
        plan = self.server.plan(self.inventory())
        package = self.laptop.parent / tmp_name
        with tarfile.open(package, "w:gz") as tar:
            body = json.dumps(plan).encode()
            info = tarfile.TarInfo("plan.json")
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))
            for path in plan["send"]:
                tar.add(self.laptop / path, arcname="files/" + path)
        return plan, self.server.apply(package)

    def read(self, path):
        return (self.root / path).read_text(encoding="utf-8")


@pytest.fixture
def site(tmp_path):
    return Site(tmp_path)


@pytest.mark.parametrize("local, server, base, action", [
    ("a", None, None, "send"), ("a", "a", "z", "same"), ("a", "b", "a", "keep"), ("b", "a", "a", "send"), ("b", "c", "a", "conflict"), ("b", "c", None, "conflict"),
])
def test_three_way_decision(local, server, base, action):
    assert ps.decide(local, server, base) == action


@pytest.mark.parametrize("path", [".env", "scripts/.env.local", "server.env", "data/election.db", "data/election.db-journal", "data/x/copy.sqlite", "../outside.py",
                                  "app/../../x.py", "C:/Windows/x.py", "app\\main.py", "output/report.json", "app/__pycache__/main.pyc",
                                  "data/metternich/anthropic_account.json"])
def test_paths_that_are_never_published(path):
    assert not ps.allowed(path)


def test_laptop_edits_reach_the_server_and_restart_only_for_program_code(site):
    write(site.laptop, "app/static/js/map.js", "v2")
    plan, result = site.publish()
    assert result["ok"] and not result["restarted"] and site.read("app/static/js/map.js") == "v2"
    write(site.laptop, "app/main.py", "v2")
    plan, result = site.publish()
    assert result["ok"] and result["restarted"] and site.restarts == 1 and site.read("app/main.py") == "v2"


def test_live_data_on_the_server_is_not_overwritten(site):
    write(site.root, "app/static/data/results.json", "live from the server")
    plan, result = site.publish()                                     # laptop unchanged
    assert site.read("app/static/data/results.json") == "live from the server" and not plan["conflicts"]
    write(site.laptop, "app/static/data/results.json", "stale laptop run")
    plan, result = site.publish()                                     # both changed
    assert plan["conflicts"] == ["app/static/data/results.json"] and site.read("app/static/data/results.json") == "live from the server"


def test_data_folder_is_only_added_to(site):
    write(site.root, "data/state.json", "server")
    write(site.laptop, "data/state.json", "laptop")
    write(site.laptop, "data/new_boundaries.json", "new")
    plan, result = site.publish()
    assert site.read("data/state.json") == "server" and site.read("data/new_boundaries.json") == "new"


def test_removed_program_files_are_removed_but_data_stays(site):
    (site.laptop / "app/old.py").unlink()
    (site.laptop / "app/static/data/results.json").unlink()
    plan, result = site.publish()
    assert result["ok"] and not (site.root / "app/old.py").exists() and (site.root / "app/static/data/results.json").exists()


def test_unhealthy_publish_is_rolled_back_and_can_be_retried(site):
    write(site.laptop, "app/main.py", "broken")
    write(site.laptop, "app/new.py", "new")
    site.healthy = [False, True]
    plan, result = site.publish()
    assert not result["ok"] and "earlier version" in result["rolled_back"]
    assert site.read("app/main.py") == "v1" and not (site.root / "app/new.py").exists() and site.restarts == 2
    plan, result = site.publish()
    assert result["ok"] and site.read("app/main.py") == "broken"


def test_a_second_publish_at_the_same_time_is_refused(site):
    (site.root / "publish" / "lock").write_text("")
    write(site.laptop, "app/main.py", "v2")
    plan, result = site.publish()
    assert not result["ok"] and site.read("app/main.py") == "v1"


def test_first_publish_leaves_files_the_server_rewrote_since_setup(tmp_path):
    laptop, root = tmp_path / "laptop", tmp_path / "server"
    (root / "logs").mkdir(parents=True)
    write(root, "app/static/data/results.json", "rewritten by the running program", mtime=time.time() + 60)   # newer than the setup marker
    write(root, "app/main.py", "v1", mtime=1_000_000)
    write(laptop, "app/static/data/results.json", "as copied")
    write(laptop, "app/main.py", "v2 edited since setup")
    server = ps.Server(root, restart=lambda: None, health=lambda *a: True, pip=lambda root: None)
    hasher = ps.Hasher(laptop)
    plan = server.plan({"files": {p: hasher(p) for p in ("app/static/data/results.json", "app/main.py")}})
    assert list(plan["send"]) == ["app/main.py"] and not plan["conflicts"]

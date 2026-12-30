"""Publish the project on this laptop to the live website (theelectionterminal.com). Run it only when the owner asks to publish.

    .venv\\Scripts\\python.exe scripts\\publish.py --dry-run          what would change (changes nothing on the website)
    .venv\\Scripts\\python.exe scripts\\publish.py -m "what changed"  check, send to the server, restart if needed, then save to GitHub

Steps: the server is sent what changed (scripts/server/publish_server.py has the rules: live data on the server is never overwritten, the database
never touched) while the quick checks run beside it (changed code compiles, the program imports, security tests and changed tests pass, no keys in
what goes to GitHub) -> only when all checks pass does the server put the files in place -> it checks the website is healthy and puts the old files
back if not -> commit and push main to GitHub.
Options: --only PATH (publish part; no GitHub), --overwrite PATH (replace a file both sides changed), --restart, --no-github, --skip-checks.
"""
from __future__ import annotations

import argparse
import collections
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts" / "server"))
sys.path.insert(0, str(ROOT / "scripts"))
import auto_publish  # noqa: E402
import publish_server as rules  # noqa: E402

HOST = "ovh-terminal"                                  # ~/.ssh/config on this laptop
REMOTE = "C:/ElectionTerminal/publish"
REMOTE_PYTHON = r"C:\ElectionTerminal\.venv\Scripts\python.exe"
SITE = "https://theelectionterminal.com/"
SECRET_PATTERNS = {
    "private key": rb"-----BEGIN (?:RSA |EC |OPENSSH )?PRIVATE KEY-----", "GitHub token": rb"\b(?:ghp|gho|ghs)_[A-Za-z0-9]{36}\b|\bgithub_pat_[A-Za-z0-9_]{60,}",
    "Anthropic/OpenAI key": rb"\bsk-(?:ant-api|proj-)[A-Za-z0-9_\-]{30,}", "AWS key": rb"\bAKIA[0-9A-Z]{16}\b", "Google API key": rb"\bAIza[0-9A-Za-z_\-]{35}\b",
}


class Stop(Exception):
    pass


def say(text: str = "") -> None:
    print(text, flush=True)


def run(command, timeout=600) -> subprocess.CompletedProcess:
    return auto_publish.run_bounded(command, timeout, cwd=ROOT)


def git(*args) -> str:
    result = run(["git", "-c", "core.quotepath=false", *args])
    if result.returncode != 0:
        raise Stop(f"git {args[0]} failed: {result.stderr.strip()[-600:]}")
    return result.stdout


def pending_files() -> list[str]:
    """Files that differ from the last commit (new, changed), as GitHub would receive them."""
    new = git("ls-files", "-z", "--others", "--exclude-standard").split("\0")
    changed = git("diff", "--name-only", "-z", "HEAD").split("\0")
    return sorted({name for name in new + changed if name and (ROOT / name).is_file()})


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def check_code(pending: list[str]) -> str:
    """Changed program files parse (files unchanged since the last publish were checked then)."""
    changed = [f for f in pending if f.startswith(("app/", "ingestion/", "scripts/")) and "ak_raw/" not in f]
    for name in changed:
        if name.endswith(".py"):
            try:
                compile((ROOT / name).read_bytes(), name, "exec")
            except SyntaxError as exc:
                raise Stop(f"Python error in {name} line {exc.lineno}: {exc.msg}")
    node = shutil.which("node")
    if not node:
        return "changed Python compiles (node not found: JavaScript not checked)"
    for name in changed:
        if name.startswith("app/static/js/") and name.endswith(".js"):
            result = run([node, "--check", str(ROOT / name)], timeout=60)
            if result.returncode != 0:
                raise Stop(f"JavaScript error in {name}:\n{result.stderr.strip()[:800]}")
    return "changed code compiles"


def check_import() -> str:
    result = run([sys.executable, "-c", "import app.main"], timeout=180)
    if result.returncode != 0:
        raise Stop("the program does not import:\n" + result.stderr.strip()[-1500:])
    return "program imports"


def check_tests(pending: list[str]) -> str:
    always = ["tests/test_security.py", "tests/test_vote_shares.py"]        # every publish: the site's safety rules, and every list of shares adding to 100
    tests = always + [f for f in pending if re.fullmatch(r"tests/(?:[^/]+/)*test_[^/]+\.py", f) and not f.startswith("tests/browser/") and f not in always]
    for attempt in (1, 2):                       # a test that stalls once (a timing flaw, a busy laptop) gets one more run
        try:
            result = run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "faulthandler_timeout=150", *tests], timeout=180)
            break
        except subprocess.TimeoutExpired:
            if attempt == 2:
                raise Stop("the tests did not finish within 3 minutes, twice: " + " ".join(tests))
            say("  the tests stalled; running them once more")
    if result.returncode != 0:
        raise Stop("tests failed:\n" + "\n".join(result.stdout.strip().splitlines()[-25:]))
    return f"tests pass ({len(tests)} file(s): security, vote shares and anything changed; not the full suite)"


def check_secrets(pending: list[str]) -> str:
    secrets = []
    for env in ROOT.glob(".env*"):
        for line in env.read_text(encoding="utf-8", errors="replace").splitlines():
            key, found, value = line.partition("=")
            if found and len(value.strip()) >= 12 and re.search(r"KEY|TOKEN|SECRET|PASSWORD|DATABASE_URL", key, re.I):
                secrets.append((key.strip(), value.strip().strip("\"'").encode()))
    for name in pending:
        path = ROOT / name
        if path.stat().st_size > 90 * 1024 * 1024:
            raise Stop(f"{name} is too large for GitHub; add it to .gitignore")
        data = path.read_bytes()
        found = [f"the value of {key}" for key, value in secrets if value in data] + [label for label, rx in SECRET_PATTERNS.items() if re.search(rx, data)]
        if found:
            raise Stop(f"possible secret in {name}: {', '.join(found)}")
    return f"no keys found in {len(pending)} changed file(s)"


def check_packages() -> str:
    result = run([sys.executable, "scripts/osv_scan.py", "constraints.txt"], timeout=300)
    if result.returncode != 0 or "0 with unresolved advisories" not in result.stdout:
        raise Stop("package security check:\n" + result.stdout.strip()[-1500:])
    return "packages have no unresolved advisories"


def checks() -> None:
    """All the checks, side by side; the first failure stops the publish."""
    started = time.time()
    say("Checking...")
    pending = pending_files()
    jobs = [lambda: check_code(pending), check_import, lambda: check_tests(pending), lambda: check_secrets(pending)]
    if rules.PIP_FILES & set(pending):
        jobs.append(check_packages)
    with ThreadPoolExecutor(len(jobs)) as pool:
        for done in as_completed([pool.submit(job) for job in jobs]):
            say(f"  [{time.time() - started:4.0f} s] {done.result()}")


# ---------------------------------------------------------------------------------------------------------------------------------------------------------
def inventory(only: list[str]) -> dict:
    hasher = rules.Hasher(ROOT, ROOT / "scripts" / "logs" / "publish_cache.json")
    files = {}

    def take(path: Path):
        name = path.relative_to(ROOT).as_posix()
        if rules.allowed(name) and (not only or any(name == o or name.startswith(o.rstrip("/") + "/") for o in only)):
            files[name] = None if rules.is_data(name) else hasher(name)

    for path in ROOT.iterdir():
        if path.is_file():
            take(path)
    for top in (*rules.CODE_TOPS, "data"):
        for folder, dirs, names in os.walk(ROOT / top):
            dirs[:] = [d for d in dirs if d not in rules.SKIP_DIRS and not (Path(folder, d).relative_to(ROOT).as_posix() + "/").startswith(rules.SKIP_PREFIXES)]
            for name in names:
                take(Path(folder, name))
    hasher.save()
    return {"files": files}


def ssh(command: str, timeout=900) -> str:
    result = run(["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=25", "-o", "ServerAliveInterval=15", HOST, command], timeout=timeout)
    if "PUBLISH-RESULT" not in result.stdout and result.returncode != 0:
        noise = re.compile(r"post-quantum|store now|openssh\.com/pq|CLIXML|^<Objs")
        errors = "\n".join(line for line in (result.stderr + result.stdout).splitlines() if not noise.search(line))
        raise Stop("the server did not accept the command (is it reachable?):\n" + errors[-1200:])
    return result.stdout


def send(*sources: Path) -> None:
    """Copy files into the server's publish folder over one connection (the folder is made the first time)."""
    command = ["scp", "-q", "-o", "BatchMode=yes", "-o", "ConnectTimeout=25", *map(str, sources), f"{HOST}:{REMOTE}/"]
    result = run(command, timeout=1800)
    if result.returncode != 0:
        ssh("New-Item -ItemType Directory -Force -Path C:\\ElectionTerminal\\publish | Out-Null")
        result = run(command, timeout=1800)
    if result.returncode != 0:
        raise Stop("copying to the server failed: " + result.stderr.strip()[-600:])


def helper(arguments: str, timeout: int = 900) -> dict:
    out = ssh(f"{REMOTE_PYTHON} -I C:\\ElectionTerminal\\publish\\publish_server.py {arguments}", timeout=timeout)
    for line in out.splitlines():
        if line.startswith("PUBLISH-RESULT "):
            return json.loads(line.split(" ", 1)[1])
    raise Stop("the server gave no result:\n" + out[-1200:])


def apply_on_server(force_restart: bool) -> dict:
    """Apply the uploaded package. If the connection is lost on the way, the server finishes anyway and leaves its answer in a file: wait for that."""
    number = int(time.time())
    try:
        return helper(f"apply C:\\ElectionTerminal\\publish\\package.tar.gz --id {number}" + (" --restart" if force_restart else ""), timeout=600)
    except (Stop, subprocess.TimeoutExpired):
        say("  connection lost; asking the server what happened...")
    deadline = time.time() + 600
    while time.time() < deadline:
        time.sleep(10)
        try:
            out = ssh(f"Get-Content -Raw C:\\ElectionTerminal\\publish\\result-{number}.json -ErrorAction Stop", timeout=60)
            return json.loads(out[out.index("{"):])
        except (Stop, ValueError, subprocess.TimeoutExpired):
            continue
    raise Stop("the server has not reported a result. Check the website, then run a dry run to see what is still to be sent.")


def describe(plan: dict) -> None:
    sending, deleting = sorted(plan["send"]), sorted(plan["delete"])
    say(f"\nTo send: {len(sending)} file(s). To remove: {len(deleting)}. Kept as the server has them: {plan['kept']}.")
    groups = collections.Counter("/".join(p.split("/")[:3]) if p.startswith(("app/static/", "data/")) else p.split("/")[0] for p in sending)
    for group, count in groups.most_common(15):
        say(f"  {count:5d}  {group}")
    code = [p for p in sending if rules.deletable(p)]
    for path in code[:60]:
        say(f"    send   {path}")
    if len(code) > 60:
        say(f"    ... and {len(code) - 60} more program files")
    for path in deleting[:30]:
        say(f"    remove {path}")
    if plan["conflicts"]:
        say(f"Changed on BOTH the laptop and the server, so the server's copy stays ({len(plan['conflicts'])}):")
        for path in plan["conflicts"][:15]:
            say(f"    {path}")
    say("Restart needed: " + ("yes (about half a minute offline)" if plan["restart"] else "no"))


def save_to_github(message: str) -> None:
    git("add", "-A")
    if run(["git", "diff", "--cached", "--quiet"]).returncode != 0:
        git("commit", "-q", "-m", message)
    git("push", "-q", "origin", "main")
    say("GitHub: saved (main)")


def main() -> int:
    parser = argparse.ArgumentParser(description="Publish this project to theelectionterminal.com")
    parser.add_argument("-m", "--message", default="")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--only", action="append", default=[])
    parser.add_argument("--overwrite", action="append", default=[])
    parser.add_argument("--restart", action="store_true")
    parser.add_argument("--no-github", action="store_true")
    parser.add_argument("--skip-checks", action="store_true")
    options = parser.parse_args()
    github = not (options.no_github or options.only or options.dry_run)
    only = [o.replace("\\", "/") for o in options.only]
    lock = ROOT / "scripts" / "logs" / "publish.lock"
    held = False
    started = time.time()
    background = ThreadPoolExecutor(1)
    try:
        if github and git("branch", "--show-current").strip() != "main":
            raise Stop("this project is not on the main branch")
        if not options.dry_run:                              # one publish at a time from this laptop (by hand and automatic)
            lock.parent.mkdir(parents=True, exist_ok=True)
            if lock.exists() and time.time() - lock.stat().st_mtime > 30 * 60:
                lock.unlink(missing_ok=True)
            try:
                os.close(os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                held = True
            except FileExistsError:
                raise Stop("another publish is already running")
        started_from = None if (options.dry_run or only) else auto_publish.fingerprint()
        listing = inventory(only)
        listing.update(only=only, overwrite=[o.replace("\\", "/") for o in options.overwrite])
        # The checks run while the files are compared and uploaded; the server is told to use them only after every check has passed.
        checking = None if (options.dry_run or options.skip_checks) else background.submit(checks)
        say("Comparing with the server...")
        with tempfile.TemporaryDirectory() as scratch:
            work = Path(scratch)
            (work / "inventory.json").write_text(json.dumps(listing), encoding="utf-8")
            send(ROOT / "scripts" / "server" / "publish_server.py", work / "inventory.json")
            plan = helper("plan C:\\ElectionTerminal\\publish\\inventory.json")
            describe(plan)
            if options.dry_run:
                say("\nDry run: nothing was changed.")
                return 0
            if plan["send"] or plan["delete"] or options.restart:
                package = work / "package.tar.gz"
                with tarfile.open(package, "w:gz", compresslevel=1, format=tarfile.PAX_FORMAT) as tar:
                    body = json.dumps(plan).encode("utf-8")
                    info = tarfile.TarInfo("plan.json")
                    info.size = len(body)
                    tar.addfile(info, io.BytesIO(body))
                    hasher = rules.Hasher(ROOT)
                    for path, entry in plan["send"].items():
                        info = tar.gettarinfo(str(ROOT / path), arcname="files/" + path)
                        data = (ROOT / path).read_bytes()
                        if entry["sha"] and hasher(path) != entry["sha"]:
                            raise Stop(f"{path} changed while publishing. Wait until the edits are finished, then publish again.")
                        info.size = len(data)
                        tar.addfile(info, io.BytesIO(data))
                say(f"\n[{time.time() - started:4.0f} s] sending {package.stat().st_size / 1048576:.1f} MB...")
                send(package)
                if checking:
                    checking.result()                  # raises here if a check failed: nothing has been changed on the server
                for path, entry in plan["send"].items():
                    if entry["sha"] and rules.Hasher(ROOT)(path) != entry["sha"]:
                        raise Stop(f"{path} changed while publishing. Wait until the edits are finished, then publish again.")
                result = apply_on_server(options.restart)
                if not result["ok"]:
                    raise Stop(f"NOT published: {result['message']}. {result.get('rolled_back', '')}")
                say(f"Server: {result['sent']} sent, {result['deleted']} removed, {'restarted' if result['restarted'] else 'no restart'}; website healthy")
                say(f"[{time.time() - started:4.0f} s] live on the website")
                for path in result["skipped"][:10]:
                    say(f"  skipped (the server rewrote it meanwhile): {path}")
            else:
                if checking:
                    checking.result()
                say("\nThe server already has everything.")
        try:
            request = urllib.request.Request(SITE, headers={"User-Agent": "Mozilla/5.0 (publish check)"})
            with urllib.request.urlopen(request, timeout=60) as response:
                say(f"{SITE} answers: {response.status}")
        except OSError as exc:
            say(f"WARNING: {SITE} did not answer from this laptop: {exc}")
        if github:
            save_to_github(options.message or f"Publish {datetime.now():%Y-%m-%d %H:%M}")
        if started_from:
            auto_publish.record_published(started_from)
        say(f"[{time.time() - started:4.0f} s] finished")
        say("\nPublished.")
        return 0
    except Stop as problem:
        say(f"\nSTOPPED: {problem}")
        return 1
    except subprocess.TimeoutExpired as exc:
        say(f"\nSTOPPED: a step took too long ({exc.cmd[0]}).")
        return 1
    finally:
        background.shutdown(wait=True)                 # never leave checks running behind a finished publish
        if held:
            lock.unlink(missing_ok=True)


if __name__ == "__main__":
    sys.exit(main())

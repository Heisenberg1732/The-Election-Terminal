"""Copy the server's secrets from the local .env into the Fly app's secret store, without ever showing them (SECURITY_AUDIT.md, section 5).

    fly auth login                          once, in your browser
    python scripts/push_fly_secrets.py      stages the secrets: they take effect at the next `fly deploy`

Only the names in SERVER_SECRETS are sent. A setting meant for this computer alone (TRUST_LOCAL_NETWORK, TRUSTED_HOSTS, ELECTION_TERMINAL_PUBLIC=0 ...)
can therefore never reach the public server by accident, which a plain `fly secrets import < .env` would allow. The values travel on standard input:
never on a command line (where other programs could read them) and never on the screen.

    --dry-run         say which names would be sent, send nothing (works without being signed in)
    --now             apply at once (restarts the running machines) instead of waiting for the next deploy
    --with-assistant  also send ANTHROPIC_API_KEY (only useful together with METTERNICH_PUBLIC_CHAT=1: visitors' questions then use your paid account)
    --app NAME        the Fly app (default: the one named in fly.toml)
"""
from __future__ import annotations

import argparse
import re
import shutil
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
# What the deployed server reads. FEC_API_KEY: campaign-finance figures. STATSNZ_API_KEY: New Zealand data. AP_ELECTIONS_API_KEY: the licensed results
# feed, if you have one. OPS_TOKEN: opens /api/ops/* to you (sent as an X-Ops-Token header).
SERVER_SECRETS = ("FEC_API_KEY", "STATSNZ_API_KEY", "AP_ELECTIONS_API_KEY", "OPS_TOKEN")
ASSISTANT_SECRETS = ("ANTHROPIC_API_KEY",)


def read_env(path: Path) -> dict[str, str]:
    """NAME -> value for the NAME=value lines of a .env file (comments and blank lines skipped), read the way start_server.bat reads it."""
    values = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.strip() or line.lstrip().startswith("#") or "=" not in line:
            continue
        name, value = line.split("=", 1)
        values[name.strip()] = value
    return values


def select_secrets(env: dict[str, str], *, with_assistant: bool = False) -> dict[str, str]:
    """The entries of `env` that belong on the server: an explicit list of names, and only those that have a value."""
    wanted = SERVER_SECRETS + (ASSISTANT_SECRETS if with_assistant else ())
    return {name: env[name] for name in wanted if env.get(name, "").strip()}


def app_name(config: Path) -> str | None:
    match = re.search(r'^\s*app\s*=\s*["\']([^"\']+)["\']', config.read_text(encoding="utf-8"), re.M)
    return match.group(1) if match else None


def without_values(text: str, secrets: dict[str, str]) -> str:
    """`text` with any secret value blanked, in case the tool ever echoed one back."""
    for value in secrets.values():
        if len(value) >= 6:
            text = text.replace(value, "[hidden]")
    return text


def main() -> int:
    parser = argparse.ArgumentParser(description="Send the server's secrets from .env to the Fly app without showing them.")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--now", action="store_true")
    parser.add_argument("--with-assistant", action="store_true")
    parser.add_argument("--app")
    args = parser.parse_args()

    env_file = ROOT / ".env"
    if not env_file.is_file():
        print("No .env file here: nothing to send.")
        return 1
    secrets = select_secrets(read_env(env_file), with_assistant=args.with_assistant)
    if not secrets:
        print("None of these names has a value in .env:", ", ".join(SERVER_SECRETS))
        return 1
    app = args.app or app_name(ROOT / "fly.toml")
    if not app:
        print("No app name: give one with --app, or set `app = \"...\"` in fly.toml.")
        return 1
    print(f"App: {app}")
    print("Names to send (values are never shown):", ", ".join(secrets))
    skipped = [name for name in SERVER_SECRETS if name not in secrets]
    if skipped:
        print("Not in .env, so not sent:", ", ".join(skipped))
    if args.dry_run:
        print("Dry run: nothing was sent.")
        return 0

    fly = shutil.which("fly") or shutil.which("flyctl")
    if not fly:
        print("The Fly command-line tool is not installed (https://fly.io/docs/flyctl/install/).")
        return 2
    if subprocess.run([fly, "auth", "whoami"], capture_output=True, text=True).returncode != 0:
        print("Not signed in to Fly on this computer. Run `fly auth login` (it opens your browser), then run this again.")
        return 2
    command = [fly, "secrets", "import", "-a", app] + ([] if args.now else ["--stage"])
    payload = "".join(f"{name}={value}\n" for name, value in secrets.items())
    result = subprocess.run(command, input=payload, capture_output=True, text=True)
    output = without_values((result.stdout + result.stderr).strip(), secrets)
    if output:
        print(output)
    if result.returncode != 0:
        print(f"Fly refused (exit {result.returncode}). If it says the app was not found, create it first (`fly apps create {app}`), then run this again.")
        return result.returncode
    print("Done." + ("" if args.now else " The secrets are staged: they take effect at the next `fly deploy`."))
    return 0


if __name__ == "__main__":
    sys.exit(main())

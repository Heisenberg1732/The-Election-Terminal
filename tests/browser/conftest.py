"""Shared fixtures for the real-browser tests: a live server on a spare port (module scoped) and the Chrome location."""
import socket
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"

# The pages are served with a Content-Security-Policy that forbids eval (SECURITY_AUDIT.md), and Playwright evaluates a string predicate --
# page.wait_for_function("...") -- with eval inside the page. So the browsers these tests open ignore the policy by default; the pages need nothing it
# forbids, and tests/browser/test_security_policy.py opens its own with bypass_csp=False to prove that and to check the policy itself.
try:
    from playwright.sync_api import Browser as _Browser
except ImportError:                                      # the browser tests skip themselves when Playwright is not installed
    _Browser = None


def _ignoring_the_policy(method):
    def wrapper(self, *args, **kwargs):
        kwargs.setdefault("bypass_csp", True)
        return method(self, *args, **kwargs)

    wrapper.__wrapped__ = method
    return wrapper


if _Browser is not None and not hasattr(_Browser.new_context, "__wrapped__"):
    _Browser.new_context = _ignoring_the_policy(_Browser.new_context)
    _Browser.new_page = _ignoring_the_policy(_Browser.new_page)


@pytest.fixture(scope="module")
def server():
    existing = os.environ.get("ELECTION_TEST_SERVER_URL")
    if existing:
        yield existing.rstrip("/")
        return
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    proc = subprocess.Popen([sys.executable, "-m", "uvicorn", "app.main:app", "--port", str(port)], cwd=ROOT, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    import urllib.request

    for _ in range(120):
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=5)
            break
        except Exception:
            time.sleep(1)
    else:
        proc.kill()
        pytest.skip("server did not start")
    yield f"http://127.0.0.1:{port}"
    proc.kill()



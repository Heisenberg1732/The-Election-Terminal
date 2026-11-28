"""Downloads the Central Electoral Commission's (CIK) official results for Bulgaria's 19 April 2026 National Assembly election into
data/bg_cik/: the machine-readable open-data export (sections, per-section votes, parties) and the text of each of the 32 constituency
result pages (which carry the seats each party won in that constituency).

results.cik.bg sits behind a Cloudflare check that refuses plain HTTP clients (403), so this drives a real Chrome through Playwright
(pip install playwright; it uses the installed Chrome). Run it once, then ingestion/build_bulgaria_results.py and
build_bulgaria_geometry.py read the cache.

Usage: python -m ingestion.fetch_bulgaria_cik
"""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CACHE = ROOT / "data" / "bg_cik"
BASE = "https://results.cik.bg/pe202604"
CHROME = Path(r"C:\Program Files\Google\Chrome\Application\chrome.exe")
USER_AGENT = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/130.0.0.0 Safari/537.36"


def main() -> None:
    from playwright.sync_api import sync_playwright

    CACHE.mkdir(parents=True, exist_ok=True)
    with sync_playwright() as p:
        launch = {"executable_path": str(CHROME)} if CHROME.exists() else {}
        browser = p.chromium.launch(**launch)
        ctx = browser.new_context(user_agent=USER_AGENT, locale="bg-BG", accept_downloads=True)
        page = ctx.new_page()
        page.goto(f"{BASE}/opendata/index.html", wait_until="networkidle", timeout=90000)
        page.wait_for_timeout(1500)
        # A plain request is refused; a click on a download link from inside the page carries the browser's clearance.
        page.evaluate("() => { const a = document.createElement('a'); a.href = './export.zip'; a.download = 'x.zip'; a.id = 'dl'; document.body.appendChild(a); }")
        with page.expect_download(timeout=300000) as dl:
            page.evaluate("() => document.getElementById('dl').click()")
        zip_path = CACHE / "export.zip"
        dl.value.save_as(str(zip_path))
        with zipfile.ZipFile(zip_path) as z:
            for info in z.infolist():
                if info.filename.startswith("suemg/") or info.is_dir():
                    continue   # the voting-machine files are not needed
                target = CACHE / "csv" / Path(info.filename).name
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(z.read(info))
        for n in range(1, 33):
            page.goto(f"{BASE}/rezultati/{n:02d}.html", wait_until="networkidle", timeout=90000)
            page.wait_for_timeout(800)
            (CACHE / f"mmc_{n:02d}.txt").write_text(page.inner_text("body"), encoding="utf-8")
        browser.close()
    print(f"Saved the CIK export and 32 constituency pages under {CACHE}")


if __name__ == "__main__":
    sys.exit(main())

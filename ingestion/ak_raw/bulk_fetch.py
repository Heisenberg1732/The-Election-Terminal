"""Bulk-download a list of URLs from elections.alaska.gov through a single
Playwright browser session (one WAF-challenge solve, then many fast fetches
reusing the resulting cookies) instead of relaunching a browser per file.

Usage: python bulk_fetch.py manifest.json
manifest.json: [{"url": "...", "out": "filename.pdf"}, ...]
Output files are written next to this script.
"""
import json
import sys
import time
from pathlib import Path
from playwright.sync_api import sync_playwright

OUT_DIR = Path(__file__).parent

with open(sys.argv[1], encoding="utf-8") as f:
    manifest = json.load(f)

with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(
        ignore_https_errors=True,
        user_agent=(
            "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
            "(KHTML, like Gecko) Chrome/124.0.0.0 Safari/537.36"
        ),
    )
    page = context.new_page()
    page.goto("https://www.elections.alaska.gov/", wait_until="networkidle", timeout=60000)
    page.wait_for_timeout(2000)

    ok, failed = 0, []
    for i, item in enumerate(manifest):
        url = item["url"]
        out_path = OUT_DIR / item["out"]
        if out_path.exists() and out_path.stat().st_size > 0:
            ok += 1
            continue
        try:
            resp = context.request.get(url, timeout=30000)
            if resp.ok and len(resp.body()) > 0:
                out_path.write_bytes(resp.body())
                ok += 1
            else:
                failed.append((url, resp.status))
        except Exception as e:
            failed.append((url, str(e)))
        if (i + 1) % 20 == 0:
            print(f"...{i+1}/{len(manifest)}")

    browser.close()

print(f"OK: {ok}/{len(manifest)}")
if failed:
    print(f"FAILED ({len(failed)}):")
    for u, s in failed:
        print(" ", u, s)

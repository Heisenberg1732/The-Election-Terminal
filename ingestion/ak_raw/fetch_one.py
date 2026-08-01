"""Download a single URL through a WAF-bypassing browser context."""
import sys
from pathlib import Path
from playwright.sync_api import sync_playwright

url = sys.argv[1]
out = Path(sys.argv[2])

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
    page.wait_for_timeout(1500)
    try:
        page.goto("https://elections.alaska.gov/", wait_until="networkidle", timeout=60000)
        page.wait_for_timeout(1500)
    except Exception as e:
        print("non-www nav failed (continuing):", e)
    resp = context.request.get(url)
    print(resp.status, resp.headers.get("content-type"))
    if resp.ok:
        out.write_bytes(resp.body())
        print("saved", out, out.stat().st_size, "bytes")
    browser.close()

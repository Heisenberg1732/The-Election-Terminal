"""Fetch a page through a WAF-bypassing browser context and print all
<a href> links found, to discover actual filenames in an archive index.
"""
import sys
from playwright.sync_api import sync_playwright

url = sys.argv[1]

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
        resp = page.goto(url, wait_until="networkidle", timeout=60000)
        print("STATUS:", resp.status if resp else None)
        page.wait_for_timeout(1500)
        links = page.eval_on_selector_all("a", "els => els.map(e => e.href + ' | ' + e.textContent.trim())")
        for l in links:
            print(l)
    except Exception as e:
        print("ERROR:", e)
    browser.close()

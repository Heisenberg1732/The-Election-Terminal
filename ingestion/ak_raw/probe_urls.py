"""Probe candidate URLs on elections.alaska.gov through a real browser
context (to get past the AWS WAF JS challenge) and report status codes.
"""
import sys
from playwright.sync_api import sync_playwright

urls = sys.argv[1:]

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

    for u in urls:
        try:
            resp = context.request.get(u)
            print(u, "->", resp.status, resp.headers.get("content-type"), resp.headers.get("content-length"))
        except Exception as e:
            print(u, "-> ERROR", e)

    browser.close()

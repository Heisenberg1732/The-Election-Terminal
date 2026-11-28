"""Records what the Central Elections Committee's own live results site (votes26.bechirot.gov.il) actually serves, so the live scraper is written against the real thing and not a guess.

The site answers 404 until the CEC puts it up for the vote, and the 2022 site (votes25) blocks automated requests, so its data endpoints cannot be known in advance. When the site is up this loads it in a
real browser (the way the CEC's own page does), keeps every response it makes (JSON and text bodies, with URL, status and size) and the rendered text of the page, under data/israel_cec_capture/<utc time>/.
Nothing here parses or publishes a result; it only records evidence.

  python -m ingestion.israel_cec_capture [--url https://votes26.bechirot.gov.il/] [--wait 15]
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "data" / "israel_cec_capture"
CHROME = r"C:/Program Files/Google/Chrome/Application/chrome.exe"
TEXT_TYPES = ("json", "text", "javascript", "xml", "html")
MAX_BODY = 5 * 1024 * 1024


def capture(url: str, wait_seconds: int) -> Path:
    from playwright.sync_api import sync_playwright

    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    out = OUT / stamp
    out.mkdir(parents=True, exist_ok=True)
    log: list[dict] = []
    with sync_playwright() as p:
        browser = p.chromium.launch(executable_path=CHROME if Path(CHROME).exists() else None)
        page = browser.new_page()

        def on_response(response):
            entry = {"url": response.url, "status": response.status, "type": response.request.resource_type, "content_type": response.headers.get("content-type", "")}
            try:
                if any(t in entry["content_type"] for t in TEXT_TYPES) and entry["type"] in ("xhr", "fetch", "document"):
                    body = response.body()[:MAX_BODY]
                    name = f"{len(log):03d}_" + re.sub(r"[^A-Za-z0-9]+", "_", response.url.split("://", 1)[-1])[:80] + (".json" if "json" in entry["content_type"] else ".txt")
                    (out / name).write_bytes(body)
                    entry["saved_as"] = name
                    entry["bytes"] = len(body)
            except Exception as exc:                                              # a response that cannot be read is recorded as such
                entry["error"] = str(exc)[:120]
            log.append(entry)

        page.on("response", on_response)
        try:
            page.goto(url, timeout=60000, wait_until="networkidle")
        except Exception as exc:
            log.append({"url": url, "error": f"navigation: {str(exc)[:160]}"})
        page.wait_for_timeout(wait_seconds * 1000)
        try:
            (out / "page_text.txt").write_text(page.inner_text("body"), encoding="utf-8")
            (out / "page.html").write_text(page.content(), encoding="utf-8")
        except Exception as exc:
            log.append({"error": f"page text: {str(exc)[:120]}"})
        browser.close()
    (out / "responses.json").write_text(json.dumps(log, ensure_ascii=False, indent=1), encoding="utf-8")
    return out


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--url", default="https://votes26.bechirot.gov.il/")
    parser.add_argument("--wait", type=int, default=15)
    args = parser.parse_args(argv)
    out = capture(args.url, args.wait)
    print(f"recorded to {out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())

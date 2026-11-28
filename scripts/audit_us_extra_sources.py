"""Additional official results portals and independent chamber inventory."""
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
import hashlib
import json
import re

from bs4 import BeautifulSoup
import requests

from ingestion import us_2026_results_sources as sources
from scripts.audit_us_scrapers import OUT


def fetch(label, url):
    record = {"label": label, "url": url, "checked_utc": datetime.now(timezone.utc).isoformat(), "purpose": "portal_evidence_not_readiness"}
    try:
        with requests.get(url, timeout=(5, 18), stream=True) as response:
            chunks, length = [], 0
            cap = 10 * 1024 * 1024 if label == "OH_XML" else 2 * 1024 * 1024
            for chunk in response.iter_content(65536):
                chunks.append(chunk)
                length += len(chunk)
                if length > cap:
                    raise ValueError("audit download cap exceeded")
            payload = b"".join(chunks)
            record.update(status=response.status_code, final_url=response.url, bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest())
            if response.ok:
                (OUT / f"extra_{label}.bin").write_bytes(payload)
                if label == "OH_XML":
                    record["xml_summary"] = sources.summarize_1622_xml(payload)
                elif label == "CT_LIST":
                    record["elections"] = json.loads(payload)
                else:
                    soup = BeautifulSoup(payload, "html.parser")
                    text = soup.get_text(" ", strip=True)
                    record["title"] = soup.title.get_text(strip=True) if soup.title else ""
                    record["test_markers"] = re.findall(r".{0,45}\bTEST\s+RESULTS\b.{0,70}", text, flags=re.I)[:4]
                    if label == "NCSL":
                        tables = []
                        for table in soup.find_all("table"):
                            rows = [[cell.get_text(" ", strip=True) for cell in row.find_all(["td", "th"])] for row in table.find_all("tr")]
                            tables.append(rows)
                        record["tables"] = tables
    except Exception as exc:
        record["error"] = f"{type(exc).__name__}: {exc}"
    return record


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    jobs = [(f"{state}_{i}", url) for state, urls in sources.PORTALS.items() for i, url in enumerate(urls)]
    jobs += [("CT_LIST", "https://ctemspublic.pcctg.net/ng-app/data/Elections.json"),
             ("MN_2026", "https://electionresults.sos.mn.gov/201"),
             ("DE_2026", "https://elections.delaware.gov/results/enr/GE2026.html"),
             ("OH_XML", sources.OHIO_XML_URL),
             ("NCSL", "https://www.ncsl.org/elections-and-campaigns/2026-legislative-races-by-state-and-chamber")]
    evidence = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        pending = {pool.submit(fetch, label, url): label for label, url in jobs}
        for job in as_completed(pending):
            result = job.result()
            evidence.append(result)
            print(result["label"], result.get("status"), result.get("error", ""), flush=True)
            (OUT / "extra_source_checks.json").write_text(json.dumps(evidence, indent=2), encoding="utf-8")


if __name__ == "__main__":
    main()

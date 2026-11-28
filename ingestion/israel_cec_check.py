"""Read-only check of the configured official/local Israel result sources.

Run python -m ingestion.israel_cec_check. Does not run the builder or publish
votes. A successful historical API request is not current-election readiness.
"""
import asyncio
import json
import sys

from app.services.israel_cec_sources import collect


async def main() -> None:
    summary, attempts = await collect(26, "")
    print(json.dumps({"election": 26, "attempts": attempts,
        "selected": {"source": summary.source_info, "validVotes": summary.valid_votes,
                     "localities": len(summary.localities)} if summary else None}, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    asyncio.run(main())

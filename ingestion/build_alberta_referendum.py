"""Builds the real, scheduled 2026 Alberta referendums record -- October
19, 2026, genuinely upcoming as of this build (2026-10-06); no results
exist yet, and none are fabricated here (see UPCOMING status below).

Source: the English Wikipedia "2026 Alberta referendums" article (infobox
+ "Questions" section), itself sourced to the real Government of Alberta
orders-in-council (O.C. 109/2026, O.C. 110/2026, both March 31, 2026,
posing the real 9 original questions) and Premier Danielle Smith's real
May 21, 2026 announcement of the real 10th (independence) question --
confirmed live 2026-10-06. Exact real ballot question wording is quoted
verbatim from that article's own "Non-constitutional questions",
"Constitutional questions", and "Independence question" sections -- never
paraphrased, since a referendum's own exact wording is the thing being
voted on.

Each of the 10 real questions is its own real, separate ballot (not a
single combined vote) -- confirmed by the same article's own "Each
question will be on its own individual ballot" sourced to a real June 8,
2026 Canadian Press report.

Usage:
  python -m ingestion.build_alberta_referendum
"""
from __future__ import annotations

import json
from pathlib import Path

STATIC_DATA_DIR = Path(__file__).resolve().parent.parent / "app" / "static" / "data"
OUT_PATH = STATIC_DATA_DIR / "alberta_referendum.json"

REFERENDUM_DATE = "2026-10-19"
SOURCE_URL = "https://en.wikipedia.org/wiki/2026_Alberta_referendums"
ANNOUNCEMENT_NOTE = (
    "Announced by Premier Danielle Smith in two stages: the first 9 questions on "
    "February 19, 2026, and a 10th (independence) question on May 21, 2026. "
    "Authorized by Orders in Council O.C. 109/2026 and O.C. 110/2026 (March 31, 2026) "
    "under Alberta's Referendum Act. The 5 non-constitutional questions are "
    "non-binding on the government; results of all 10 were not yet known as of this "
    "build (2026-10-06) -- the vote is genuinely upcoming."
)

QUESTIONS = [
    {
        "number": 1,
        "category": "NON_CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta taking increased control over "
            "immigration for the purposes of decreasing immigration to more sustainable "
            "levels, prioritizing economic migration and giving Albertans first priority "
            "on new employment opportunities?"
        ),
    },
    {
        "number": 2,
        "category": "NON_CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta introducing a law mandating that "
            "only Canadian citizens, permanent residents and individuals with an "
            "Alberta-approved immigration status will be eligible for provincially-funded "
            "programs, such as health care, education and other social services?"
        ),
    },
    {
        "number": 3,
        "category": "NON_CONSTITUTIONAL",
        "text": (
            "Assuming that all Canadian citizens and permanent residents continue to "
            "qualify for social support programs as they do now, do you support the "
            "Government of Alberta introducing a law requiring all individuals with a "
            "non-permanent legal immigration status to reside in Alberta for at least 12 "
            "months before qualifying for any provincially-funded social support programs?"
        ),
    },
    {
        "number": 4,
        "category": "NON_CONSTITUTIONAL",
        "text": (
            "Assuming that all Canadian citizens and permanent residents continue to "
            "qualify for public health care and education as they do now, do you support "
            "the Government of Alberta charging a reasonable fee or premium to individuals "
            "with a non-permanent immigration status living in Alberta for their and their "
            "family's use of the healthcare and education systems?"
        ),
    },
    {
        "number": 5,
        "category": "NON_CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta introducing a law requiring "
            "individuals to provide proof of citizenship, such as a passport, birth "
            "certificate, or citizenship card, to vote in an Alberta provincial election?"
        ),
    },
    {
        "number": 6,
        "category": "CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta working with the governments of "
            "other willing provinces to amend the Canadian Constitution to have "
            "provincial governments, and not the federal government, select the justices "
            "appointed to provincial King's Bench and Appeal courts?"
        ),
    },
    {
        "number": 7,
        "category": "CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta working with the governments of "
            "other willing provinces to amend the Canadian Constitution to abolish the "
            "unelected federal Senate?"
        ),
    },
    {
        "number": 8,
        "category": "CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta working with the governments of "
            "other willing provinces to amend the Canadian Constitution to allow provinces "
            "to opt out of federal programs that intrude on provincial jurisdiction such as "
            "health care, education, and social services, without a province losing any of "
            "the associated federal funding for use in its social programs?"
        ),
    },
    {
        "number": 9,
        "category": "CONSTITUTIONAL",
        "text": (
            "Do you support the Government of Alberta working with the governments of "
            "other willing provinces to amend the Canadian Constitution to better protect "
            "provincial rights from federal interference by giving a province's laws "
            "dealing with provincial or shared areas of constitutional jurisdiction "
            "priority over federal laws when the province's laws and federal laws "
            "conflict?"
        ),
    },
    {
        "number": 10,
        "category": "INDEPENDENCE",
        "text": (
            "Should Alberta remain a province of Canada or should the Government of "
            "Alberta commence the legal process required under the Canadian Constitution "
            "to hold a binding provincial referendum on whether or not Alberta should "
            "separate from Canada?"
        ),
    },
]


def build_and_write_all() -> None:
    referendum_json = {
        "status": "UPCOMING",
        "date": REFERENDUM_DATE,
        "sourceUrl": SOURCE_URL,
        "note": ANNOUNCEMENT_NOTE,
        # `results` stays null until a question's real count is published;
        # then {"yesVotes": int, "noVotes": int} -- the UI computes shares and
        # the pass/fail call from those, never from placeholders.
        "questions": [{**q, "results": None} for q in QUESTIONS],
    }
    STATIC_DATA_DIR.mkdir(parents=True, exist_ok=True)
    with open(OUT_PATH, "w", encoding="utf-8") as f:
        json.dump(referendum_json, f, ensure_ascii=False, indent=2)
    print(f"Wrote {OUT_PATH} ({len(QUESTIONS)} real ballot questions)")


if __name__ == "__main__":
    build_and_write_all()

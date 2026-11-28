"""Poll Grading pages and read-only JSON (improvements.txt 2026-10-22 plan, sections 10-11). Registered BEFORE routes_map's router in app/main.py so '/polls/grading' is never
captured by the dynamic '/polls/{race_id}' route. Everything here reads the active published rating version; no fitting, scraping or network happens in a request."""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import JSONResponse
from sqlalchemy.orm import Session
from starlette.requests import Request

from app.api.routes_map import templates
from app.db import get_db
from app.services import pollster_grading_service as grading
from app.services import pollster_ratings as ratings

router = APIRouter()

def _page(value: str | None) -> int:
    return int(value) if value and value.isdigit() else 1


def _clean(**kw) -> dict:
    return {k: v for k, v in kw.items() if v not in ("", None, 1)}


@router.get("/polls/grading")
def poll_grading_directory(request: Request, q: str = "", sort: str = "grade", page: str | None = None, db: Session = Depends(get_db)):
    data = ratings.directory(db, q=q, sort=sort, page=_page(page))
    return templates.TemplateResponse(request, "poll_grading.html", {
        **data, "grade_meaning": ratings.GRADE_MEANING, "weighting_enabled": ratings.accuracy_weighting_enabled(), "format_pp": ratings.format_pp,
        "format_lean": ratings.format_lean, "lean_word": ratings.lean_word, "page_params": _clean(q=q, sort=sort if sort != "grade" else ""),
        "q": q, "sort": sort if sort in ratings.SORTS else "grade", "sort_options": ratings.SORT_OPTIONS,
    })


@router.get("/polls/grading/{pollster_id}")
def poll_grading_detail(request: Request, pollster_id: str, page: str | None = None, db: Session = Depends(get_db)):
    data = ratings.detail(db, pollster_id, page=_page(page))
    if data is None:
        raise HTTPException(status_code=404, detail="Unknown pollster")
    return templates.TemplateResponse(request, "poll_grading_detail.html", {
        **data, "ballot_labels": ratings.BALLOT_LABELS, "grade_meaning": ratings.GRADE_MEANING, "format_pp": ratings.format_pp, "format_lean": ratings.format_lean,
        "lean_word": ratings.lean_word, "page_params": {}, "method_version": grading.METHOD_VERSION,
    })


def _jsonable(row: dict) -> dict:
    return {k: (v.isoformat() if hasattr(v, "isoformat") else v) for k, v in row.items()}


@router.get("/api/poll-grading")
def poll_grading_api(q: str = "", sort: str = "grade", page: str | None = None, db: Session = Depends(get_db)):
    data = ratings.directory(db, q=q, sort=sort, page=_page(page))
    version = data["version"]
    return JSONResponse({
        "version": None if version is None else {"id": version.id, "cutoff": version.cutoff.isoformat(), "method_version": version.method_version, "data_note": version.data_note},
        "total": data["total"], "page": data["page"], "pages": data["pages"], "rows": [_jsonable(r) for r in data["rows"]], "averages": [_jsonable(r) for r in data["averages"]],
        "weighting_enabled": ratings.accuracy_weighting_enabled(),
    })


@router.get("/api/poll-grading-suggest")
def poll_grading_suggest(q: str = "", db: Session = Depends(get_db)):
    """Organizations matching the first letters typed in the Poll Grading search box (name + id, best matches first)."""
    return JSONResponse({"q": q, "matches": ratings.suggest(db, q)})


@router.get("/api/poll-grading/{pollster_id}")
def poll_grading_detail_api(pollster_id: str, page: str | None = None, db: Session = Depends(get_db)):
    data = ratings.detail(db, pollster_id, page=_page(page))
    if data is None:
        raise HTTPException(status_code=404, detail="Unknown pollster")
    return JSONResponse({
        "pollster": {"id": data["pollster"].id, "name": data["pollster"].name, "source": data["pollster"].source, "aapor_roper": data["pollster"].aapor_roper},
        "ratings": [_jsonable(r) for r in data["ratings"]], "total": data["total"], "page": data["page"], "pages": data["pages"], "exclusions": data["exclusions"],
        "polls": [_jsonable({k: v for k, v in p.items() if k not in ("poll_pcts", "actual")}) for p in data["polls"]],
    })


@router.get("/api/poll-grading-lookup")
def poll_grading_lookup(context: str = Query(...), db: Session = Depends(get_db)):
    """{label -> grade/multiplier} for one context (the same batch the aggregates use) -- lets a page show a grade next to a poll without a per-poll query."""
    table, version = ratings.grade_lookup(db, context)
    return JSONResponse({"context": context, "rating_version": version.id if version else None, "labels": table})

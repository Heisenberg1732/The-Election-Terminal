# The Election Terminal

An interactive election-results site (live at https://theelectionterminal.com): a U.S. map that drills from the nation to states, counties, towns and
precincts, plus maps for dozens of other countries' presidential and parliamentary elections, polls, a news ticker and prediction-market odds.
Built with FastAPI, SQLAlchemy and D3.

## Run it

```
python -m venv .venv
.venv\Scripts\pip install -r requirements.txt        # Windows; use .venv/bin/pip elsewhere
.venv\Scripts\python -m uvicorn app.main:app --port 8000
```

Open http://127.0.0.1:8000. Tests: `pip install -r requirements-dev.txt`, then `pytest`.

## What is in this repository

- `app/`: the web application (API, services, templates, JavaScript, CSS).
- `app/static/data/`: the generated map data the pages load (boundaries, results, candidate lists, population grid). Tracked so a clone shows working maps.
- `ingestion/`: the scripts that build that data and fill the database from official sources.
- `scripts/`: publishing, checks and server tooling. `tests/`: the test suite.
- `CLAUDE.md` is the project's working rulebook; the `*_AUDIT.md` files record how individual areas were checked.

## What is not in this repository

- **The database (`data/election.db`) and the raw source downloads (about 24 GB).** They are too large for GitHub. `app/db.py` creates an empty
  SQLite database on first start; the `ingestion/` scripts (for example `python -m ingestion.build_us_2028`, then the loaders it names) fill it from
  each source. Without a database the map pages still draw from `app/static/data`, but county-level and live U.S. results will be empty.
- **Secrets.** API keys live in a local `.env` (not committed) and the host's secret store, never in the repository.

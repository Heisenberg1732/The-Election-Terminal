# Refreshing the dependency lock

`constraints.txt` pins every package (direct and transitive) the tests ran against. `requirements.txt` is what the image installs, `requirements-ingestion.txt` adds the data
builders, `requirements-dev.txt` adds pytest and ruff.

1. Create a clean virtualenv at a SHORT path (Windows long-path limits break some wheels): `python -m venv C:\v11`.
2. Install with the current lock to confirm it still resolves: `pip install -r requirements-dev.txt -c constraints.txt` then `pip check`.
3. To move a package, change its pin in a scratch copy of the lock, reinstall, run the full suite (`pytest -q`, including `tests/browser`), then write
   `pip freeze` (with the header comment) back to `constraints.txt`. Treat major-version bumps (SQLAlchemy 2.1, pandas 3.1, shapely 2.2, ...) as their own change.
4. Check advisories for the new set: `https://api.osv.dev/v1/querybatch` with each `name==version` (ecosystem PyPI) and record any unfixed one that is reachable.
5. `tests/test_stage11_dependencies.py` fails if a direct dependency is not pinned, a security floor is missing, or the Dockerfile stops using the lock.

Known advisory exceptions: none open at the time of writing (2026-10-22).

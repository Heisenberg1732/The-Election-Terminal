# AGENTS.md -- The Election Terminal

Read `CLAUDE.md` in this folder in full before making changes: its instructions apply to every coding assistant, not only Claude.

## Publishing (when the owner says "publish")
Follow "Publishing to the live website" in `CLAUDE.md`:

1. `.venv\Scripts\python.exe scripts\publish.py --dry-run` and check the list: make sure nothing in it is unfinished.
2. `.venv\Scripts\python.exe scripts\publish.py -m "what changed"`
3. Report the result as printed. If it stops, report why; do not skip checks or overwrite server files unless the owner asks.

Publishing needs network access and the owner's SSH key, so ask to run it outside the sandbox. Never publish unless asked.

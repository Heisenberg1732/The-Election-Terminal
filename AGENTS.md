# AGENTS.md -- The Election Terminal

Read `CLAUDE.md` in this folder in full before making changes: its instructions apply to every coding assistant, not only Claude.

## Your changes go live automatically
A scheduled task publishes this project to theelectionterminal.com within about a minute of your work ending (it waits while an assistant task is in
progress, but still mark your work, and run `done` as soon as you finish: the publish waits for it). Keep test files under `tests/` quick.
So, for every task that edits files:

1. **Before your first edit:** `.venv\Scripts\python.exe scripts\auto_publish.py busy assistant`
2. Make the change and test it. Never leave the program half-changed or broken.
3. **When finished and tested:** `.venv\Scripts\python.exe scripts\auto_publish.py done assistant`
4. If you stop with the work unfinished, or the owner wants to review first: `.venv\Scripts\python.exe scripts\auto_publish.py pause`, and say so.
   (`resume` turns it on again.)

A "busy" mark expires after 45 minutes: run the `busy` command again during longer work.

## Publishing by hand (only if the owner asks to publish right now)
Follow "Publishing to the live website" in `CLAUDE.md`: `scripts\publish.py --dry-run`, then `scripts\publish.py -m "what changed"`.
It needs network access and the owner's SSH key, so ask to run it outside the sandbox. Do not skip checks or overwrite server files unless asked.

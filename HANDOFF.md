# The Election Terminal — handoff for a new chat

Written 2026-12-30, at the end of a chat that ran from 2026-12-10. It replaces the handoff of 2026-11-09 (still in git).

**Read order:** `CLAUDE.md` (loads by itself; the authoritative rules — **where this file and `CLAUDE.md` disagree, `CLAUDE.md` wins**), the memory index (loads by
itself), then this file. This file holds only what those two do not: where things stand, how the owner works, and what to watch out for.

**A new chat is meant to be quick.** The owner starts one so that the program is not read through again: rely on `CLAUDE.md`, this file and memory, and open only the
code the request needs.

## 1. Where things stand

<!-- STATUS -->
**The percentage fix (the last request) is LIVE** (published and checked on the live site, 30 December): the Serbian presidential result reads 87.13 + 8.63 + 4.24 = 100,
Peru's, Colombia's and a U.S. Senate list total 100, and the German constituency and British Columbia files add up. Both server corrections have been run. Nothing from that
request is waiting.
<!-- /STATUS -->

- **Auto-publish is ON again** (30 December, at the owner's "go ahead"). Saved program changes go live by themselves, and each full publish commits and pushes `main`.
- It had been paused since 12 December only so that a restart could not hit the site during Louisiana's count. The certified-results work held back with it is now
  live: the server stores certified totals by itself, three states an hour (`data/certified_results_status.json` there). IL refuses the server.
  Massachusetts was applied by hand the same day (restoring James McGovern's official 234,345, which a Wikipedia box had overwritten on 15 December, and
  Markey's winner flag): the hourly job waits for Massachusetts to be recorded as certified.
- The GitHub repository (`Heisenberg1732/The-Election-Terminal`) is **public** (the owner's choice, 9 December): whatever a publish commits can be read by anyone.
- Data files that both the laptop and the server rewrite are listed by every publish as "Changed on BOTH": the server's copy stays, which is correct.

## 2. The program in brief

A public election map and results site, **theelectionterminal.com**: U.S. national map → state → county / town / district → vote shares, votes and % reporting; about 60
countries on a world map with the same drill-down; polls, calendar, ticker, data maps, broadcast tools for election nights.

- **Stack:** FastAPI + SQLite (`data/election.db`), vanilla JS + **D3 SVG (not Leaflet)**, Jinja2. No AP feed: ~20 free and scraped providers behind `ResultsProvider`.
- **Big files:** `app/static/js/map_app.js` (~39k lines, the whole map UI) and `app/api/routes_map.py`. Search them; never read them whole. Both use **CRLF** line endings.
- **Data:** U.S. results in the database; other countries mostly as static files in `app/static/data/`, written only through `ingestion/atomic_write.py`.
- **Live server:** a Windows machine, `ssh ovh-terminal`, code in `C:\ElectionTerminal`. A database change made here has to be run again there. Live data belongs to the
  server. Do not run heavy queries on its database (18 million result rows).
- **Sibling projects:** The Judicial Terminal and The Monetary Terminal (see memory).

## 3. The owner's standards — follow these without being told

**Look and behaviour**
- No new pages, panels or controls unless asked. Copy the existing pattern: presidential → **Brazil**; single-member parliament → **New Zealand**; multi-member →
  **Spain** (both chambers); nationwide list → **Israel** (use the `presidential-election` / `parliamentary-election` skills and their parity checks).
- The U.S. map is the reference for every other country. The flat map is the reference for the 3D map (water, borders, colours, hover cards).
- Party rows are `Leader Name (ABBR)`, **no full party name underneath**.
- No "Projected" labels, no Cook PVI, no "No votes counted yet" / Election Day waiting lines, no "on the ballot" labels, no 0-change stickers, no "confirmed" label in
  the calendar. Say **"Votes Left"**, not "votes remaining".
- Results maps are shaded by the **leader's share of the vote**, never by margin; pale under 50%; the key lists only bands on screen.
- Upcoming elections: orange constituencies, everybody Wikipedia has as declared, headings "Primary / Statewide / Districtwide / Nationwide Results".
- New things never resize or move the national map. Pins and bubbles never overlap. Seat dots stay inside their own areas.
- City mayor races: every candidate a visibly different colour (only write-ins grey); "Officially nonpartisan" bubble; hold / flip stated like other U.S. races.
- Portraits: real, recent, posed, freely licensed, **face centred**; never a mid-speech shot.
- Dark mode: colours must still read as blue, red and so on. Changes should look animated where the existing views animate. Every interaction under 1 second.
- **Every list of vote shares totals exactly 100.** The owner asked that percentages never have to be raised again.

**Work**
- Never invent a number. "Data unavailable" beats a guess. Official sources over Wikipedia; a site that refuses scripts is not worked around.
- Verify on screen, including the **drilled-in view, hover box and runoff**, not only the national list, before saying it is done. Say what was not checked.
- Headless browsers only. Never close or open the owner's Chrome. No Playwright MCP windows.
- Never `git stash`, `reset`, `checkout` a file, or write a `git show` copy over a working file: months of work exist only on disk.
- Never run `ANALYZE` / `PRAGMA optimize`.
- Do not spawn agents unless asked. Keep the owner posted with short notes during long work; election nights are urgent.
- Replies: plain, short, honest about limits. Use they/them for anyone whose pronouns have not been stated.

**How requests arrive:** many are dictated, so words come through garbled ("MBC" meant NBC; one stray phrase was background audio). Work out the likely meaning; ask only
when the answer changes what you would build. A screenshot or "this" refers to what is on screen. "Go ahead" means finish it, including the server steps.

**Skills:** two out-of-date lines in the `parliamentary-election` skill (full party name, margin shading) were corrected on 30 December. If a skill contradicts §3 or
`CLAUDE.md`, the skill is stale.

## 4. Running and checking

- Interpreter: `.venv\Scripts\python.exe`. Test server: set `BOOT_CHECK_ENABLED=0` (otherwise startup can launch a headless agent that edits files), then
  `python -m uvicorn app.main:app --port 8000`. Stop it by process id.
- After editing JavaScript: `node --check`. Edit the big files with exact old → new replacements and assert each occurs once.
- Some tests run functions cut out of `map_app.js` by name in Node. Adding a helper call to such a function breaks them: add the helper to the test's list.
- Full suite (8 minutes): `python -m pytest tests --ignore=tests/browser`. On 30 December: **3,997 passed, 36 failed**. Two of the failures (Israel tooltip, stage-5
  button guard) happen identically with the live site's `map_app.js`; several others look data- or date-driven, but **they were not all traced**. One of the 36
  (boot check) is caused by setting `BOOT_CHECK_ENABLED=0`. The lint gate reports about 500 errors, nearly all old.
- To check percentages on screen: open each election headless, and for every `.candidate-row` list and hover box add up the shown shares.

## 5. The percentage fix (last request)

"Fix the Serbian presidential percentages … I'd like this to be the only time we have to talk about errors with percentages." The Serbia fix itself went live first.
The wider fix:

- **What was wrong:** shares rounded row by row; blank or spoilt ballots in the base; rows missing (independents, small parties) so lists fell short or were silently
  scaled up; lists cut to the top three with no line for the rest; and real miscounts in source parsing — **the Saxony-Anhalt constituency pages had the two ballots
  swapped (three seats showed the wrong winner)**, Baden-Württemberg dropped rows over source typos, Berlin dropped parties with no local candidate.
- **Guards:** `app/services/vote_shares.py` (server lists), `app/services/share_guard.py` (every results and map file written; problems logged to
  `data/share_check.json`), `app/static/js/share_totals.js` (rounds each painted list and adds "All others X%" to cut lists), `tests/test_vote_shares.py` (run by every
  publish). German constituency lists are worked from votes by `germany_statewide_votes.settle`.
- **Server steps done:** `python -m ingestion.fix_vote_typos --apply`, `python -m ingestion.tidy_shares --apply` (the files it changed are kept in
  `C:\ElectionTerminal\data\backup_shares_2026-12-30`; safe to delete later).
- **A lesson from that run:** the server's British Columbia file lacked the independent candidate in six ridings, and the repair scaled the others up to fill 100. The file
  was rebuilt from Elections BC and the repair now leaves a short list alone. When a share moves by more than a last digit, look for a missing row.
- **Known holes:** Alaska HD-26 primary (~45% "Other votes"), Ohio race 4621 (one candidate's votes unknown). Shares that exclude blank ballots differ slightly from some
  official percentages. Polls are shown as the pollster states them. No promise that it can never recur: new cases are caught and recorded.

## 6. What this chat did (10–30 December)

Louisiana runoffs (scrapers, live night, "Votes Left" estimate, our own race calls and flips for runoffs) · duplicate ballot measures, "60% rule" labels · Algeria
removed · government / opposition tags · municipal results (Wisconsin, Minnesota, Kansas, Nebraska, South Dakota and more states; Delaware and Maryland built then
removed at the owner's request; a check every 2 days) · certified and Wikipedia-checked vote counts · vote-share shading · calendar time zones · dark mode and party
colours · lakes on flat and 3D maps, 3D animations · state hover box wording · Minnesota special election and daily declared-candidate checks · Local Elections maps:
the mayoral elections of the 100 largest cities for 2026, then 2027 and 2028 (live) · Serbia presidential election (scrapers, polls, portraits) · percentages.
Detail for each is in `CLAUDE.md` and the memory notes.

## 7. Open items

- **Nigeria votes 16 January 2027 and its results must be typed in by hand** (no feed exists): enter each official declaration with its source in
  `ingestion/nigeria_declarations.json`, check with `python -m ingestion.build_nigeria_results` (it names rejected entries), and let it publish (no restart; the server picks it up
  within 20 seconds). Polls close 2:30pm WAT (8:30am ET). If no presidential candidate qualifies, a runoff view still has to be built. 3D view: add once
  `ingestion.build_map_population` can fetch its grid (see `CLAUDE.md`).
- NBC stays as the backstop for race calls (owner, 30 December). The removed Algeria map's leftover files were deleted the same day.
- Owner's rule (30 December): an election authority's official final results are what is posted, and that race then has no "votes left" (see `CLAUDE.md`). Wikipedia figures are no
  longer stored. **31 December: 484 of 897 November races (legislatures aside) show official figures** (AL, CO, GA, IL, LA, MA, MN, NC, NE, NM, NY, OR, RI, UT, VA, WA fully; AK, CA,
  IA, KS, KY, MD, MO, WI partly). Still none: AR AZ CT DC DE FL GU HI ID IN ME MI MP MS MT ND NH NJ NV OH OK PA SC SD TN TX VI VT WV WY -- **the next job is a reader in
  `ingestion/certified_readers.py` for each** (SD's site still says "Unofficial"; MT's has no "official" heading; FL's download address answered 500; AZ ME MI NH NV OH TN TX
  refuse scripts). CA, KS, KY, MD wait on retention votes and amendments their readers do not read. A reader for an even-year November does not cover 2027's generals (Kentucky).
  The list on the server: `python -m app.services.certification`.
- Official results are checked automatically (owner, 31 December): each election, U.S. state or country, has an expected date and is looked up daily from it until found
  (`/api/ops/certification`). Countries' figures are not loaded by the check: compare them when one is newly certified.
- The data maps refresh themselves (`app/services/registration_updater.py`; 16 states updated to November/December reports on 31 December). No reader: AZ CO GA IA ME MT NY OH SC TN
  WI WY refuse scripts, the others are not written; the 2025 Census survey was not yet out. The 2027 and 2028 U.S. maps have the data-map menu too (margin, voter registration, demographics); the early voting and swing maps are 2026 only.
- A browser refresh keeps the page (`static/js/view_memory.js`); zoom and pan are not restored.
- Serbia's presidential election (27 December): no runoff expected on the figures held (Saičić 87.13%, 8,296 of 8,307 polling stations, status still "counting" on
  30 December). Final official results and certification are still to come.
- Runoff dates not set for several 2027 / 2028 mayoral races (list in `CLAUDE.md`).
- Missouri municipal results: blocked (no readable source). Oklahoma City mayor is unofficial and by county only.
- Municipal results have honest gaps in Kansas, Nebraska and South Dakota (see `CLAUDE.md`).
- U.S. general vote counts in OH, MI, AZ, TX, ME, TN, NH, NV are still election-night figures (those sites refuse scripts).
- No daily candidate / party check for Canadian provinces, New South Wales, German states or Saarland.

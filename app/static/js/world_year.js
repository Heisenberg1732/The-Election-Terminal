// World-map year selector (2026 / 2027 / 2028).
//
// 2026 is the application's existing election context. 2027 is deliberately an EMPTY shell: the same
// styled world geography (outlines, borders, water, zoom/pan) with no election colors, results, schedules,
// candidates or country-election links -- no 2027 election data has been added. The wording says so; it
// never claims real-world 2027 elections do not exist.
//
// Loaded BEFORE map_app.js (renderWorld and the startup code call the functions below); everything that
// touches map_app.js's own variables (showingWorld, mode, worldGeojson, ...) does so only at call time.
//
// Year is available ONLY on the actual world map (not the U.S. national map, not any country, not Polls).
// The menu starts hidden in base.html and is shown here, centrally, from the view lifecycle.
//
// FUTURE EXTENSION: a later, explicitly authorized 2027 country implementation registers itself with
// registerWorldYearCountry(2027, "ISO3", enterFn) and sets electionContext true for that year in
// WORLD_YEARS. Nothing is registered for 2027 today, and 2026 country maps are never reused for 2027.

const WORLD_YEARS = {
  2026: { electionContext: true },   // the existing world/country election behavior
  2027: { electionContext: false },  // geography only: no election data has been added
  2028: { electionContext: false },  // only the United States is open (Senate, House and governor races)
};
// The existing election context: every country except those registered for a later year lives here, and a bare
// view link (/?office=SENATE, /state/..) belongs to it. Independent of which year the HOME screen opens on.
const BASE_WORLD_YEAR = 2026;

// The year the home screen (the bare "/" world map) opens on: the latest supported year whose 1 January, at LOCAL
// midnight, has passed -- so it becomes 2027 when the viewer's clock reaches 1 January 2027 and stays there
// (2026 remains selectable from the Year menu). Judged each time the page loads.
let worldYearNow = () => new Date();
function worldDefaultYear(now = worldYearNow()) {
  const years = Object.keys(WORLD_YEARS).map(Number).sort((a, b) => a - b);
  let pick = years[0];
  years.forEach((y) => { if (now >= new Date(y, 0, 1)) pick = y; });
  return pick;
}
const WORLD_YEAR_COUNTRIES = {};     // year -> { ISO3: enterFn }, empty by design (see FUTURE EXTENSION)

// entry: { enter(): open that country's map, tooltipHtml(): hover text, color?: fill, featureIds?: ids the world
// geometry uses for it when they differ from the ISO3 code }
function registerWorldYearCountry(year, iso3, entry) {
  (WORLD_YEAR_COUNTRIES[year] = WORLD_YEAR_COUNTRIES[year] || {})[iso3] = entry;
}

// The non-default year a country is registered for (France -> 2027), or null for the 2026 set.
function worldYearCountryHome(iso3) {
  for (const y of Object.keys(WORLD_YEAR_COUNTRIES)) {
    // A "shell" entry (a neutral national map of a country that also keeps its 2026 views) never makes that year the country's only home.
    if (Number(y) !== BASE_WORLD_YEAR && WORLD_YEAR_COUNTRIES[y][iso3] && !WORLD_YEAR_COUNTRIES[y][iso3].shell) return Number(y);
  }
  return null;
}

// May this country's map open in the world year currently showing? A country registered for 2027 opens only in
// 2027; every other country keeps its existing 2026-only behavior.
function worldCountryEntryAllowed(iso3) {
  const home = worldYearCountryHome(iso3);
  return home !== null ? home === worldYear : worldElectionContextAvailable();
}

// "2026" / "2027" are valid; nothing -> the home default (worldDefaultYear); anything else is documented as
// unsupported: it never pretends another year exists, it shows the default world (and the URL is rewritten).
function parseWorldYear(raw) {
  if (raw === null || raw === undefined || raw === "") return { year: worldDefaultYear(), valid: true };
  const n = Number(raw);
  if (Number.isInteger(n) && Object.prototype.hasOwnProperty.call(WORLD_YEARS, n)) return { year: n, valid: true };
  return { year: worldDefaultYear(), valid: false };
}

function worldYearFromLocation() {
  return parseWorldYear(new URLSearchParams(window.location.search).get("year"));
}

// Which year the world map is showing. Bumped (generation) on every switch so a delayed response for the
// previous year can be recognised and dropped.
let worldYear = worldYearFromLocation().year;
let worldYearGeneration = 0;

function worldElectionContextAvailable(year = worldYear) {
  return !!(WORLD_YEARS[year] && WORLD_YEARS[year].electionContext);
}

// The URL that identifies a world view: "/" for the home default year, "/?year=NNNN" for any other.
function worldYearPath(year = worldYear) {
  return year === worldDefaultYear() ? "/" : `/?year=${year}`;
}

// A link into a country / office / state / district under a non-default year is normalized to that year's world
// view: a country registered for that year is kept (and implies the year when none is given); anything else is
// dropped (never a 2026 country shown as 2027, never a 2027 country shown as 2026).
const WORLD_YEAR_VIEW_PARAMS = ["country", "office", "state", "chamber", "district", "race", "election"];

function worldYearNormalizeInitialUrl() {
  const parsed = worldYearFromLocation();
  const url = new URL(window.location.href);
  let changed = false;
  let year = parsed.year;
  const country = url.searchParams.get("country");
  if (!parsed.valid) {            // unsupported year -> the default world, URL corrected
    url.searchParams.delete("year");
    changed = true;
  }
  // A bare view link (office / state / country / district, no year) is a 2026-context link whatever the home
  // default is -- except a country that exists only for a later year (France -> 2027), which implies that year.
  const hasView = WORLD_YEAR_VIEW_PARAMS.some((p) => url.searchParams.has(p)) || /^\/state\//.test(url.pathname);
  if (hasView && !url.searchParams.has("year")) {
    const home = country ? worldYearCountryHome(country) : null;
    year = home || BASE_WORLD_YEAR;
    if (home) { url.searchParams.set("year", String(home)); changed = true; }
  }
  if (year !== BASE_WORLD_YEAR || (country && worldYearCountryHome(country))) {
    if (/^\/state\//.test(url.pathname)) {   // /state/NN?year=2027 -> the world view (server-rendered state page)
      window.location.replace(`/?year=${year}`);
      return "redirect";
    }
    const keepCountry = country && WORLD_YEAR_COUNTRIES[year] && WORLD_YEAR_COUNTRIES[year][country];
    // A later cycle's U.S. state legislature link names its state, chamber and district (state_legislative.js).
    const keepLegislature = keepCountry && country === "USA" && url.searchParams.get("view") === "STATE_LEGISLATIVE";
    WORLD_YEAR_VIEW_PARAMS.forEach((p) => {
      if (p === "country" && keepCountry) return;
      if (keepLegislature && p !== "office") return;
      if (url.searchParams.has(p)) { url.searchParams.delete(p); changed = true; }
    });
    if (url.pathname !== "/") { url.pathname = "/"; changed = true; }
  }
  if (changed) window.history.replaceState(window.history.state, "", url.pathname + url.search + url.hash);
  worldYear = year;
  return "ok";
}

// ---- menu (World map only) ---------------------------------------------------------------------------------

function worldViewActive() {
  return typeof showingWorld !== "undefined" && showingWorld && mode === "national";
}

// One place decides Year-menu visibility (and the election menus' hiding while the empty 2027 shell is up).
function syncWorldYearMenu() {
  const menu = document.getElementById("nav-dropdown-year");
  if (!menu) return;
  const onWorld = worldViewActive();
  // The Year menu is also offered on the NATIONAL overview of the countries that have a 2027 shell (Canada, U.S., UK, Germany, Australia) and on that shell.
  const national = !onWorld && typeof nationalYearView === "function" ? nationalYearView() : null;
  menu.classList.toggle("hidden", !(onWorld || national));
  const shownYear = onWorld ? worldYear : national ? national.year : worldYear;
  const trigger = menu.querySelector(".nav-dropdown-trigger");
  if (trigger) trigger.firstChild.textContent = onWorld || national ? `Year: ${shownYear} ` : "Year ";
  menu.querySelectorAll("[data-world-year]").forEach((a) => {
    const year = Number(a.dataset.worldYear);
    a.classList.toggle("active", year === shownYear);
    // On a country's national map only the years that country has are offered (2028 is the United States only).
    a.classList.toggle("hidden", !!national && year > 2027 && national.iso !== "USA");
  });
  // Election Maps / Data Maps / Polls lead into 2026 election views: not offered in the empty 2027 shell.
  const emptyShell = onWorld && !worldElectionContextAvailable();
  ["national-office-toggle", "nav-dropdown-dataviz"].forEach((id) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("world-empty-hide", emptyShell);
  });
  ["nav-dropdown-polls", "polls-nav-link-country"].forEach((id) => {   // the U.S. Polls dropdown and the original single Polls button used by other countries
    const el = document.getElementById(id);
    if (el) el.classList.toggle("world-empty-hide", emptyShell);
  });
  // The Election Maps button is not offered on the world map in any year (countries open by clicking them there); it returns on every other map.
  const electionMaps = document.getElementById("nav-dropdown-election");
  if (electionMaps) electionMaps.classList.toggle("world-empty-hide", onWorld);
}

function worldYearApply(refreshTicker = true) {
  if (!worldViewActive()) return;
  resetZoom();
  if (typeof worldGeojson !== "undefined" && worldGeojson) renderWorld(worldGeojson, worldLakesGeojson);
  window.tickerScope = "world";                     // today's world news in every year
  window.tickerCountry = "";
  if (refreshTicker && window.refreshTicker) window.refreshTicker();
  syncWorldYearMenu();
}

// Switch the world's year. Same year = no-op (no reload, no history entry).
function setWorldYear(year, { push = true } = {}) {
  if (!WORLD_YEARS[year] || year === worldYear || !worldViewActive()) return;
  ++worldYearGeneration;
  worldYear = year;
  if (push) {
    const url = new URL(window.location.href);
    if (year === worldDefaultYear()) url.searchParams.delete("year"); else url.searchParams.set("year", String(year));
    WORLD_YEAR_VIEW_PARAMS.forEach((p) => url.searchParams.delete(p));  // unrelated params (e.g. remote rooms) stay
    window.history.pushState({ worldYear: year }, "", "/" + url.search);
  }
  worldYearApply();
}

// Browser Back/Forward while on the world map: restore the year in the URL. Returns true when consumed.
function worldYearHandlePopstate() {
  if (!worldViewActive()) return false;
  const parsed = worldYearFromLocation();
  if (parsed.year === worldYear) return false;
  ++worldYearGeneration;
  worldYear = parsed.year;
  worldYearApply();
  return true;
}

// A home page left open over New Year's midnight moves on to the new year by itself. Only the bare "/" world map:
// a year chosen from the menu is in the address (?year=), and every other view stays as it is.
function worldYearRollOver() {
  if (!worldViewActive() || window.location.pathname !== "/" || window.location.search) return;
  if (worldDefaultYear() > worldYear) setWorldYear(worldDefaultYear(), { push: false });
}
window.addEventListener("load", () => {
  window.setInterval(worldYearRollOver, 10000);
  document.addEventListener("visibilitychange", worldYearRollOver);   // a sleeping tab or laptop, woken in the new year
});

// ---- colour by poll closing ----------------------------------------------------------------------------------
// The world map is coloured by the polls alone, never by results (owner, 2027-01-01): orange until the first polls
// of the year close, green/orange stripes while more are still to close, solid green once the last have closed.
// Every paint of a country goes through worldPollFill.
let worldPollCloses = null;        // {year: {ISO3: {first, last, open}}} from /api/world/poll-closes
let worldPollClosesRequest = null;
let worldPollClosesAt = 0;

function fetchWorldPollCloses() {
  if (!worldPollClosesRequest) {
    worldPollClosesAt = Date.now();
    worldPollClosesRequest = fetch("/api/world/poll-closes")
      .then((r) => (r.ok ? r.json() : Promise.reject(r.status)))
      .then((data) => { worldPollCloses = data; })
      .catch(() => { worldPollClosesRequest = null; worldPollClosesAt = 0; });   // the colours already there stay; the next repaint asks again
  }
  return worldPollClosesRequest;
}

// "upcoming" | "mixed" | "closed", or null where no dated election of that country is on file for the year.
function worldPollState(iso3, year = worldYear) {
  const row = worldPollCloses && worldPollCloses[year] && worldPollCloses[year][iso3];
  if (!row) return null;
  const now = worldYearNow().getTime();
  if (now < Date.parse(row.first)) return "upcoming";
  // A U.S. seat still certain to go to a runoff is a poll still to close, whether or not its date is on file.
  const runoffAhead = iso3 === "USA" && year === BASE_WORLD_YEAR && usElectionSummary && usElectionSummary.pending_runoffs > 0;
  return row.open || runoffAhead || now < Date.parse(row.last) ? "mixed" : "closed";
}

function worldPollFill(iso3, otherwise, year = worldYear) {
  const state = worldPollState(iso3, year);
  if (state === "upcoming") return STATUS_COLORS.UPCOMING;
  if (state === "mixed") return MIXED_STATUS_WORLD_MAP_STRIPES;
  if (state === "closed") return PERU_ACCENT_GREEN;
  return otherwise;
}

// The countries with a map in a world year: world geometry id -> ISO code (they differ for France, "X21").
function worldMappedIds(year = worldYear) {
  const ids = {};
  if (worldElectionContextAvailable(year)) {
    [...WORLD_2026_COUNTRIES, ...Object.keys(WORLD_2026_SHELLS)].forEach((iso3) => { ids[iso3] = iso3; });
  } else {
    Object.entries(WORLD_YEAR_COUNTRIES[year] || {}).forEach(([iso3, entry]) => {
      [iso3, ...(entry.featureIds || [])].forEach((id) => { ids[id] = iso3; });
    });
  }
  return ids;
}

// An open world map changes by itself when polls close.
function worldRepaintPolls() {
  if (!worldViewActive()) return;
  if (Date.now() - worldPollClosesAt > 600000) { worldPollClosesRequest = null; fetchWorldPollCloses(); }   // a date added or moved
  const mapped = worldMappedIds();
  let changed = false;
  worldLayer.selectAll("path.country-path").each(function (d) {
    const fill = mapped[d.id] && worldPollFill(mapped[d.id], null);
    if (fill && this.getAttribute("fill") !== fill) { this.setAttribute("fill", fill); changed = true; }
  });
  if (changed) updateNationalLegend();
}
window.addEventListener("load", () => {
  window.setInterval(worldRepaintPolls, 10000);
  document.addEventListener("visibilitychange", worldRepaintPolls);
});

// A late result refresh repaints its country: a 2026 one only while 2026 is showing, a later year's only in its year.
function worldRecolor(iso3, color) {
  const entry = (WORLD_YEAR_COUNTRIES[worldYear] || {})[iso3];
  const base = worldElectionContextAvailable();
  if (!base && !entry) return;
  const ids = [iso3, ...((entry && entry.featureIds) || [])];
  const fill = worldPollFill(iso3, base ? color : entry.color || STATUS_COLORS.UPCOMING);
  worldLayer.selectAll("path.country-path").filter((d) => ids.includes(d.id)).attr("fill", fill);
}

// The empty shell: neutral geography with no election fill, no highlight, no tooltip and no click -- except for
// a country registered for this year (none for 2026's shell logic; France for 2027), which gets its own
// fill (by its poll closing), tooltip and entry. Everything else stays silent.
function worldYearNeutralize(selection) {
  selection
    .classed("country-path-highlight", false)
    .attr("fill", STATUS_COLORS.NO_DATA)
    .on("mousemove", () => { tooltip.style.display = "none"; })
    .on("mouseleave", () => { tooltip.style.display = "none"; })
    .on("click", null);
  // keyed by the world geometry's own feature id (some countries' ids are not their ISO code: France is "X21")
  const mapped = worldMappedIds();
  const entries = WORLD_YEAR_COUNTRIES[worldYear] || {};
  selection.filter((d) => mapped[d.id])
    .classed("country-path-highlight", true)
    .attr("fill", (d) => worldPollFill(mapped[d.id], entries[mapped[d.id]].color || STATUS_COLORS.UPCOMING))
    .on("mousemove", (event, d) => {
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = entries[mapped[d.id]].tooltipHtml();
    })
    .on("click", (event, d) => entries[mapped[d.id]].enter());
}

// ---- wiring --------------------------------------------------------------------------------------------------

document.querySelectorAll("#nav-dropdown-year [data-world-year]").forEach((a) =>
  a.addEventListener("click", (event) => {
    event.preventDefault();
    if (worldViewActive()) setWorldYear(Number(a.dataset.worldYear));
    else if (typeof switchNationalYear === "function") switchNationalYear(Number(a.dataset.worldYear));   // a national overview / shell: same country, other year
  }));

// The lifecycle changes the world layer's visibility / the app layout classes on every view switch: re-check
// the menu then, instead of depending on any one click path.
{
  const resync = () => syncWorldYearMenu();
  const watch = () => {
    const world = document.querySelector(".world-layer");
    const layout = document.getElementById("app-layout");
    const obs = new MutationObserver(resync);
    if (world) obs.observe(world, { attributes: true, attributeFilter: ["style"] });
    if (layout) obs.observe(layout, { attributes: true, attributeFilter: ["class"] });
    resync();
  };
  window.addEventListener("load", watch);
}

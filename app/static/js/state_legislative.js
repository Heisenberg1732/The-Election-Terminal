// State Legislative Elections: national availability map -> a state's chamber -> district map -> a
// district's contests.
//
// Loaded BEFORE map_app.js (map_app.js calls the slegXxx hooks below); everything here touches
// map_app.js's globals (svg, countyLayer, mode, ...) only at call time, never at load time.
//
// Data: /api/state-legislative/* (app/api/routes_state_legislative.py). District geography is Census
// TIGERweb; which states/chambers have contests is NCSL's 2026 overview (2027 and 2028: ingestion/build_state_legislative_cycles.py); candidates and results come
// only from the database. Anything else reads "unavailable", never a placeholder number.

// The cycle on screen: the same map serves 2026, 2027 and 2028 (usElectionYear, map_app.js).
function slegYear() {
  return typeof usElectionYear !== "undefined" ? usElectionYear : 2026;
}
// A later cycle's legislature is the upcoming orange until seats are called for it, never coloured or described by who holds it now.
function slegShowsControl(ctl) {
  return !!ctl && (slegYear() === 2026 || (ctl.chambers || []).some((c) => c.calledDem || c.calledRep || c.calledOther));
}
const SLEG_COLORS = {
  SCHEDULED: "#FF8C00",   // contests on the ballot, nothing reported yet
  UPCOMING: "#FF8C00",
  LIVE: "#ffd166",
  CALLED: "#06d6a0",
  NOT_UP: "#ececec",      // a real seat, but no regular election this cycle
  UNKNOWN: "#cfd8e3",     // chamber is staggered; which districts are up isn't sourced yet
};
// The national map colours each state by who controls its legislature (GENERAL view): every chamber Democratic = blue, every chamber Republican = red, anything else = purple (split);
// a state that changed hands is the deeper shade (the same shades the district maps use for a flipped seat). A state whose control is not yet decided keeps the colour it had going
// in, in a lighter tint -- the tooltip says so. Nothing here is computed in the browser: /api/state-legislative/control (routes_state_legislative.py) decides.
const SLEG_CONTROL_COLORS = { DEM: window.PartyPalette.colors.DEM, REP: window.PartyPalette.colors.REP, SPLIT: window.PartyPalette.dark ? "#9a78cc" : "#7e57a8", NONPARTISAN: "#c9c3b4" };
const SLEG_CONTROL_NAMES = { DEM: "Democratic", REP: "Republican", NONE: "no party", NONPARTISAN: "Nonpartisan" };
const SLEG_CONTROL_TTL_MS = 20000;
function slegControl() {
  return slegCached("control", "/api/state-legislative/control", SLEG_CONTROL_TTL_MS)
    .then((body) => new Map((body.states || []).map((s) => [s.fips, s])))
    .catch(() => new Map());
}
function slegControlColor(ctl) {
  if (!ctl) return null;
  const night = window.ElectionNightDisplay;
  if (ctl.flip && night && night.flipShade) return night.flipShade(ctl.flip);
  const base = SLEG_CONTROL_COLORS[ctl.control];
  if (!base) return null;
  return ctl.pending && ctl.control !== "NONPARTISAN" && night && night.lightTint ? night.lightTint(base) : base;
}
const SLEG_STATUS_TEXT = {
  LOADING: "Election data loading",
  SCHEDULED: "On the ballot", UPCOMING: "On the ballot — upcoming", LIVE: "Results coming in", CALLED: "Declared",
  NOT_UP: "Not up for election this cycle", UNKNOWN: "Whether this district is up isn't sourced yet",
};

const sleg = {
  active: false,
  electionType: "GENERAL",   // what the national/chamber maps describe (always the general election)
  contestType: "GENERAL",    // which election the district's race list opens on; chosen only inside a district
  raceId: null,              // the contest selected in the district's race list
  statesCache: {},   // "year:election type" -> /api/state-legislative/states payload
  fips: null,
  stateName: "",
  chambers: null,
  chamber: null,
  geojson: null,
  districtId: null,
  generation: 0,     // bumped on every chamber/district change so stale async responses are dropped
};
{
  const q = new URLSearchParams(window.location.search);
  if ((q.get("office") || q.get("view")) === "STATE_LEGISLATIVE" && q.get("election") === "PRIMARY") sleg.contestType = "PRIMARY";
}

function slegFetchJson(url) {
  return fetch(url).then((r) => (r.ok ? r.json() : r.json().then((b) => Promise.reject(b))));
}

// Identical requests share one pending promise and, for data that does not change with the election, the
// completed answer too (chamber metadata, district geometry). Election-dependent data (statuses, race lists)
// is reused only briefly so new results still appear. A rejected request is evicted, so retrying works.
const slegPending = new Map();
const slegDone = new Map();
const SLEG_DONE_MAX = 120; // completed answers kept (A20); the oldest go first
function slegRememberDone(key, value, ttlMs) {
  const now = Date.now();
  slegDone.delete(key);
  slegDone.set(key, { value, at: now, ttl: ttlMs });
  for (const [k, entry] of slegDone) if (now - entry.at >= entry.ttl) slegDone.delete(k); // expired entries are dropped, not just ignored until asked for again
  while (slegDone.size > SLEG_DONE_MAX) slegDone.delete(slegDone.keys().next().value);
}
function slegCached(name, url, ttlMs = Infinity) {
  const key = `${slegYear()}:${name}`;                                   // one year's answer never serves another's
  const hit = slegDone.get(key);
  if (hit && Date.now() - hit.at < ttlMs) return Promise.resolve(hit.value);
  if (slegPending.has(key)) return slegPending.get(key);
  const p = slegFetchJson(url)
    .then((value) => {
      slegRememberDone(key, value, ttlMs);
      slegPending.delete(key);
      return value;
    })
    .catch((err) => {
      slegPending.delete(key);
      throw err;
    });
  slegPending.set(key, p);
  return p;
}
const SLEG_DYNAMIC_TTL_MS = 20000;
function slegRacesFetch(url) {
  return slegCached(`races:${url}`, url, SLEG_DYNAMIC_TTL_MS);
}

// ---- national map -------------------------------------------------------------------------------

function slegDecorateNational(data) {
  const type = sleg.electionType;
  const year = slegYear();
  const key = `${year}:${type}`;
  const load = sleg.statesCache[key]
    ? Promise.resolve(sleg.statesCache[key])
    : slegFetchJson(`/api/state-legislative/states?year=${year}&election_type=${type}`).then((p) => {
        sleg.statesCache[key] = p;
        return p;
      });
  const control = type === "GENERAL" ? slegControl() : Promise.resolve(new Map());
  return Promise.all([load, control]).then(([payload, controlByFips]) => {
    const byFips = new Map(payload.states.map((s) => [s.fips, s]));
    return {
      ...data,
      features: data.features.map((f) => {
        const s = byFips.get(f.properties.fips);
        return { ...f, properties: { ...f.properties, sleg: s || null, sleg_control: controlByFips.get(f.properties.fips) || null } };
      }),
    };
  });
}

function slegIsActive(props) {
  return !!(props.sleg && props.sleg.status === "ACTIVE");
}

function slegStatusColor(feature) {
  if (!slegIsActive(feature.properties)) return STATUS_COLORS.NO_DATA;
  const ctl = feature.properties.sleg_control;
  const byControl = sleg.electionType === "GENERAL" && slegShowsControl(ctl) ? slegControlColor(ctl) : null;
  return byControl || SLEG_COLORS.SCHEDULED;
}

function slegFormatDate(iso) {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

function slegTooltipHtml(props) {
  const s = props.sleg;
  if (!s) return `<strong>${props.name}</strong><br>Legislative election data unavailable`;
  if (s.status !== "ACTIVE") {
    return `<strong>${props.name}</strong><br>${s.reason || "No legislative elections in this selection"}`;
  }
  const kind = sleg.electionType === "PRIMARY" ? "Primary" : "General election";
  const dates = s.election_dates.map(slegFormatDate).join(", ");
  const ctl = sleg.electionType === "GENERAL" && slegShowsControl(props.sleg_control) ? props.sleg_control : null;
  const byKey = new Map(((ctl && ctl.chambers) || []).map((c) => [c.key, c]));
  const rows = s.chambers
    .map((c) => `<div class="tooltip-candidate">${c.name}: ${c.seats_up} of ${c.seats_total} seats${slegChamberControlText(byKey.get(c.key))}</div>`)
    .join("");
  return `<strong>${props.name}</strong><br>${slegControlHeadline(ctl)}${kind}${dates ? ` — ${dates}` : ""}${rows}<div class="tooltip-more">Click to open the legislative map</div>`;
}

function slegFlipBadge(family) {
  const night = window.ElectionNightDisplay;
  const color = (night && night.flipShade && night.flipShade(family)) || "#555";
  return `<span class="badge badge-flip" style="background:${color};color:#fff">FLIP</span>`;
}

// " — Republican control (hold)" / " — Democratic control FLIP" / " — Republican control going in, not decided yet" for one chamber of /api/state-legislative/control.
function slegChamberControlText(c) {
  if (!c || c.before === "NONPARTISAN") return "";
  if (!c.decided) return ` — ${SLEG_CONTROL_NAMES[c.before] || "no party"} control going in, not decided yet`;
  if (c.flipped) return ` — ${SLEG_CONTROL_NAMES[c.after]} control ${slegFlipBadge(c.after)}`;
  if (c.after === "NONE") return " — no party has a majority";
  return ` — ${SLEG_CONTROL_NAMES[c.after]} control`;
}

function slegControlHeadline(ctl) {
  if (!ctl) return "";
  if (ctl.control === "NONPARTISAN") return "<div class=\"tooltip-more\">Nonpartisan legislature</div>";
  const label = ctl.control === "SPLIT" ? "Split control of the legislature" : `${SLEG_CONTROL_NAMES[ctl.control]} control of the legislature`;
  const flip = ctl.flip ? ` ${slegFlipBadge(ctl.flip)}` : "";
  const note = ctl.pending ? "<div class=\"tooltip-more\">Not decided yet — shown as it stood before the election</div>" : "";
  return `<div class="tooltip-result-call"><strong>${label}</strong>${flip}</div>${note}`;
}

function slegNationalClick(props) {
  if (!slegIsActive(props)) {
    showBanner((props.sleg && props.sleg.reason) || `No legislative elections in ${props.name} in this selection.`);
    clearTimeout(noDataBannerTimeout);
    noDataBannerTimeout = setTimeout(hideBanner, 2500);
    return;
  }
  enterStateLegislative(props.fips, props.name);
}

function slegUpdateLegend() {
  nationalLegendPanelEl.classList.remove("hidden");
  const night = window.ElectionNightDisplay;
  const byControl = sleg.electionType === "GENERAL" && (slegYear() === 2026 ||
    !!(nationalGeojson && nationalGeojson.features.some((f) => slegIsActive(f.properties) && slegShowsControl(f.properties.sleg_control))));
  nationalLegendBodyEl.innerHTML = (byControl ? [
    [SLEG_CONTROL_COLORS.DEM, "Democratic control"],
    [SLEG_CONTROL_COLORS.REP, "Republican control"],
    [SLEG_CONTROL_COLORS.SPLIT, "Split control"],
    [(night && night.flipShade && night.flipShade("DEM")) || SLEG_CONTROL_COLORS.DEM, "Democratic flip"],
    [(night && night.flipShade && night.flipShade("REP")) || SLEG_CONTROL_COLORS.REP, "Republican flip"],
    [night && night.lightTint ? night.lightTint(SLEG_CONTROL_COLORS.SPLIT) : SLEG_CONTROL_COLORS.SPLIT, "Lighter: not decided yet"],
    [SLEG_CONTROL_COLORS.NONPARTISAN, "Nonpartisan"],
    [STATUS_COLORS.NO_DATA, "No legislative elections"],
  ] : [
    [SLEG_COLORS.SCHEDULED, "Legislative elections in this selection"],
    [STATUS_COLORS.NO_DATA, "No legislative elections in this selection"],
  ])
    .map(([color, label]) => `<div class="national-legend-row"><span class="national-legend-swatch" style="background:${color};"></span>${label}</div>`)
    .join("");
}

// ---- chamber seat bar + election-night refresh ---------------------------------------------------

// The "seats up for grabs" bar of a state legislative chamber, the state counterpart of the U.S. House/Senate national bar (renderChamberBalanceBar in map_app.js, same segmentsFor/drawChamberBar,
// same markup and CSS). Baseline: state_legislature_balance.json (who held each seat going in, from ingestion/build_state_legislature_balance.py); live part: the chamber's accepted calls
// from /api/state/{fips}/legislature/{chamber}/call-counts, fetched fresh every time. A chamber with no reconciled baseline gets no bar at all, never a guessed one.
const slegBar = {
  barEl: document.getElementById("state-legislature-balance-bar"),
  segmentsEl: document.getElementById("sleg-balance-segments"),
  totalDemEl: document.getElementById("sleg-balance-total-dem"),
  totalRepEl: document.getElementById("sleg-balance-total-rep"),
  balances: {},         // year -> that cycle's whole baseline file, once loaded
  seq: 0,
  lastKey: null,        // "<fips>_<chamber>" last drawn
  lastRevision: null,
  lastCounts: null,
};

function slegBalances() {
  const year = slegYear();
  if (slegBar.balances[year]) return Promise.resolve(slegBar.balances[year]);
  return fetch(staticDataUrl(year === 2026 ? "state_legislature_balance.json" : `state_legislature_balance_${year}.json`))
    .then((r) => (r.ok ? r.json() : {}))
    .catch(() => ({}))
    .then((data) => (slegBar.balances[year] = data));
}

function slegHideChamberBar() {
  slegBar.seq++;
  slegBar.lastKey = null;
  slegBar.lastRevision = null;
  if (slegBar.barEl) slegBar.barEl.classList.add("hidden");
}

function slegBarReservedTopPad() {
  if (!slegBar.barEl || slegBar.barEl.classList.contains("hidden")) return 0;
  const mapEl = document.getElementById("map");
  if (!mapEl) return 0;
  return Math.max(0, slegBar.barEl.getBoundingClientRect().bottom - mapEl.getBoundingClientRect().top + 14);
}

function slegFetchCallCounts(fips, chamber, seq) {
  // A failed request, a bad status or a malformed payload keeps the LAST valid counts: an outage is not a retraction of calls.
  return fetch(`/api/state/${fips}/legislature/${chamber}/call-counts`, { cache: "no-store" })
    .then((r) => {
      if (!r.ok) throw new Error(`call counts ${r.status}`);
      return r.json();
    })
    .then((payload) => {
      const valid = window.ElectionNightDisplay.validCounts(payload);
      if (!valid) throw new Error("call counts payload invalid");
      if (seq === slegBar.seq) slegBar.lastCounts = valid;
      return valid;
    })
    .catch(() => slegBar.lastCounts || { calledDem: 0, calledRep: 0, calledOther: 0, revision: null });
}

// Draws (or updates in place) the bar for the chamber on screen; hides it when this is not a chamber map or the chamber has no baseline. `baseline` forces a plain first draw (a new chamber,
// a return to the map); an unchanged update draws nothing and moves nothing, a changed count grows the winner's segment and ticks its number.
function slegRenderChamberBar({ baseline = false } = {}) {
  const motion = window.ElectionNightDisplay;
  if (!slegBar.barEl || !motion) return Promise.resolve();
  const fips = sleg.fips, chamber = sleg.chamber;
  const onChamberMap = sleg.active && mode === "state" && fips && chamber && !sleg.districtId;
  if (!onChamberMap) {
    slegHideChamberBar();
    return Promise.resolve();
  }
  const key = `${fips}_${chamber}`;
  if (baseline || slegBar.lastKey !== key) {
    slegBar.lastKey = null;
    slegBar.lastRevision = null;
    slegBar.lastCounts = null;
  }
  const seq = ++slegBar.seq;
  return Promise.all([slegBalances(), slegFetchCallCounts(fips, chamber, seq)]).then(([balances, counts]) => {
    if (seq !== slegBar.seq || !sleg.active || sleg.fips !== fips || sleg.chamber !== chamber || sleg.districtId) return;   // another view since
    const balance = balances[key];
    if (!balance) {
      slegBar.barEl.classList.add("hidden");
      return;
    }
    const first = slegBar.lastKey !== key || slegBar.barEl.classList.contains("hidden") || slegBar.lastRevision == null;
    const stamp = `${counts.revision}|${counts.calledDem}|${counts.calledRep}|${counts.calledOther}`;
    if (!first && stamp === slegBar.lastRevision) return;
    const view = motion.segmentsFor(balance, counts, PARTY_COLORS);
    if (!view.valid) {
      console.warn("chamber seat totals do not reconcile; keeping the last good bar", key, view);
      if (!first) return;
      slegBar.barEl.classList.add("hidden");
      return;
    }
    slegBar.barEl.classList.remove("hidden");
    try {
      motion.drawChamberBar({ segmentsEl: slegBar.segmentsEl, totalDemEl: slegBar.totalDemEl, totalRepEl: slegBar.totalRepEl }, view, balance, PARTY_COLORS, first);
    } catch (err) {                                                          // a presentation failure must still show the result
      console.warn("chamber bar motion failed; drawing plainly", err);
      motion.settle(slegBar.barEl);
    }
    slegBar.lastKey = key;
    slegBar.lastRevision = stamp;
    slegBar.barEl.title = `${balance.seatsUp} of ${balance.totalSeats} seats up in ${slegYear()} · ${balance.majoritySeats} needed for a majority · the grey block is the seats up for election this cycle`;
  });
}

// Election night: the open chamber map follows accepted results in place (called from runElectionNightRefresh in map_app.js). Fresh per-district properties are merged into the loaded features and
// only the fills are repainted; nothing is rebuilt or re-fitted. A response for a chamber/state/view that has since changed is dropped, and a failed refresh keeps what is on screen.
function refreshSlegChamber(key) {
  const fips = sleg.fips, chamber = sleg.chamber, generation = sleg.generation;
  const geojson = sleg.geojson;
  if (!geojson) return Promise.resolve();
  const bar = slegRenderChamberBar();
  const statuses = fetch(`/api/state/${fips}/legislature/${chamber}/statuses.json?election=${sleg.electionType}`, { cache: "no-store" })
    .then((r) => {
      if (!r.ok) throw new Error(`legislature statuses ${r.status}`);
      return r.json();
    })
    .then((body) => {
      if (electionNightViewKey() !== key || generation !== sleg.generation || sleg.geojson !== geojson || !body || !body.districts) return;
      let changed = false;
      for (const f of geojson.features) {
        const next = body.districts[f.id];
        if (next && JSON.stringify(next) !== JSON.stringify(pickKeys(f.properties, Object.keys(next)))) {
          Object.assign(f.properties, next);
          changed = true;
        }
      }
      if (changed) countyLayer.selectAll("path.district-path").attr("fill", slegDistrictFill);
    })
    .catch(() => {});
  return Promise.allSettled([bar, statuses]);
}

// ---- URL / history ------------------------------------------------------------------------------

function slegUrl() {
  const year = slegYear();                                              // a later cycle's address keeps its year (see usCyclePath)
  const q = new URLSearchParams(year > 2026 ? { country: "USA", year: String(year), view: "STATE_LEGISLATIVE" } : { office: "STATE_LEGISLATIVE" });
  if (sleg.fips) q.set("state", sleg.fips);
  if (sleg.chamber) q.set("chamber", sleg.chamber);
  if (sleg.districtId) q.set("district", sleg.districtId);
  if (sleg.districtId && sleg.contestType !== "GENERAL") q.set("election", sleg.contestType);
  if (sleg.districtId && sleg.raceId) q.set("race", sleg.raceId);
  return `/?${q.toString()}`;
}

function slegPush(replace = false) {
  const url = slegUrl();
  if (window.location.pathname + window.location.search === url) return;
  window.history[replace ? "replaceState" : "pushState"]({ sleg: true }, "", url);
}

function slegParamsFromUrl() {
  const q = new URLSearchParams(window.location.search);
  if ((q.get("office") || q.get("view")) !== "STATE_LEGISLATIVE") return null;
  return { fips: q.get("state"), chamber: q.get("chamber"), district: q.get("district"), election: q.get("election"), race: q.get("race") };
}

// ---- state view: chamber switch + district map --------------------------------------------------

function slegSidebarExtra() {
  let el = document.getElementById("sleg-sidebar-extra");
  if (!el) {
    el = document.createElement("div");
    el.id = "sleg-sidebar-extra";
    houseSidebarEl.insertBefore(el, houseSidebarEl.querySelector("h2").nextSibling);
  }
  return el;
}

// District detail renders in the left sidebar, replacing the district list while a district is open
// (the shared #county-detail panel sits far below the list in this sidebar).
function slegDetailEl() {
  let el = document.getElementById("sleg-detail");
  if (!el) {
    el = document.createElement("div");
    el.id = "sleg-detail";
    districtListEl.parentNode.insertBefore(el, districtListEl);
  }
  return el;
}

function slegShowList(show) {
  districtListEl.style.display = show ? "" : "none";
  if (houseSidebarHintEl) houseSidebarHintEl.style.display = show ? "" : "none";
  const d = document.getElementById("sleg-detail");
  if (d) { d.style.display = show ? "none" : ""; if (show) d.innerHTML = ""; }
}

function slegHideSidebarExtra() {
  const el = document.getElementById("sleg-sidebar-extra");
  if (el) el.style.display = "none";
  const legacy = document.getElementById("house-election-type-toggle");
  if (legacy) legacy.dataset.slegHidden = "";
}

function enterStateLegislative(fips, name, opts = {}) {
  const generation = ++sleg.generation;
  resetZoom();
  resetCountySelectMode(fips);
  mode = "state";
  sleg.active = true;
  updateBackToWorldBtnVisibility();
  currentStateFips = fips;
  sleg.fips = fips;
  sleg.stateName = name;
  sleg.chambers = null;
  sleg.chamber = null;
  sleg.geojson = null;
  sleg.districtId = null;
  syncSubdivisionControl(fips);
  if (opts.election) sleg.contestType = opts.election;
  sleg.pendingRaceId = opts.raceId || null;
  houseView = null;
  currentDistrictFips = null;

  setBackButtonLabel("US Map");
  appLayout.classList.add("state-mode");
  appLayout.classList.remove("margin-map-mode", "voter-registration-mode", "early-vote-mode", "demographic-map-mode");
  appLayout.classList.add("sleg-mode", "sleg-chamber-level");
  sleg.raceId = null;
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  closeStateOtherMenu();
  if (electionSidebarEl) electionSidebarEl.style.display = "none";
  if (houseSidebarEl) houseSidebarEl.style.display = "";
  const legacyToggle = document.getElementById("house-election-type-toggle");
  if (legacyToggle) legacyToggle.style.display = "none";
  setTopbarState(fips, name, "State Legislative");
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none";
  document.title = `${name} — State Legislative Elections`;
  raceSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";
  slegShowList(true);
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (fundraisingSummaryEl) fundraisingSummaryEl.innerHTML = "";
  if (houseSidebarHintEl) houseSidebarHintEl.textContent = "Loading chambers…";
  districtListEl.innerHTML = "";
  const extra = slegSidebarExtra();
  extra.style.display = "";
  extra.innerHTML = "";
  citiesLayer.style("display", "none");
  timezoneBoundaryLayer.style("display", "none");
  nationalLayer.style("display", "none");
  countyLayer.selectAll("path").remove();
  countyLayer.style("display", null).attr("opacity", 1);
  if (opts.replace) slegPush(true); else slegPush(false);

  const year = slegYear();
  const ordinaryChambers = () => slegCached(`chambers:${fips}`, `/api/state/${fips}/legislature/chambers?year=${year}`);
  const chambersReady = typeof navigationGeometryManifest === 'function'
    ? navigationGeometryManifest().then(manifest => {
      const prepared = manifest.chambers && manifest.chambers[fips];
      // The prepared list holds regular elections only: a chamber it shows as idle may have a special election, which the server knows.
      return prepared && prepared.year === year && prepared.chambers.every((c) => c.up_this_cycle) ? prepared : ordinaryChambers();
    }).catch(ordinaryChambers) : ordinaryChambers();
  return chambersReady
    .then((payload) => {
      if (generation !== sleg.generation) return;
      sleg.chambers = payload.chambers;
      slegRenderChamberSwitch();
      slegControl().then((byFips) => {                                   // a chamber that changed hands carries a FLIP label on its button
        if (sleg.active && sleg.fips === fips && byFips.get(fips)) slegRenderChamberSwitch(byFips.get(fips));
      });
      const wanted = opts.chamber && payload.chambers.find((c) => c.key === opts.chamber && c.up_this_cycle);
      const fallback = payload.chambers.find((c) => c.up_this_cycle);
      const first = wanted || fallback;
      if (!first) {
        houseSidebarHintEl.textContent = `No legislative elections in ${name} in ${year}.`;
        return;
      }
      return slegSelectChamber(first.key, { districtId: opts.districtId, push: false });
    })
    .catch((err) => {
      if (generation !== sleg.generation) return;
      houseSidebarHintEl.textContent = (err && err.detail) || "Legislative chamber data unavailable.";
    });
}

function slegRenderChamberSwitch(controlState = null) {
  const extra = slegSidebarExtra();
  const single = sleg.chambers.length === 1;
  const byKey = new Map(((controlState && controlState.chambers) || []).map((c) => [c.key, c]));
  const buttons = sleg.chambers
    .map((c) => {
      const held = byKey.get(c.key);
      const control = held && held.flipped ? ` · ${SLEG_CONTROL_NAMES[held.after]} control ${slegFlipBadge(held.after)}` : "";
      const none = c.unsourced ? "Which seats are up is not sourced yet" : "No regular election this cycle";
      const seats = (c.up_this_cycle ? `${c.seats_up} of ${c.seats_total} seats up` : none) + control;
      const desc = single ? c.descriptor : c.descriptor;
      return `<button type="button" data-sleg-chamber="${c.key}" ${c.up_this_cycle ? "" : "disabled"}
        title="${c.up_this_cycle ? "" : c.unsourced ? "" : `No regular ${c.name} election in ${slegYear()}`}">${c.name}
        <span class="hint" style="display:block;font-size:11px;font-weight:normal">${desc} · ${seats}</span></button>`;
    })
    .join("");
  extra.innerHTML = `<div class="office-type-toggle sleg-chamber-toggle">${buttons}</div>`;
  extra.querySelectorAll("[data-sleg-chamber]").forEach((b) =>
    b.addEventListener("click", () => slegSelectChamber(b.dataset.slegChamber)));
  slegMarkActiveChamber();
}

function slegMarkActiveChamber() {
  document.querySelectorAll("#sleg-sidebar-extra [data-sleg-chamber]").forEach((b) =>
    b.classList.toggle("active", b.dataset.slegChamber === sleg.chamber));
}

// Geometry (static, cached) and per-district election properties (short-lived) load in parallel and merge into
// the same FeatureCollection shape the map has always rendered.
function slegChamberGeojson(fips, key, election) {
  const base = `/api/state/${fips}/legislature/${key}`;
  return Promise.all([
    slegGeometry(fips, key),
    slegCached(`status:${fips}:${key}:${election}`, `${base}/statuses.json?election=${election}`, SLEG_DYNAMIC_TTL_MS),
  ]).then(([geom, st]) => ({
    type: "FeatureCollection",
    features: geom.features.map((f) => ({ ...f, properties: { ...f.properties, ...(st.districts[f.id] || {}) } })),
    meta: st.meta,
  }));
}

function slegGeometry(fips, key) {
  const ordinary = () => slegCached(`geom:${fips}:${key}`, `/api/state/${fips}/legislature/${key}/geometry.geojson`);
  return typeof fetchNavigationGeometry === 'function' ? fetchNavigationGeometry(`legislature:${fips}:${key}`).catch(ordinary) : ordinary();
}

function slegPrefetchOtherChambers(fips, current) {
  const later = window.requestIdleCallback || ((fn) => setTimeout(fn, 800));
  later(() => {
    (sleg.chambers || []).filter((c) => c.key !== current && c.up_this_cycle).forEach((c) =>
      slegGeometry(fips, c.key).catch(() => {}));
  });
}

function slegSelectChamber(key, { districtId = null, push = true, keepDistrict = false } = {}) {
  const generation = ++sleg.generation;
  const chamberRequest = sleg.chamberRequest = (sleg.chamberRequest || 0) + 1;
  const keep = keepDistrict ? sleg.districtId : districtId;
  sleg.chamber = key;
  sleg.geojson = null;
  sleg.districtId = null;
  syncSubdivisionControl(sleg.fips);
  slegMarkActiveChamber();
  slegShowList(true);
  houseSidebarHintEl.textContent = "Loading districts…";
  districtListEl.innerHTML = "";
  resetZoom();
  if (push) slegPush(false);
  const fips = sleg.fips;
  const barReady = slegRenderChamberBar({ baseline: true }).catch(() => {});
  slegGeometry(fips, key).then(geojson => {
    if (generation !== sleg.generation || !sleg.active || sleg.districtId) return;
    if (sleg.geojson) return; // the status response already supplied a complete map
    const chamber = sleg.chambers.find(c => c.key === key);
    sleg.geojson = { ...geojson, meta: { chamber_name: chamber.name }, features: geojson.features.map(f => ({ ...f,
      properties: { ...f.properties, chamber_name: chamber.name, status: 'LOADING' } })) };
    slegRenderDistrictMap(sleg.geojson);
    slegRenderDistrictList(sleg.geojson);
  }).catch(() => {});
  barReady.then(() => {
    if (generation === sleg.generation && sleg.active && sleg.geojson && !sleg.districtId) slegRenderDistrictMap(sleg.geojson);
  });
  return slegChamberGeojson(fips, key, sleg.electionType)
    .then((geojson) => {
      if (!sleg.active || sleg.fips !== fips || sleg.chamber !== key || chamberRequest !== sleg.chamberRequest) return;
      if (generation !== sleg.generation && sleg.districtId) {
        // A quick district click can use the already drawn geometry. Keep
        // its parent map current without replacing that district on screen.
        sleg.geojson = geojson;
        return;
      }
      sleg.geojson = geojson;
      slegRenderDistrictMap(geojson);
      slegRenderDistrictList(geojson);
      const m = geojson.meta;
      const chamber = sleg.chambers.find((c) => c.key === key);
      const upText = m.districts_up === "all" ? "Every district is on the ballot."
        : m.districts_up === "inferred" ? `${m.seats_up} of ${m.seats_total} seats are up; the others are not on the ballot.`
        : m.districts_up === "unknown" ? `${m.seats_up} of ${m.seats_total} seats are up; which districts is not sourced yet.`
        : "No regular seats are up.";
      const multi = chamber && chamber.multi_member
        ? ` ${geojson.features.length} districts elect ${m.map_seats_total || m.seats_total} members (multi-member districts); open a district to see how many seats it fills.` : "";
      houseSidebarHintEl.textContent = `${m.chamber_name} — ${geojson.features.length} districts. ${upText}${multi}${m.has_floterials ? " The overlapping seats are available under House ? Floterial Districts." : ""} Click one for its contests.`;
      sleg.chamberHint = houseSidebarHintEl.textContent;
      slegPrefetchOtherChambers(fips, key);
      setTopbarState(sleg.fips, sleg.stateName, "State Legislative", m.chamber_name);
      if (generation === sleg.generation && keep && geojson.features.some((f) => f.id === keep)) slegSelectDistrict(keep, { push: false, raceId: sleg.pendingRaceId });
    })
    .catch((err) => {
      if (generation !== sleg.generation) return;
      houseSidebarHintEl.textContent = (err && err.detail) || "District boundaries unavailable.";
    });
}

// Statewide map: every district takes its status color (orange = on the ballot, gray = not up). Results
// shading lives inside a district (its counties, per primary), never on this overview: the general election
// has no results yet, so it stays blank here.
function slegPartyRgb(party) {
  return PARTY_RGB[(party || "").toUpperCase()] || DEFAULT_PARTY_RGB;
}
function slegDistrictFill(d) {
  // Election night, as on the U.S. House district map: a called seat is its winner's full party colour, an uncalled real leader a fixed light tint of theirs (election_night_display.js).
  const result = window.ElectionNightDisplay && window.ElectionNightDisplay.fillForResult(d.properties.election_result, PARTY_COLORS);
  if (result) return result.color;
  return SLEG_COLORS[d.properties.status] || SLEG_COLORS.UNKNOWN;
}

function slegPartyTag(party) {
  return party ? ` (${abbreviateParty(party)})` : "";
}

function slegDistrictTooltip(p) {
  const status = SLEG_STATUS_TEXT[p.status] || p.status;
  const shade = window.ElectionNightDisplay ? window.ElectionNightDisplay.tooltipLine(p.election_result) : "";
  const inc = (p.incumbents || []).map((c) => `${c.name}${slegPartyTag(c.party)}`).join(", ");
  const incumbents = inc ? `<div class="tooltip-candidate"><span class="badge badge-incumbent">INC</span> ${inc}</div>` : "";
  const ballot = (p.candidates || []).length
    ? `<div class="tooltip-more">On the ballot: ${(p.candidates || []).map((c) => `${c.name}${slegPartyTag(c.party)}${c.incumbent ? " ✓INC" : ""}`).join(", ")}</div>` : "";
  const results = p.has_results_source ? "" : `<div class="tooltip-more">Candidate and result data not sourced yet</div>`;
  return `<strong>${p.name}</strong><div class="tooltip-more">${p.chamber_name}</div>${status}${shade}${incumbents}${ballot}${results}`;
}

function slegRenderDistrictMap(geojson, { preview = false } = {}) {
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const padTop = Math.max(pad, slegBarReservedTopPad());                // the seat bar sits over the top of the map: keep the districts clear of it
  const projection = fitStateProjection(geojson, [[pad, padTop], [width - pad, height - pad]]);
  const path = d3.geoPath(projection);
  sleg.path = path;
  drawStateLakes(projection);
  const paths = countyLayer.selectAll("path").data(geojson.features, (d) => d.id);
  paths.exit().remove();
  paths
    .enter()
    .append("path")
    .attr("class", "district-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", slegDistrictFill)
    .classed("no-data", (d) => d.properties.status === "NOT_UP")
    .on("mousemove", (event, d) => {
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = slegDistrictTooltip(d.properties);
    })
    .on("mouseleave", () => { tooltip.style.display = "none"; })
    .on("click", (event, d) => slegSelectDistrict(d.id))
    .style("pointer-events", preview ? "none" : null);
  countyLayer.style("display", null).attr("opacity", 1);
}

function slegRenderDistrictList(geojson) {
  const frag = document.createDocumentFragment();
  geojson.features.forEach((f) => {
    const li = document.createElement("li");
    li.dataset.districtId = f.id;
    const p = f.properties;
    li.textContent = p.status === "NOT_UP" ? `${p.name} — not up this cycle` : p.name;
    if (p.status === "NOT_UP") li.className = "empty-hint";
    frag.appendChild(li);
  });
  districtListEl.replaceChildren(frag);
  // One delegated click handler instead of a listener per row (New Hampshire's House lists ~164 districts).
  districtListEl.onclick = (event) => {
    const li = event.target.closest("li[data-district-id]");
    if (li && sleg.active && !sleg.districtId) slegSelectDistrict(li.dataset.districtId);
  };
}

// ---- district detail ----------------------------------------------------------------------------

// URLs the shared House district machinery (map_app.js) uses while a legislative district is open.
function slegCountiesKey(fips, districtId, raceId) {
  return `leg:${fips}:${sleg.chamber}:${districtId}:${raceId || ""}${subdivisionCacheSuffix(fips)}`;
}
function slegCountiesUrl(fips, districtId, raceId) {
  const base = `/api/state/${fips}/legislature/${sleg.chamber}/district/${encodeURIComponent(districtId)}/counties.geojson`;
  const query = new URLSearchParams();
  if (raceId) query.set('race_id', raceId);
  if (subdivisionIsMunicipal(fips)) query.set('subdivision', 'MUNICIPALITY');
  return query.size ? `${base}?${query}` : base;
}
function slegRacesUrl(fips, districtId) {
  return `/api/state/${fips}/legislature/${sleg.chamber}/district/${encodeURIComponent(districtId)}/races`;
}

// A legislative district opens exactly like a U.S. House district: its race list on the left (General, or the
// Republican / Democratic primaries), the selected race's results in the right sidebar, and the district's
// counties (each cut to the part inside the district) with every county tool.
function slegSelectDistrict(id, { push = true, raceId = null } = {}) {
  const feature = sleg.geojson && sleg.geojson.features.find((f) => f.id === id);
  if (!feature) return;
  const generation = ++sleg.generation;
  sleg.districtId = id;
  syncSubdivisionControl(sleg.fips);
  sleg.raceId = null;
  slegHideChamberBar();
  resetCountySelectMode(sleg.fips);
  resetZoom();
  houseView = "district-counties";
  currentDistrictFips = id;
  houseViaAtLarge = false;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false; selectedRaceHasSamePartyMatchup = false;
  currentHouseElectionType = sleg.contestType;
  resetCandidateColorMap();

  appLayout.classList.remove("sleg-chamber-level");
  const extra = document.getElementById("sleg-sidebar-extra");
  if (extra) extra.style.display = "none";
  const detail = document.getElementById("sleg-detail");
  if (detail) detail.style.display = "none";
  districtListEl.style.display = "";
  districtListEl.innerHTML = "";
  if (houseSidebarHintEl) {
    houseSidebarHintEl.style.display = "";
    houseSidebarHintEl.textContent = `Viewing ${feature.properties.name}.`;
  }
  const toggle = document.getElementById("house-election-type-toggle");
  if (toggle) {
    toggle.style.display = "";
    toggle.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.type === sleg.contestType));
  }
  districtListEl.querySelectorAll("li").forEach((li) => li.classList.remove("active"));
  setTopbarState(sleg.fips, sleg.stateName, "State Legislative", `${feature.properties.chamber_name} — ${feature.properties.name}`);
  countyDetailEl.innerHTML = "";
  raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (fundraisingSummaryEl) fundraisingSummaryEl.innerHTML = "";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none";
  // Backing out of a district leads to the chamber's district map, not the U.S. map.
  setBackButtonLabel("Statewide Map");
  if (push) slegPush(false);

  // The selected district's own (already loaded) outline appears at once; its clipped counties replace it as
  // soon as they are ready, and only if this district is still the one open.
  slegRenderDistrictMap({ ...sleg.geojson, features: [feature] }, { preview: true });
  const fips = sleg.fips;
  // Prepare the alternate clip while the race list is loading. Its vote
  // request is warmed separately as soon as that race is selected.
  warmMunicipalElection(fips, null, id);
  fetchDistrictCounties(fips, id, null)
    .then((geojson) => {
      if (generation !== sleg.generation || sleg.districtId !== id) return;
      if (usesPerCandidateShading()) extendCandidateColorMapFromCounties(geojson);
      renderDistrictCounties(geojson, fips, id);
    })
    .catch(() => { /* the outline stays: the map remains usable without the county breakdown */ });
  loadHouseRaces(sleg.fips, id).then(() => {
    if (generation !== sleg.generation) return;
    // Open on a race right away (the requested one, else the first listed -- the Democratic primary), so the
    // primaries come up shaded with their results. A general with no results simply stays blank.
    slegSelectFirstRace(raceId);
  });
}

function slegSelectFirstRace(raceId = null) {
  const li = (raceId && districtListEl.querySelector(`li[data-race-id="${raceId}"]`)) || districtListEl.querySelector("li[data-race-id]");
  if (li) li.click();
}

// Switching General <-> Primary inside a district also opens the first race of that election.
{
  const toggle = document.getElementById("house-election-type-toggle");
  if (toggle) {
    toggle.querySelectorAll("button").forEach((b) =>
      b.addEventListener("click", () => {
        if (!sleg.active || !sleg.districtId) return;
        sleg.contestType = b.dataset.type;
        setTimeout(() => slegSelectFirstRace(), 0);  // after the shared handler has re-rendered the race list
      }));
  }
}

// The district race list's click handler (map_app.js renderHouseRaceList) reports the chosen race here.
// Multi-member districts say how many seats the contests fill (the top finishers ALL advance / win).
function slegNoteSeats(seats, districtName) {
  if (seats > 1 && houseSidebarHintEl) {
    houseSidebarHintEl.textContent = `Viewing ${districtName} — elects ${seats} members: in a primary the top ${seats} advance, in the general all ${seats} win.`;
  }
}

function slegRaceSelected(race) {
  sleg.raceId = race.id;
  sleg.contestType = race.election_type;
  slegPush(true);
}

// Redraw whatever is on screen from cached data (map-type toggle, Shade by, window resize).
function slegRerender() {
  if (sleg.districtId) {
    const cached = districtCountiesCache[slegCountiesKey(sleg.fips, sleg.districtId, selectedRaceId)];
    if (cached) renderDistrictCounties(cached, sleg.fips, sleg.districtId);
  } else if (sleg.geojson) {
    slegRenderDistrictMap(sleg.geojson);
  }
}

// Back out of a district: the chamber's district map again (statewide map, with no right sidebar).
function slegReturnToChamberMap() {
  sleg.districtId = null;
  syncSubdivisionControl(sleg.fips);
  sleg.raceId = null;
  ++sleg.generation;
  houseView = null;
  currentDistrictFips = null;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  resetCandidateColorMap();
  resetCountySelectMode(sleg.fips);
  appLayout.classList.add("sleg-chamber-level");
  const extra = document.getElementById("sleg-sidebar-extra");
  if (extra) extra.style.display = "";
  const toggle = document.getElementById("house-election-type-toggle");
  if (toggle) toggle.style.display = "none";
  slegShowList(true);
  raceSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (fundraisingSummaryEl) fundraisingSummaryEl.innerHTML = "";
  setBackButtonLabel("US Map");
  resetZoom();
  lastCountyFeatures = [];
  updateShadeKey();
  if (houseSidebarHintEl && sleg.chamberHint) houseSidebarHintEl.textContent = sleg.chamberHint;
  if (sleg.geojson) {
    slegRenderDistrictList(sleg.geojson);
    slegRenderDistrictMap(sleg.geojson);
    const generation = sleg.generation;
    slegRenderChamberBar({ baseline: true }).catch(() => {}).then(() => {
      if (generation !== sleg.generation || !sleg.geojson) return;      // a newer view replaced this one while the bar loaded
      slegRenderDistrictMap(sleg.geojson);
      setTopbarState(sleg.fips, sleg.stateName, "State Legislative", sleg.geojson.meta.chamber_name);
    });
  }
}

// ---- navigation out -----------------------------------------------------------------------------

// Called first by the shared Back button; returns true when it consumed the click.
function slegBack() {
  if (!sleg.active || mode !== "state") return false;
  if (sleg.districtId) {
    slegReturnToChamberMap();
    slegPush(false);
    return true;
  }
  slegLeave();
  zoomOutToNational();
  return true;
}

function slegLeave() {
  ++sleg.generation;
  slegHideChamberBar();
  sleg.active = false;
  appLayout.classList.remove("sleg-mode", "sleg-chamber-level");
  houseView = null;
  currentDistrictFips = null;
  sleg.fips = null;
  sleg.chamber = null;
  sleg.districtId = null;
  sleg.geojson = null;
  const extra = document.getElementById("sleg-sidebar-extra");
  if (extra) extra.style.display = "none";
  const legacy = document.getElementById("house-election-type-toggle");
  if (legacy) legacy.style.display = "";
  slegShowList(true);
  delete nationalGeojsonCache.STATE_LEGISLATIVE;  // re-decorate for the election type now selected
}

// Browser Back/Forward while on a State Legislative URL; returns true when handled.
function slegHandlePopstate() {
  const params = slegParamsFromUrl();
  if (!params) {
    if (sleg.active) slegLeave();
    return false;
  }
  if (!params.fips) {
    if (sleg.active && mode === "state") { slegLeave(); zoomOutToNational(); }
    return true;
  }
  if (sleg.active && sleg.fips === params.fips && sleg.chamber === params.chamber) {
    if (params.district) slegSelectDistrict(params.district, { push: false });
    else if (sleg.districtId) slegReturnToChamberMap();
    return true;
  }
  const feature = nationalGeojson && nationalGeojson.features.find((f) => f.properties.fips === params.fips);
  enterStateLegislative(params.fips, feature ? feature.properties.name : "", {
    chamber: params.chamber, districtId: params.district, election: params.election || "GENERAL", raceId: params.race, replace: true,
  });
  return true;
}

// Deep link (?office=STATE_LEGISLATIVE&state=..&chamber=..&district=..) once the national map exists.
function slegEnterFromUrl() {
  const params = slegParamsFromUrl();
  if (!params || !params.fips) return false;
  const feature = nationalGeojson && nationalGeojson.features.find((f) => f.properties.fips === params.fips);
  if (!feature || !slegIsActive(feature.properties)) return false;
  nationalLayer.style("display", "none");
  enterStateLegislative(params.fips, feature.properties.name, {
    chamber: params.chamber, districtId: params.district, election: params.election || "GENERAL", raceId: params.race, replace: true,
  });
  return true;
}

// Single-page map experience: a D3 map (no raster basemap tiles — the flat
// vector look stays the same at every zoom level) that animates from the
// national Albers-USA view into a state's counties, and back. Users can pan
// by dragging and zoom via a slider (or scroll/pinch), independent of the
// built-in click-to-drill-in animation.
// Just two colors: a race is either still to come, or its polls have
// already closed (live count or already called) — no separate LIVE/CALLED
// shades, to keep the map/legend simple.
const STATUS_COLORS = {
  NO_DATA: "#d9d9d9",
  UPCOMING: "#a8b4c0",
  PAST: "#06d6a0",
};
// Editorial "marquee race" flag (see ingestion/key_races.csv) — overrides
// the normal past/upcoming status color on the national map so these
// states visually pop out regardless of where they are in the cycle.
const KEY_RACE_COLOR = "#ffd166";
const PARTY_COLORS = {
  DEM: "#2166ac",
  REP: "#b2182b",
  DEMOCRATIC: "#2166ac",
  REPUBLICAN: "#b2182b",
  // A ballot measure's two "candidates" are Yes/No, not a party — reuses
  // the same DEM/REP-style lookup tables (PARTY_COLORS/PARTY_RGB) so the
  // county choropleth/margin-gradient/poll-bar code needs zero changes for
  // BALLOT_MEASURE races, just these two extra keys. Teal/orange (a
  // ColorBrewer-style diverging pair) is deliberately far from both DEM's
  // blue and REP's red so a ballot-measure map never reads as partisan,
  // even side by side with a candidate-race map.
  YES: "#1b998b",
  NO: "#e08214",
};
// RGB triples for the margin-of-victory gradient: a light neutral tint at a
// razor-thin margin, ramping up to the full saturated party color at MARGIN_CAP
// (a 40-point margin or wider reads as a "landslide" and gets full color).
const PARTY_RGB = {
  DEM: [33, 102, 172],
  DEMOCRATIC: [33, 102, 172],
  REP: [178, 24, 43],
  REPUBLICAN: [178, 24, 43],
  YES: [27, 153, 139],
  NO: [224, 130, 20],
};
const DEFAULT_PARTY_RGB = [120, 120, 120];
const MARGIN_TINT_RGB = [245, 245, 245];
const MARGIN_CAP = 0.4;
const NO_RESULT_COLOR = "#d9d9d9";
// Voter Registration Map only: a state with zero sourced county voter-
// registration data — visibly paler than NO_RESULT_COLOR so it reads as
// "not available" rather than just "neutral," since this mode has no
// other per-state signal (status/is_key_race) to distinguish the two.
const NO_VOTER_DATA_COLOR = "#f2f2f2";
// Third Party/Independent Voter Registration Map's target color — kept out
// of the shared PARTY_RGB table (used for real candidates' party colors
// elsewhere) since this is a combined third-party+independent+unaffiliated
// bucket, not any one party. Purple reads as neither red nor blue and
// stays visually distinct from NO_RESULT_COLOR/NO_VOTER_DATA_COLOR's grays.
const THIRD_PARTY_RGB = [118, 42, 131];
// Primaries often pit several candidates from the same party against each
// other, so party-only coloring can't show who actually won a county. For
// PRIMARY races, counties are colored per-candidate instead of by margin;
// GENERAL races keep the party-gradient look.
//
// Candidates get a color from a party-thematic family: Republican
// candidates draw from warm red/orange/yellow tones, Democratic candidates
// from cool turquoise/blue/purple tones — so the two parties are never
// confusable at a glance. Within a family, entries deliberately swing hard
// on lightness/saturation/hue (a near-black red next to a bright gold, a
// navy next to a pale mint) rather than stepping smoothly through one hue,
// so candidates from the same party still read as clearly different
// colors, not shades of each other. In a single-party primary every
// candidate pulls from the same family; in a blanket/jungle primary
// (California's top-two, Alaska's top-four, where candidates from every
// party share one ballot) each candidate's color still comes from their
// own party's family, so the two families mix on the map according to
// who's actually running.
const REP_SHADES = ["#b2182b", "#ffb300", "#ff4500", "#7f1d1d", "#ffd700", "#d2691e"];
const DEM_SHADES = ["#00008b", "#17a398", "#8e44ad", "#4fd8c4", "#2e0854", "#5dade2"];
const OTHER_PARTY_SHADES = d3.schemeTableau10; // minor party / no preference, in a blanket primary

function partyColorFamily(party) {
  if (!party) return "OTHER";
  const lp = party.toLowerCase();
  if (lp.includes("dem")) return "DEM";
  if (lp.includes("rep")) return "REP";
  return "OTHER";
}

// Source data mixes full party names ("Democratic", "Republican", "No Party
// Preference") from civicAPI with abbreviations ("DEM", "REP", "IND") from
// hand-curated CSV rows — this normalizes either into one consistent
// abbreviation for display, everywhere a party label is shown.
function abbreviateParty(party) {
  if (!party) return "";
  const p = party.trim().toLowerCase();
  if (p === "dem" || p.startsWith("democrat")) return "DEM";
  if (p === "rep" || p.startsWith("republican")) return "REP";
  if (p === "ind" || p === "independent" || p === "no party preference" || p === "unaffiliated") return "IND";
  if (p === "lib" || p.startsWith("libertarian")) return "LIB";
  if (p === "grn" || p.startsWith("green")) return "GRN";
  if (p === "pf" || p.startsWith("peace and freedom")) return "PF";
  return party.toUpperCase();
}

// A party-specific primary (a plain Democratic or Republican primary) is
// implicitly single-party — labeling every candidate "(DEM)" in a race
// that's already just the Democratic primary is pure redundancy, so it's
// suppressed there. It's kept for a blanket/jungle primary (candidates from
// every party share one ballot, so the label is the only thing telling them
// apart) and for a GENERAL election (also a multi-party ticket).
function shouldShowPartyLabel(blanketPrimary) {
  // A ballot measure's candidates are literally named "Yes"/"No" — a
  // "(YES)"/"(NO)" party badge next to that name would just repeat it.
  if (currentOfficeType === "BALLOT_MEASURE") return false;
  return !!blanketPrimary || selectedRaceElectionType === "GENERAL";
}

// Several states use a different name for their county-equivalent unit —
// Louisiana's are legally "parishes," Alaska's organized boroughs (this
// app's own County rows for Alaska are boroughs/census areas, see
// app/models/election.py), and Maine, Rhode Island, Connecticut, and
// Vermont are all loaded at the city/town level (Census county
// subdivisions) rather than their real but electorally-nonfunctional
// counties — see app/geo/load_boundaries.py's TOWN_LEVEL_STATE_FIPS. All
// four of those are labeled "township"/"townships" here for a single
// consistent term across every town-level map, rather than each state's
// own colloquial name for the unit. Every place in the UI that would
// otherwise say "county"/"counties" routes through this instead of
// hardcoding the word, so it reads correctly regardless of which state is
// on screen.
const COUNTY_NOUN_OVERRIDES = {
  "22": { singular: "parish", plural: "parishes" }, // Louisiana
  "02": { singular: "borough", plural: "boroughs" }, // Alaska
  "23": { singular: "township", plural: "townships" }, // Maine
  "44": { singular: "township", plural: "townships" }, // Rhode Island
  "09": { singular: "township", plural: "townships" }, // Connecticut
  "50": { singular: "township", plural: "townships" }, // Vermont
};

function countyNoun(stateFips, { plural = false, capitalize = false } = {}) {
  const override = COUNTY_NOUN_OVERRIDES[stateFips];
  const base = override || { singular: "county", plural: "counties" };
  let word = plural ? base.plural : base.singular;
  if (capitalize) word = word.charAt(0).toUpperCase() + word.slice(1);
  return word;
}

function paletteForFamily(family) {
  if (family === "REP") return REP_SHADES;
  if (family === "DEM") return DEM_SHADES;
  return OTHER_PARTY_SHADES;
}

function hexToRgb(hex) {
  const n = parseInt(hex.slice(1), 16);
  return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
}
const ZOOM_DURATION = 700;
const FADE_DURATION = 300;
const MAP_PADDING_RATIO = 0.12; // margin around map shapes, as a fraction of the smaller viewport dimension

const mapEl = document.getElementById("map");
const appLayout = document.getElementById("app-layout");
const backButton = document.getElementById("back-button");

function setBackButtonLabel(destination) {
  backButton.textContent = `← Back to ${destination}`;
}
const banner = document.getElementById("banner");
const topbarStateName = document.getElementById("topbar-state-name");
const topbarKeyRaceBadge = document.getElementById("topbar-key-race-badge");
const topbarDistrictPvi = document.getElementById("topbar-district-pvi");
const raceListEl = document.getElementById("race-list");
const electionTypeToggleEl = document.getElementById("election-type-toggle");
const raceSummaryEl = document.getElementById("race-summary");
const pollingSummaryEl = document.getElementById("polling-summary");
const nationalPollingSummaryEl = document.getElementById("national-polling-summary");
const nationalPollingPanelEl = document.getElementById("national-polling-panel");
const countyDetailEl = document.getElementById("county-detail");
const electionSidebarEl = document.getElementById("election-sidebar");
const houseSidebarEl = document.getElementById("house-sidebar");
const houseSidebarHintEl = document.getElementById("house-sidebar-hint");
const districtListEl = document.getElementById("district-list");
const marginMapSidebarEl = document.getElementById("margin-map-sidebar");
const marginScenarioToggleEl = document.getElementById("margin-scenario-toggle");
const voterRegistrationSidebarEl = document.getElementById("voter-registration-sidebar");
const voterRegistrationModeToggleEl = document.getElementById("voter-registration-mode-toggle");
const stateOfficeOtherBtn = document.getElementById("state-office-other-btn");
const stateOfficeOtherMenu = document.getElementById("state-office-other-menu");
const countySelectModeToggleEl = document.getElementById("county-select-mode-toggle");
const countySelectModeHotkeysEl = document.getElementById("county-select-mode-hotkeys");
const multiselectSummaryEl = document.getElementById("multiselect-summary");
const multiselectSummaryTitleEl = multiselectSummaryEl ? multiselectSummaryEl.querySelector(".multiselect-summary-header h3") : null;
const multiselectTotalsEl = document.getElementById("multiselect-totals");
const multiselectClearBtn = document.getElementById("multiselect-clear-btn");

const tooltip = document.createElement("div");
tooltip.className = "map-tooltip";
document.body.appendChild(tooltip);

const svg = d3.select(mapEl).append("svg").attr("class", "app-svg");
const zoomLayer = svg.append("g").attr("class", "zoom-layer");
const nationalLayer = zoomLayer.append("g").attr("class", "national-layer");
const countyLayer = zoomLayer.append("g").attr("class", "county-layer").style("display", "none");

const zoomControlEl = document.getElementById("zoom-control");
const zoomSlider = document.getElementById("zoom-slider");
const zoomInBtn = document.getElementById("zoom-in-btn");
const zoomOutBtn = document.getElementById("zoom-out-btn");
const MIN_SCALE = 1;
const MAX_SCALE = 8;

// User pan (drag) + zoom (slider/wheel/pinch), layered underneath the
// built-in national<->state drill-in animation, which drives nationalLayer's
// own transform independently. The national map itself is locked in place —
// no drag, no wheel/pinch/slider zoom — only state/district views are
// interactively pannable/zoomable; `mode` ("national" | "state", declared
// below) covers both state- and district-level views identically, so this
// one filter is all that's needed to scope the lock to national only.
const zoomBehavior = d3.zoom()
  .scaleExtent([MIN_SCALE, MAX_SCALE])
  .clickDistance(10) // tolerate a few px of jitter so clicking a state/county still works, not just dragging
  .filter((event) => mode === "state" && !event.ctrlKey && !event.button)
  .on("zoom", (event) => {
    zoomLayer.attr("transform", event.transform);
    if (zoomSlider) zoomSlider.value = event.transform.k;
  });

svg.call(zoomBehavior);

function resetZoom() {
  svg.call(zoomBehavior.transform, d3.zoomIdentity);
  if (zoomSlider) zoomSlider.value = MIN_SCALE;
}

function updateZoomExtents(width, height) {
  zoomBehavior
    .extent([[0, 0], [width, height]])
    .translateExtent([[-width, -height], [2 * width, 2 * height]]);
}

if (zoomSlider) {
  zoomSlider.addEventListener("input", () => {
    zoomBehavior.scaleTo(svg, +zoomSlider.value);
  });
}
if (zoomInBtn) {
  zoomInBtn.addEventListener("click", () => zoomBehavior.scaleBy(svg, 1.3));
}
if (zoomOutBtn) {
  zoomOutBtn.addEventListener("click", () => zoomBehavior.scaleBy(svg, 1 / 1.3));
}

let nationalGeojson = null; // currently-displayed national dataset (points into nationalGeojsonCache)
const nationalGeojsonCache = {}; // office type -> geojson, since the national map shows one office at a time
let currentNationalOfficeType = "SENATE"; // "SENATE" | "GOVERNOR" | "HOUSE" | "LIEUTENANT_GOVERNOR" | "ATTORNEY_GENERAL" | "SECRETARY_OF_STATE" — which office the national map shows
let noDataBannerTimeout = null; // auto-hides the "no race here" banner from clicking a non-drillable state
const countyGeojsonCache = {};
const racesCache = {};
const voterRegistrationGeojsonCache = {}; // `${fips}:${mode}` -> voter-registration.geojson
let voterRegistrationMode = "general"; // "general" | "republican" | "democratic" — which Voter Registration Map mode is active

// Single: clicking a county shows just that one's detail (existing
// behavior, untouched). Multi: clicking toggles a county in/out of a
// running set, highlighted on the map and summed in the left sidebar —
// works the same way across election results, Margin Maps, and Voter
// Registration Map, since it's keyed off whatever's already in each
// mode's own rendered geojson rather than a second data source.
let countySelectMode = "single"; // "single" | "multi"
const selectedCountyFips = new Set();
// Whatever geojson.features rendered most recently in ANY county-level
// view (renderCounties, renderDistrictCounties, or
// renderVoterRegistrationCounties) — the multiselect summary reads
// straight from this rather than re-fetching, so it can never show a
// number that doesn't match what's actually on screen.
let lastCountyFeatures = [];
// The statewide `summary` object from the most recent voter-registration
// geojson response (see routes_map.py) — carries the real statewide total
// for whichever mode is active, used only to show what % of that total
// the multiselected counties make up. null outside Voter Registration Map,
// where there's no equivalent single "statewide total" denominator.
let lastCountyGeojsonSummary = null;
// fips of whichever county the pointer is currently over, kept up to date
// by every county view's own mousemove/mouseleave handlers — lets the F
// hotkey (see the keydown listener below) select "whatever's under the
// cursor" without a separate hit-test, the same county a real click there
// would have hit.
let hoveredCountyFips = null;

// House mode's drill-down goes one level deeper than Senate/Governor's
// (national -> districts -> a district's counties, vs. national ->
// counties), so it needs its own place in the state machine.
let houseView = null; // null | "districts" | "district-counties" — meaningful only when mode === "state" && currentNationalOfficeType === "HOUSE"
let currentDistrictFips = null;
let houseViaAtLarge = false; // reached district-counties by auto-skipping a 1-district state, not a manual district click
let currentHouseElectionType = "GENERAL"; // "GENERAL" | "PRIMARY" — election type shown in a district's race list
const districtGeojsonCache = {}; // state fips -> districts.geojson
const districtCountiesCache = {}; // `${stateFips}:${districtFips}:${raceId}` -> counties.geojson clipped to that district
const districtRacesCache = {}; // `${stateFips}:${districtFips}` -> races array

// Margin Maps' Statewide view: a Hypothetical GOP/Dem Win scenario is a
// real selected race under the hood (see selectMarginScenario), so it
// reuses the same countyColor/showCountyDetail/fetchRaceResults machinery
// as every other office — this cache just tracks which race id backs each
// scenario per state.
const marginScenarioCache = {}; // state fips -> {GOP_51: raceId|null, DEM_51: raceId|null}
let activeMarginScenario = null; // "GOP_51" | "DEM_51" | null

let mode = "national"; // "national" | "state"
let currentStateFips = null;
let selectedRaceId = null;
let selectedRaceElectionType = null; // election_type of the currently-selected race, drives county color mode
let selectedRaceIsBlanketPrimary = false; // is_blanket_primary of the currently-selected race, drives party-label display
let currentElectionType = "GENERAL";
let currentOfficeType = "SENATE"; // "SENATE" | "GOVERNOR" | "LIEUTENANT_GOVERNOR" | "ATTORNEY_GENERAL" | "SECRETARY_OF_STATE" — which office's races the state sidebar shows
let countyColorMode = "MARGIN"; // "MARGIN" | "RAW" — how a county's fill color is computed, see countyColor
let candidateColorMap = {}; // candidate name -> hex color, rebuilt per race selection
let candidateColorFamilyCounts = { REP: 0, DEM: 0, OTHER: 0 }; // next shade index to hand out, per party family
// Identifies which contest the current colors belong to (office + party,
// deliberately excluding is_runoff) — a runoff shares its first round's key,
// so switching between the two round of the same contest reuses the same
// per-candidate colors instead of reassigning them.
let candidateColorFamilyKey = null;

function raceColorFamilyKey(r) {
  return `${r.office_type}:${r.district || ""}:${r.election_type}:${r.party || ""}`;
}

function resetCandidateColorMap() {
  candidateColorMap = {};
  candidateColorFamilyCounts = { REP: 0, DEM: 0, OTHER: 0 };
  candidateColorFamilyKey = null;
}

// Reset only when moving to a genuinely different contest — not when moving
// between a race and its own runoff, which should keep the same colors.
function ensureCandidateColorMapFor(r) {
  const key = raceColorFamilyKey(r);
  if (key !== candidateColorFamilyKey) {
    resetCandidateColorMap();
    candidateColorFamilyKey = key;
  }
}

function assignCandidateColor(name, party) {
  if (name in candidateColorMap) return;
  const family = partyColorFamily(party);
  const palette = paletteForFamily(family);
  const idx = candidateColorFamilyCounts[family]++;
  candidateColorMap[name] = palette[idx % palette.length];
}

function dims() {
  return { width: mapEl.clientWidth, height: mapEl.clientHeight };
}

function showBanner(text) {
  banner.style.display = "block";
  banner.textContent = text;
}

function hideBanner() {
  banner.style.display = "none";
}

// ---------- national view ----------

function officeTypeLabel(officeType = currentNationalOfficeType) {
  if (officeType === "SENATE") return "Senate";
  if (officeType === "GOVERNOR") return "Governor";
  if (officeType === "LIEUTENANT_GOVERNOR") return "Lieutenant Governor";
  if (officeType === "ATTORNEY_GENERAL") return "Attorney General";
  if (officeType === "SECRETARY_OF_STATE") return "Secretary of State";
  if (officeType === "BALLOT_MEASURE") return "Ballot Measure";
  if (officeType === "MARGIN_MAP") return "Margin Map";
  if (officeType === "VOTER_REGISTRATION") return "Voter Registration Map";
  return "House";
}

function statusColor(feature) {
  // Margin Maps has no single office backing the national view (no race to
  // derive a status/key-race verdict from) — every state gets the same
  // neutral fill and stays fully clickable regardless.
  if (currentNationalOfficeType === "MARGIN_MAP") return NO_RESULT_COLOR;
  // Voter Registration Map: a state with zero sourced county voter-
  // registration data (has_voter_registration_data false) gets a visibly
  // paler fill and isn't drillable — see the click handler below — rather
  // than looking identical to a state that actually has real data.
  if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    return feature.properties.has_voter_registration_data ? NO_RESULT_COLOR : NO_VOTER_DATA_COLOR;
  }
  if (feature.properties.is_key_race) return KEY_RACE_COLOR;
  const status = feature.properties.status; // NO_DATA | UPCOMING | LIVE | CALLED
  if (status === "NO_DATA") return STATUS_COLORS.NO_DATA;
  if (status === "UPCOMING") return STATUS_COLORS.UPCOMING;
  return STATUS_COLORS.PAST; // LIVE or CALLED — polls have closed somewhere in this state
}

// A single yes/no verdict per state — is this office's race happening here,
// and if so is it past or upcoming — not a breakdown of individual races.
const ONE_DAY_MS = 24 * 60 * 60 * 1000;

function formatCountdown(ms) {
  const totalSeconds = Math.max(0, Math.floor(ms / 1000));
  const pad = (n) => String(n).padStart(2, "0");
  const h = Math.floor(totalSeconds / 3600);
  const m = Math.floor((totalSeconds % 3600) / 60);
  const s = totalSeconds % 60;
  return `${pad(h)}:${pad(m)}:${pad(s)}`;
}

function nationalTooltipHtml(props) {
  if (currentNationalOfficeType === "MARGIN_MAP") {
    return `<strong>${props.name}</strong><br>Click to view Margin Map for ${props.name}`;
  }
  if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    if (!props.has_voter_registration_data) {
      return `<strong>${props.name}</strong><br>No voter registration data sourced yet`;
    }
    return `<strong>${props.name}</strong><br>Click to view Voter Registration Map for ${props.name}`;
  }
  const officeLabel = officeTypeLabel();
  const keyRaceLine = props.is_key_race ? `<div class="tooltip-key-race">★ KEY RACE</div>` : "";
  if (props.status === "NO_DATA") {
    return `<strong>${props.name}</strong>${keyRaceLine}<br>No ${officeLabel} race this cycle`;
  }
  if (props.status === "UPCOMING") {
    let line = `<strong>${props.name}</strong>${keyRaceLine}<br>${officeLabel} race — upcoming`;
    if (props.next_poll_close_et) {
      const d = new Date(props.next_poll_close_et);
      line += `<br>Polls close: ${d.toLocaleString("en-US", { timeZone: "America/New_York", dateStyle: "medium", timeStyle: "short" })} ET`;
      const msRemaining = d.getTime() - Date.now();
      if (msRemaining > 0 && msRemaining <= ONE_DAY_MS) {
        line += `<div class="tooltip-countdown">⏱ Polls close in ${formatCountdown(msRemaining)}</div>`;
      }
    }
    return line;
  }
  return `<strong>${props.name}</strong>${keyRaceLine}<br>${officeLabel} race — results available`;
}

// Ticks the tooltip's countdown once a second while the cursor sits still
// over a state whose polls close within 24h — mousemove alone only
// refreshes the displayed remaining time when the cursor actually moves,
// which would otherwise freeze the timer whenever the mouse holds still.
let countdownTimerId = null;
let countdownFips = null;

function stopCountdownTimer() {
  if (countdownTimerId !== null) {
    clearInterval(countdownTimerId);
    countdownTimerId = null;
    countdownFips = null;
  }
}

function updateCountdownTimer(props) {
  const closeMs = props.next_poll_close_et ? new Date(props.next_poll_close_et).getTime() - Date.now() : null;
  const withinWindow = props.status === "UPCOMING" && closeMs !== null && closeMs > 0 && closeMs <= ONE_DAY_MS;
  if (!withinWindow) {
    stopCountdownTimer();
    return;
  }
  if (countdownFips === props.fips) return; // already ticking for this state
  stopCountdownTimer();
  countdownFips = props.fips;
  countdownTimerId = setInterval(() => {
    tooltip.innerHTML = nationalTooltipHtml(props);
  }, 1000);
}

function fetchNationalGeojson(officeType = currentNationalOfficeType) {
  if (nationalGeojsonCache[officeType]) {
    nationalGeojson = nationalGeojsonCache[officeType];
    return Promise.resolve(nationalGeojson);
  }
  // Margin Maps and Voter Registration Map aren't backed by any one office
  // (no Senate/House/Governor race to scope the request to) — just the
  // plain state boundaries, since statusColor()/the click handler ignore
  // every per-state race property for these modes anyway.
  const url = (officeType === "MARGIN_MAP" || officeType === "VOTER_REGISTRATION")
    ? "/api/states.geojson"
    : `/api/states.geojson?office_type=${officeType}`;
  return fetch(url)
    .then((r) => {
      if (!r.ok) return r.json().then((body) => Promise.reject(body));
      return r.json();
    })
    .then((data) => {
      nationalGeojsonCache[officeType] = data;
      nationalGeojson = data;
      return data;
    });
}

function renderNational() {
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);

  const natPad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = d3.geoAlbersUsa().fitExtent([[natPad, natPad], [width - natPad, height - natPad]], nationalGeojson);
  const path = d3.geoPath(projection);

  const paths = nationalLayer.selectAll("path").data(nationalGeojson.features, (d) => d.properties.fips);

  paths
    .enter()
    .append("path")
    .attr("class", "state-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", statusColor)
    .attr("opacity", 1)
    // A state with no race for the currently-selected office this cycle
    // (e.g. Maryland has no 2026 Senate seat up) isn't drillable — recomputed
    // on every render so this stays correct when the Senate/Governor toggle
    // switches, not just on first paint. Not applicable to House: districts
    // are pure geography and are always explorable.
    // House always drills into a district list regardless of race status —
    // unlike Senate/Governor's single up-or-down statewide race, a state's
    // districts are always there to explore even if one office-level status
    // rollup came back NO_DATA (which shouldn't happen post-seeding, but
    // isn't the right signal to gate district navigation on either way).
    .classed("no-data", (d) => {
      if (currentNationalOfficeType === "VOTER_REGISTRATION") return !d.properties.has_voter_registration_data;
      if (currentNationalOfficeType === "HOUSE" || currentNationalOfficeType === "MARGIN_MAP") return false;
      return d.properties.status === "NO_DATA";
    })
    .on("mousemove", (event, d) => {
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = nationalTooltipHtml(d.properties);
      updateCountdownTimer(d.properties);
    })
    .on("mouseleave", () => {
      tooltip.style.display = "none";
      stopCountdownTimer();
    })
    .on("click", (event, d) => {
      if (currentNationalOfficeType === "VOTER_REGISTRATION") {
        if (!d.properties.has_voter_registration_data) {
          showBanner(`No voter registration data sourced for ${d.properties.name} yet.`);
          clearTimeout(noDataBannerTimeout);
          noDataBannerTimeout = setTimeout(hideBanner, 2500);
          return;
        }
        zoomIntoState(d.properties.fips, d.properties.name);
        return;
      }
      if (currentNationalOfficeType === "HOUSE" || currentNationalOfficeType === "MARGIN_MAP") {
        zoomIntoState(d.properties.fips, d.properties.name);
        return;
      }
      if (d.properties.status === "NO_DATA") {
        const officeLabel = officeTypeLabel();
        showBanner(`No ${officeLabel} race in ${d.properties.name} this cycle.`);
        clearTimeout(noDataBannerTimeout);
        noDataBannerTimeout = setTimeout(hideBanner, 2500);
        return;
      }
      zoomIntoState(d.properties.fips, d.properties.name);
    });

  paths.exit().remove();
  nationalLayer.attr("transform", null);
}

// ---------- state (county) view ----------

function countyColor(feature) {
  const props = feature.properties;
  if (!props.has_results) return NO_RESULT_COLOR;

  let base;
  if (selectedRaceElectionType === "PRIMARY" && candidateColorMap[props.leading_candidate]) {
    base = hexToRgb(candidateColorMap[props.leading_candidate]);
  } else {
    base = PARTY_RGB[(props.leading_party || "").toUpperCase()] || DEFAULT_PARTY_RGB;
  }

  // "Raw" mode: solid color for whoever led the county, no margin gradient —
  // same flat-fill path already used when there's no sourced margin at all
  // (e.g. only one candidate has a certified vote_pct), just applied by choice
  // rather than by data gap.
  if (countyColorMode === "RAW" || props.margin == null) {
    return `rgb(${base.join(",")})`;
  }
  const t = Math.min(props.margin / MARGIN_CAP, 1);
  const rgb = MARGIN_TINT_RGB.map((c, i) => Math.round(c + (base[i] - c) * t));
  return `rgb(${rgb.join(",")})`;
}

// showResult: winner/advanced are race-wide outcomes, so they're only shown
// where that's meaningful (the statewide summary) — suppressed at
// county-level breakdowns, where a "WINNER" tag would misleadingly suggest
// that candidate won this particular county rather than the whole race.
function candidateBadges(c, { showResult = true, blanketPrimary = false } = {}) {
  const badges = [];
  if (c.incumbent) badges.push('<span class="badge badge-incumbent">INC</span>');
  if (showResult) {
    if (c.winner) badges.push('<span class="badge badge-winner">WINNER</span>');
    else if (c.advanced) {
      const label = blanketPrimary ? "ADVANCES TO GENERAL" : "ADVANCES";
      badges.push(`<span class="badge badge-advanced">${label}</span>`);
    }
  }
  return badges.join("");
}

// Small visual fill bar for "X% reporting" — same underlying pct_reporting
// value already shown as text everywhere it's used; this is purely a visual
// complement, never a separate data source. `tooltip: true` swaps in the
// dark-background tooltip variant (see style.css) instead of the light
// county-panel one.
function reportingBarHtml(pctReporting, { tooltip = false } = {}) {
  if (pctReporting == null) return "";
  const pct = Math.min(100, Math.max(0, pctReporting * 100));
  const barClass = tooltip ? "tooltip-reporting-bar" : "reporting-bar";
  const fillClass = tooltip ? "tooltip-reporting-bar-fill" : "reporting-bar-fill";
  return `<div class="${barClass}"><div class="${fillClass}" style="width:${pct}%"></div></div>`;
}

function countyTooltipHtml(props) {
  if (!props.has_results) {
    return `<strong>${props.name}</strong><br>No results reported for this ${countyNoun(currentStateFips)}`;
  }
  const all = props.candidates || [];
  // No "uncontested" label at county granularity — see formatVoteLine.
  const shown = all.slice().sort((a, b) => (b.vote_pct ?? -1) - (a.vote_pct ?? -1)).slice(0, 3);
  const showParty = shouldShowPartyLabel(selectedRaceIsBlanketPrimary);
  const rows = shown
    .map((c) => {
      const color = selectedRaceElectionType === "PRIMARY" ? candidateColorMap[c.name] : null;
      const swatch = color ? `<span class="color-swatch" style="background:${color}"></span>` : "";
      const photo = c.photo_url ? `<img class="candidate-photo" src="${c.photo_url}" alt="" loading="lazy">` : "";
      const badges = candidateBadges(c, { showResult: false });
      const partyLabel = showParty ? ` (${abbreviateParty(c.party)})` : "";
      return `<div class="tooltip-candidate">${photo}${swatch}${c.name}${partyLabel}${badges}: ${formatVoteLine(c)}</div>`;
    })
    .join("");
  const moreLine = all.length > 3
    ? `<div class="tooltip-more">+${all.length - 3} more candidate(s)</div>`
    : "";
  const marginLine = props.margin != null
    ? `<div class="tooltip-margin">Margin: ${(props.margin * 100).toFixed(1)} pts</div>`
    : "";
  const reportingLine = props.pct_reporting != null
    ? `${reportingBarHtml(props.pct_reporting, { tooltip: true })}<div class="tooltip-reporting">${(props.pct_reporting * 100).toFixed(0)}% reporting${props.is_final ? " — FINAL" : ""}</div>`
    : "";
  return `<strong>${props.name}</strong>${rows}${moreLine}${marginLine}${reportingLine}`;
}

// Alaska's counties straddle the antimeridian — the Aleutian Islands run
// from about -179° to +179° longitude, so under a plain Mercator projection
// centered on the prime meridian that reads as spanning nearly the entire
// 360° width of the globe, and fitExtent's auto-computed scale shrinks the
// whole state down to a sliver in the corner (confirmed empirically: this
// app's own Alaska county geometry spans -179.15 to 179.78). Rotating the
// projection 180° first moves that seam to the middle of the Atlantic —
// nowhere near Alaska — so fitExtent measures Alaska's true, narrow extent
// instead.
const ALASKA_ROTATE = [180, 0];

// Hawaii's Honolulu County legitimately extends across the whole
// Papahānaumokuākea/Northwestern Hawaiian Islands chain out to Kure Atoll,
// over a thousand uninhabited miles from the main islands (confirmed
// empirically: this app's own Hawaii county geometry spans -178.33 to
// -154.81 longitude — no antimeridian crossing, just a genuinely huge real
// extent). Fitting the projection to that full span would shrink the 8
// populated islands — the only ones with any voters or results — down to a
// speck. Fitting to this fixed bounding box of just the main archipelago
// instead keeps the state's real geometry (still rendered in full; the
// remote islands just draw off past the edges) while framing the zoom on
// the part anyone actually looks at.
// Winding order matters here in a way plain GeoJSON consumers don't usually
// have to think about: d3-geo treats ring polygons as spherical, and a
// counter-clockwise ring (the RFC 7946 convention most GeoJSON tools use)
// is read as its OWN complement — "everywhere on Earth except this box,"
// i.e. nearly the whole globe. This ring is deliberately wound clockwise
// (SW -> NW -> NE -> SE -> close) so it means the small box it looks like.
const HAWAII_MAIN_ISLANDS_BBOX = {
  type: "Feature",
  geometry: {
    type: "Polygon",
    coordinates: [[
      [-160.4, 18.8], [-160.4, 22.3], [-154.6, 22.3], [-154.6, 18.8], [-160.4, 18.8],
    ]],
  },
};

// Shared by every state-scoped county/district map (renderCounties,
// renderVoterRegistrationCounties, renderDistricts, renderDistrictCounties)
// — a plain fitExtent on Alaska's or Hawaii's true county geometry badly
// under-scales both, for the two different real geographic reasons
// explained above. Every other state fits normally, unchanged.
function fitStateProjection(geojson, extent) {
  const projection = d3.geoMercator();
  if (currentStateFips === "02") {
    return projection.rotate(ALASKA_ROTATE).fitExtent(extent, geojson);
  }
  if (currentStateFips === "15") {
    return projection.fitExtent(extent, HAWAII_MAIN_ISLANDS_BBOX);
  }
  return projection.fitExtent(extent, geojson);
}

function renderCounties(geojson) {
  lastCountyFeatures = geojson.features || [];
  lastCountyGeojsonSummary = null;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  // fitExtent (instead of fitSize) with inset bounds leaves a margin around the
  // county shapes so the state appears slightly zoomed out rather than edge-to-edge.
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitStateProjection(geojson, [[pad, pad], [width - pad, height - pad]]);
  const path = d3.geoPath(projection);

  const paths = countyLayer.selectAll("path").data(geojson.features, (d) => d.properties.fips);

  paths
    .enter()
    .append("path")
    .attr("class", "county-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", countyColor)
    .classed("selected", (d) => selectedCountyFips.has(d.properties.fips))
    .on("mousemove", (event, d) => {
      hoveredCountyFips = d.properties.fips;
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = countyTooltipHtml(d.properties);
    })
    .on("mouseleave", () => {
      hoveredCountyFips = null;
      tooltip.style.display = "none";
    })
    .on("click", (event, d) => {
      if (countySelectMode === "multi") {
        toggleCountySelection(d.properties.fips);
        return;
      }
      showCountyDetail(d.properties.fips, d.properties.name);
    });
  renderMultiselectSummary();

  paths.exit().remove();
}

function loadCounties(fips, raceId) {
  const key = `${fips}:${raceId || ""}`;
  // The no-race-selected view (raceId null) never carries live results —
  // has_results is always false without a race_id, see state_counties_
  // geojson — so re-fetching identical bytes every time a state is
  // revisited is pure waste; reuse whatever's already cached. A specific
  // race's view always re-fetches, since the WebSocket live-update handler
  // below depends on this call reaching the network to pick up new results.
  if (!raceId && countyGeojsonCache[key]) {
    const geojson = countyGeojsonCache[key];
    if (selectedRaceElectionType === "PRIMARY") {
      extendCandidateColorMapFromCounties(geojson);
    }
    renderCounties(geojson);
    return Promise.resolve(geojson);
  }
  const url = raceId
    ? `/api/state/${fips}/counties.geojson?race_id=${raceId}`
    : `/api/state/${fips}/counties.geojson`;
  return fetch(url)
    .then((r) => r.json())
    .then((geojson) => {
      countyGeojsonCache[key] = geojson;
      if (selectedRaceElectionType === "PRIMARY") {
        extendCandidateColorMapFromCounties(geojson);
      }
      renderCounties(geojson);
      return geojson;
    });
}

// The value each mode's shading is driven by: General mode shades by each
// county's raw registered-voter count. Republican/Democratic modes shade by
// pct_of_state instead — each county's share of that PARTY's statewide
// registered-voter total (county's party count ÷ sum of every county's
// party count in this state), i.e. "how much of the state's Republican (or
// Democratic) vote strength sits in this one county" rather than the raw
// headcount. Both are real, sourced-data-only figures returned by the
// endpoint — never estimated client-side.
function voterRegistrationValue(feature, mode) {
  return mode === "general" ? feature.properties.registered_voters : feature.properties.pct_of_state;
}

// General mode: white (least) -> black (most). Republican/Democratic modes:
// white -> that party's own color (same PARTY_RGB used everywhere else in
// this app), so a party map never reads as a plain grayscale map with a
// different label. Always scaled to the state's own min/max (not a fixed
// national scale) since the point is relative standing within the state,
// not an absolute count/share. Counties with no sourced data for this
// specific mode get the same neutral "no data" fill used everywhere else
// in the app, never an invented shade.
function voterRegistrationScale(geojson, mode) {
  const values = (geojson.features || [])
    .filter((f) => f.properties.has_data)
    .map((f) => voterRegistrationValue(f, mode));
  if (!values.length) return () => NO_RESULT_COLOR;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const targetRgb = mode === "republican" ? PARTY_RGB.REP
    : mode === "democratic" ? PARTY_RGB.DEM
    : mode === "other" ? THIRD_PARTY_RGB
    : [0, 0, 0];
  const mix = (t) => {
    const v = (channel) => Math.round(255 + (channel - 255) * t);
    return `rgb(${v(targetRgb[0])},${v(targetRgb[1])},${v(targetRgb[2])})`;
  };
  if (min === max) {
    return (feature) => (feature.properties.has_data ? mix(0.5) : NO_RESULT_COLOR);
  }
  const scale = d3.scaleLinear().domain([min, max]).range([0, 1]).clamp(true);
  return (feature) => {
    if (!feature.properties.has_data) return NO_RESULT_COLOR;
    return mix(scale(voterRegistrationValue(feature, mode)));
  };
}

function voterRegistrationModeNoun(mode) {
  if (mode === "republican") return "registered Republicans";
  if (mode === "democratic") return "registered Democrats";
  if (mode === "other") return "registered Third Party/Independent Voters";
  return "registered voters";
}

// Shared by the statewide General-mode breakdown panel and the multiselect
// card's own combined breakdown (see partyBreakdownSummaryHtml and
// renderMultiselectSummary) — dem/rep/other counts in, a stacked bar plus
// a legend sorted largest-share-first out. Percentages are of the three
// parties' own combined total, matching how routes_map.py itself computes
// "other" (registered_voters minus the two major-party columns) — never
// re-derived from a different denominator.
function partyBreakdownHtml({ dem, rep, other }) {
  const total = dem + rep + other;
  const pct = (n) => (total ? ((n / total) * 100).toFixed(1) : "0.0");
  const parties = [
    { cls: "dem", label: "Democratic", color: "#2166ac", n: dem },
    { cls: "rep", label: "Republican", color: "#b2182b", n: rep },
    { cls: "other", label: "Other/Independent", color: "#762a83", n: other },
  ].sort((a, b) => b.n - a.n);
  const bar = `<div class="party-stack-bar">${parties
    .map((p) => (total ? `<div class="party-stack-segment ${p.cls}" style="width:${(p.n / total) * 100}%"></div>` : ""))
    .join("")}</div>`;
  const legend = `<div class="party-stack-legend">${parties
    .map((p) => `<div class="party-stack-legend-item"><span class="color-swatch" style="background:${p.color}"></span>${p.label}: ${p.n.toLocaleString()} (${pct(p.n)}%)</div>`)
    .join("")}</div>`;
  return `${bar}${legend}`;
}

// General mode's own per-county D/R/O split (see routes_map.py's
// has_party_breakdown/dem_registered_voters/rep_registered_voters/
// other_registered_voters) — a compact line under the county's total,
// shown only when this specific county actually has both major-party
// columns sourced. Omitted, never a fabricated 0%/0%/0% row, otherwise.
// Kept in a fixed D/R/O order (unlike the statewide/multiselect legends,
// which sort largest-share-first) since it's one short inline line, not a
// list, and reordering it per county would make it harder to scan while
// hovering across many counties in a row.
function partyBreakdownTooltipHtml(props) {
  if (!props.has_party_breakdown) return "";
  const total = props.registered_voters;
  const fmt = (n) => `${n.toLocaleString()} (${total ? ((n / total) * 100).toFixed(0) : "0"}%)`;
  return `<div class="tooltip-party-breakdown">
    <span class="tooltip-party-dem">D ${fmt(props.dem_registered_voters)}</span> &middot;
    <span class="tooltip-party-rep">R ${fmt(props.rep_registered_voters)}</span> &middot;
    <span class="tooltip-party-other">O ${fmt(props.other_registered_voters)}</span>
  </div>`;
}

function voterRegistrationTooltipHtml(props, mode) {
  if (!props.has_data) {
    return `<strong>${props.name}</strong><br>No ${voterRegistrationModeNoun(mode)} data for this ${countyNoun(currentStateFips)}`;
  }
  const pct = props.pct_of_state != null ? `${(props.pct_of_state * 100).toFixed(1)}%` : "—";
  const count = props.registered_voters.toLocaleString();
  if (mode === "general") {
    return `<strong>${props.name}</strong><br>${count} ${voterRegistrationModeNoun(mode)}<br>${pct} of state total${partyBreakdownTooltipHtml(props)}`;
  }
  // Republican/Democratic modes shade by this percentage (this county's
  // share of the state's total party voters), so it leads here too.
  return `<strong>${props.name}</strong><br>${pct} of statewide ${voterRegistrationModeNoun(mode)}<br>${count} ${voterRegistrationModeNoun(mode)}`;
}

function renderVoterRegistrationCounties(geojson, mode = voterRegistrationMode) {
  lastCountyFeatures = geojson.features || [];
  lastCountyGeojsonSummary = geojson.summary || null;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitStateProjection(geojson, [[pad, pad], [width - pad, height - pad]]);
  const path = d3.geoPath(projection);
  const colorFor = voterRegistrationScale(geojson, mode);

  const paths = countyLayer.selectAll("path").data(geojson.features, (d) => d.properties.fips);

  const showTooltip = (event, d) => {
    hoveredCountyFips = d.properties.fips;
    tooltip.style.display = "block";
    tooltip.style.left = `${event.pageX + 12}px`;
    tooltip.style.top = `${event.pageY + 12}px`;
    tooltip.innerHTML = voterRegistrationTooltipHtml(d.properties, mode);
  };

  paths
    .enter()
    .append("path")
    .attr("class", "county-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", colorFor)
    .classed("selected", (d) => selectedCountyFips.has(d.properties.fips))
    .on("mousemove", showTooltip)
    .on("mouseleave", () => {
      hoveredCountyFips = null;
      tooltip.style.display = "none";
    })
    // Single mode: click shows the same info as hover — needed on touch
    // devices with no hover state, matches hovering exactly rather than
    // opening a separate panel (there's no county-detail panel in this
    // mode). Multi mode: click toggles selection instead, same as every
    // other county view.
    .on("click", (event, d) => {
      if (countySelectMode === "multi") {
        toggleCountySelection(d.properties.fips);
        return;
      }
      showTooltip(event, d);
    });

  paths.exit().remove();
  renderMultiselectSummary();
}

// Right-sidebar total for the currently-selected mode — sourced entirely
// from the endpoint's own `summary` (never recomputed/estimated client
// side), so it's always exactly the sum of the same counties the map
// itself is shading. Shows "data unavailable" rather than a 0 whenever no
// county in this state has data for the selected mode (the common case
// for Republican/Democratic outside the handful of states that publish
// county-level party registration).
function voterRegistrationModeTitle(mode) {
  if (mode === "republican") return "Total Registered Republicans";
  if (mode === "democratic") return "Total Registered Democrats";
  if (mode === "other") return "Total Third Party/Independent Voters";
  return "Total Voter Registration";
}

// Statewide D/R/O split for General mode (see routes_map.py's
// summary.party_breakdown) — computed there only from counties that
// actually have both major-party columns sourced, never estimated from
// the state total shown above it. Omitted entirely (no bar, no section)
// when no county in this state has that data yet — same
// gap-disclosure convention as the rest of the Voter Registration Map.
function partyBreakdownSummaryHtml(summary, nounPlural) {
  const pb = summary.party_breakdown;
  if (!pb) return "";
  return `
    <div class="voter-registration-party-breakdown">
      <h4>Party Breakdown</h4>
      ${partyBreakdownHtml(pb)}
      <p class="voter-registration-coverage">Party data from ${pb.counties_with_data.toLocaleString()} ${nounPlural} with data.</p>
    </div>`;
}

function renderVoterRegistrationSummary(geojson, mode) {
  const summary = geojson.summary || { total: 0, counties_with_data: 0, counties_total: 0 };
  const colorClass = mode === "republican" ? "rep" : mode === "democratic" ? "dem" : mode === "other" ? "other" : "";
  const nounPlural = countyNoun(currentStateFips, { plural: true });
  if (!summary.counties_with_data) {
    raceSummaryEl.innerHTML = `
      <div class="voter-registration-summary">
        <h3>${voterRegistrationModeTitle(mode)}</h3>
        <p class="hint">Data unavailable — no ${countyNoun(currentStateFips)}-level ${voterRegistrationModeNoun(mode)} data has been sourced for this state yet.</p>
      </div>`;
    return;
  }
  const breakdownHtml = mode === "general" ? partyBreakdownSummaryHtml(summary, nounPlural) : "";
  raceSummaryEl.innerHTML = `
    <div class="voter-registration-summary">
      <h3>${voterRegistrationModeTitle(mode)}</h3>
      <div class="voter-registration-total-number ${colorClass}">${summary.total.toLocaleString()}</div>
      <p class="voter-registration-coverage">Across ${summary.counties_with_data.toLocaleString()} of ${summary.counties_total.toLocaleString()} ${nounPlural} with data.</p>
      ${breakdownHtml}
    </div>`;
}

function loadVoterRegistrationCounties(fips, mode = voterRegistrationMode) {
  const key = `${fips}:${mode}`;
  if (voterRegistrationGeojsonCache[key]) {
    const geojson = voterRegistrationGeojsonCache[key];
    renderVoterRegistrationCounties(geojson, mode);
    renderVoterRegistrationSummary(geojson, mode);
    return Promise.resolve(geojson);
  }
  return fetch(`/api/state/${fips}/voter-registration.geojson?mode=${mode}`)
    .then((r) => r.json())
    .then((geojson) => {
      voterRegistrationGeojsonCache[key] = geojson;
      renderVoterRegistrationCounties(geojson, mode);
      renderVoterRegistrationSummary(geojson, mode);
      return geojson;
    });
}

// Switches modes without the full enterVoterRegistrationView transition —
// used by the sidebar's three mode buttons while already viewing a state.
function selectVoterRegistrationMode(mode) {
  if (mode === voterRegistrationMode || !currentStateFips) {
    voterRegistrationMode = mode;
    return;
  }
  voterRegistrationMode = mode;
  if (voterRegistrationModeToggleEl) {
    voterRegistrationModeToggleEl.querySelectorAll("button[data-vp-mode]").forEach((b) => {
      b.classList.toggle("active", b.dataset.vpMode === mode);
    });
  }
  loadVoterRegistrationCounties(currentStateFips, mode);
}

// A single-candidate race always reads "This race is uncontested" — that
// line never disappears just because a real vote count/share happens to be
// sourced for the sole candidate — but when one is, it's shown above the
// label (data first, "uncontested" underneath) rather than hidden. No data
// at all -> just the plain uncontested line, no invented/placeholder
// numbers. (A contested race with no data yet still falls through to "—".)
// The exception is a sourced 0-vote count (no ballots counted yet, not a
// real result) — that's not data worth showing alongside "uncontested",
// so it's suppressed down to the plain uncontested line too.
// `uncontested` is only ever true for a statewide/district-level row —
// callers rendering a per-county breakdown (see candidateRowsHtml's
// countyLevel option and countyTooltipHtml) never set it, since the label
// describes the race as a whole and would just repeat on every county row.
function formatVoteLine(c, uncontested = false) {
  const pct = c.vote_pct != null ? `${(c.vote_pct * 100).toFixed(1)}%` : "";
  const votes = c.votes != null ? c.votes.toLocaleString() : "";
  const dataLine = pct && votes ? `${pct} — ${votes}` : (pct || votes);
  if (uncontested) {
    if (!dataLine || c.votes === 0) {
      return "This race is uncontested";
    }
    return `${dataLine}<br>This race is uncontested`;
  }
  return dataLine || "—";
}

function candidateRowsHtml(candidates, { showResult = true, blanketPrimary = false, countyLevel = false } = {}) {
  // A single candidate isn't a vote-share result to report — just note the
  // race is uncontested, rather than showing an empty/placeholder value.
  // Not at the county level, though (see formatVoteLine) — the "uncontested"
  // label describes the whole race, not a single county's tally, so it's
  // left off there and every county row just shows its own data or "—".
  const uncontested = !countyLevel && candidates.length === 1;
  const showParty = shouldShowPartyLabel(blanketPrimary);
  return candidates
    .slice()
    .sort((a, b) => (b.vote_pct ?? -1) - (a.vote_pct ?? -1))
    .map((c) => {
      const color = selectedRaceElectionType === "PRIMARY" ? candidateColorMap[c.name] : null;
      const swatch = color ? `<span class="color-swatch" style="background:${color}"></span>` : "";
      const photo = c.photo_url ? `<img class="candidate-photo" src="${c.photo_url}" alt="" loading="lazy">` : "";
      const rowClass = showResult ? (c.winner ? " winner" : c.advanced ? " advanced" : "") : "";
      const partyLabel = showParty ? ` (${abbreviateParty(c.party)})` : "";
      return `<div class="candidate-row${rowClass}"><span>${photo}${swatch}${c.name}${partyLabel}${candidateBadges(c, { showResult, blanketPrimary })}</span><span>${formatVoteLine(c, uncontested)}</span></div>`;
    })
    .join("");
}

function buildCandidateColorMap(candidates) {
  // Whether this starts from empty or continues a runoff's first-round
  // colors is decided by the caller (see ensureCandidateColorMapFor) —
  // assignCandidateColor leaves any already-colored name untouched, so a
  // runoff candidate keeps the color they had in the first round. New
  // candidates arrive sorted by vote share, so within each party family the
  // front-runner claims that family's most distinct unused shade first.
  (candidates || []).forEach((c) => assignCandidateColor(c.name, c.party));
}

// Some races (e.g. Nevada) only have county-level results, no statewide
// snapshot, so the statewide-derived color map above can come back empty or
// incomplete. Fill in any county-leading candidates not already assigned a
// color, continuing the same per-family shade sequence rather than
// reassigning colors already handed out.
function extendCandidateColorMapFromCounties(geojson) {
  (geojson.features || []).forEach((f) => {
    const name = f.properties.leading_candidate;
    if (name) assignCandidateColor(name, f.properties.leading_party);
  });
}

// Re-applied on every county-view render (not just when the selection
// changes) so the highlight survives a re-render triggered by something
// else entirely — switching races, switching Voter Registration Map mode,
// a live-results WebSocket update — without needing every one of those
// call sites to remember to reapply it themselves.
function applySelectedCountyHighlight() {
  countyLayer.selectAll("path.county-path")
    .classed("selected", (d) => selectedCountyFips.has(d.properties.fips));
}

function clearCountySelection() {
  selectedCountyFips.clear();
  hoveredCountyFips = null;
  applySelectedCountyHighlight();
  renderMultiselectSummary();
}

// Called at every "load into a [county] map" transition (entering a state,
// Margin Map, Voter Registration Map, House district list, or a specific
// district's counties) so Single is always where someone lands, regardless
// of whichever mode was active in whatever they were looking at before —
// arriving already in Multiselect from an unrelated previous state/map
// type would be a carried-over surprise, not a deliberate choice. Plain
// clearCountySelection() alone only empties the selection, not the mode
// itself; this does both, plus keeps the toggle buttons' active state in
// sync since renderMultiselectSummary reads countySelectMode directly.
// Takes the fips of the state being entered explicitly (rather than
// reading currentStateFips) because every call site invokes this before
// updating currentStateFips itself — reading the global here would still
// see the previous state and show the wrong hotkey-hint noun for one
// render.
function resetCountySelectMode(fips = currentStateFips) {
  countySelectMode = "single";
  if (countySelectModeToggleEl) {
    countySelectModeToggleEl.querySelectorAll("button[data-select-mode]").forEach((b) =>
      b.classList.toggle("active", b.dataset.selectMode === "single")
    );
  }
  updateCountySelectHotkeyHint(fips);
  clearCountySelection();
}

// The F/D/R hotkey legend under the mode toggle (see map.html) is static
// markup, not re-rendered on every county-view load the way tooltips/
// summaries are — has to be kept in sync explicitly whenever the state
// being viewed changes, so "hovered county" reads correctly for Louisiana/
// Alaska/Maine instead of always saying "county".
function updateCountySelectHotkeyHint(fips) {
  if (!countySelectModeHotkeysEl) return;
  const noun = countyNoun(fips);
  countySelectModeHotkeysEl.innerHTML = `Multiselect hotkeys: <kbd>F</kbd> add hovered ${noun} &middot; <kbd>D</kbd> remove hovered ${noun} &middot; <kbd>R</kbd> clear selection`;
}

function toggleCountySelection(fips) {
  if (selectedCountyFips.has(fips)) {
    selectedCountyFips.delete(fips);
  } else {
    selectedCountyFips.add(fips);
  }
  applySelectedCountyHighlight();
  renderMultiselectSummary();
}

// Add-only/remove-only variants for the F/D hotkeys (see the keydown
// listener below) — unlike a map click, which still toggles either way,
// F should only ever add and D should only ever remove, so repeatedly
// pressing the "wrong" one for an already-add/removed county is just a
// no-op rather than flipping it back.
function addCountySelection(fips) {
  if (selectedCountyFips.has(fips)) return;
  selectedCountyFips.add(fips);
  applySelectedCountyHighlight();
  renderMultiselectSummary();
}

function removeCountySelection(fips) {
  if (!selectedCountyFips.has(fips)) return;
  selectedCountyFips.delete(fips);
  applySelectedCountyHighlight();
  renderMultiselectSummary();
}

// The running total shown in the left sidebar while in multiselect mode —
// "whatever the map is measuring," read straight from lastCountyFeatures
// (the same data already driving the map's own fill colors and hover
// tooltips) rather than a second fetch, so it can never disagree with what
// the map itself shows. Deliberately doesn't list which counties make up
// the selection (see the removed #multiselect-county-list) — only the
// combined totals. Two shapes, matching the two kinds of per-county data
// this app has, both rendered as the same kind of clean, boxed card the
// statewide results panel uses (see renderRaceSummary/candidateRowsHtml):
//   - Voter Registration Map: each county carries one number
//     (registered_voters, already scoped to whichever party mode is
//     active by the endpoint itself) — plain sum, plus that sum's share of
//     the real statewide total from the endpoint's own `summary` (see
//     lastCountyGeojsonSummary) — never a client-side-estimated percentage.
//   - Election results / Margin Maps: each county carries a list of
//     candidates with their own vote counts — summed per candidate name
//     across the selected counties (photo, party, and vote share rendered
//     exactly like a statewide candidate-row), since "whatever the map is
//     measuring" here is who's ahead, not just a count.
function renderMultiselectSummary() {
  if (!multiselectSummaryEl) return;
  if (countySelectMode !== "multi") {
    multiselectSummaryEl.classList.add("hidden");
    return;
  }
  multiselectSummaryEl.classList.remove("hidden");
  if (multiselectSummaryTitleEl) {
    multiselectSummaryTitleEl.textContent = `Selected ${countyNoun(currentStateFips, { plural: true, capitalize: true })}`;
  }

  const selected = lastCountyFeatures.filter((f) => selectedCountyFips.has(f.properties.fips));
  const nounSingular = countyNoun(currentStateFips);
  const nounPlural = countyNoun(currentStateFips, { plural: true });

  if (!selected.length) {
    multiselectTotalsEl.innerHTML = `<p class="hint">Click ${nounPlural} on the map to add them.</p>`;
    return;
  }

  if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    const withData = selected.filter((f) => f.properties.has_data);
    const total = withData.reduce((sum, f) => sum + f.properties.registered_voters, 0);
    const noun = voterRegistrationModeNoun(voterRegistrationMode);
    const missing = selected.length - withData.length;
    const missingLine = missing
      ? `<p class="hint">${missing} selected ${missing === 1 ? `${nounSingular} has` : `${nounPlural} have`} no data for this mode.</p>`
      : "";
    const statewideTotal = lastCountyGeojsonSummary && lastCountyGeojsonSummary.total;
    const pctLine = statewideTotal
      ? `<p class="multiselect-pct-of-state">${((total / statewideTotal) * 100).toFixed(1)}% of the statewide total.</p>`
      : "";

    // General mode's own combined D/R/O split across the selected
    // counties — same has_party_breakdown gate the tooltip/statewide panel
    // use, summed only over counties that actually carry it. Omitted
    // entirely (not a partial/estimated split) when none of the selected
    // counties have party data sourced.
    let partyBreakdownSection = "";
    if (voterRegistrationMode === "general") {
      const withParty = withData.filter((f) => f.properties.has_party_breakdown);
      if (withParty.length) {
        const sums = withParty.reduce(
          (acc, f) => {
            acc.dem += f.properties.dem_registered_voters;
            acc.rep += f.properties.rep_registered_voters;
            acc.other += f.properties.other_registered_voters;
            return acc;
          },
          { dem: 0, rep: 0, other: 0 }
        );
        const partyMissing = withData.length - withParty.length;
        const partyMissingLine = partyMissing
          ? `<p class="hint">${partyMissing} selected ${partyMissing === 1 ? nounSingular : nounPlural} with no party data.</p>`
          : "";
        partyBreakdownSection = `
          <div class="voter-registration-party-breakdown">
            <h4>Party Breakdown</h4>
            ${partyBreakdownHtml(sums)}
            ${partyMissingLine}
          </div>`;
      }
    }

    multiselectTotalsEl.innerHTML = `
      <div class="multiselect-results-card">
        <div class="multiselect-total-number">${total.toLocaleString()}</div>
        <p class="multiselect-total-label">${noun} — ${withData.length} of ${selected.length} selected ${selected.length === 1 ? nounSingular : nounPlural} with data</p>
        ${pctLine}
        ${partyBreakdownSection}
      </div>
      ${missingLine}`;
    return;
  }

  // Election results (Senate/House/Governor) and Margin Maps both render
  // through renderCounties/renderDistrictCounties and share this same
  // has_results/candidates shape.
  const withResults = selected.filter((f) => f.properties.has_results);
  const totalsByCandidate = new Map(); // name -> { votes, party, photoUrl }
  let grandTotal = 0;
  for (const f of withResults) {
    for (const c of f.properties.candidates || []) {
      if (c.votes == null) continue;
      const entry = totalsByCandidate.get(c.name) || { votes: 0, party: c.party, photoUrl: c.photo_url || null };
      entry.votes += c.votes;
      if (!entry.photoUrl && c.photo_url) entry.photoUrl = c.photo_url;
      totalsByCandidate.set(c.name, entry);
      grandTotal += c.votes;
    }
  }
  const missing = selected.length - withResults.length;
  const missingLine = missing
    ? `<p class="hint">${missing} selected ${missing === 1 ? `${nounSingular} has` : `${nounPlural} have`} no results yet.</p>`
    : "";
  if (!totalsByCandidate.size) {
    multiselectTotalsEl.innerHTML = `<p class="hint">No results reported yet for the selected ${nounPlural}.</p>${missingLine}`;
    return;
  }
  const showParty = shouldShowPartyLabel(selectedRaceIsBlanketPrimary);
  const rows = [...totalsByCandidate.entries()]
    .sort((a, b) => b[1].votes - a[1].votes)
    .map(([name, { votes, party, photoUrl }]) => {
      const color = selectedRaceElectionType === "PRIMARY" ? candidateColorMap[name] : null;
      const swatch = color ? `<span class="color-swatch" style="background:${color}"></span>` : "";
      const photo = photoUrl ? `<img class="candidate-photo" src="${photoUrl}" alt="" loading="lazy">` : "";
      const partyLabel = showParty ? ` (${abbreviateParty(party)})` : "";
      const pct = grandTotal ? ((votes / grandTotal) * 100).toFixed(1) : "0.0";
      return `<div class="candidate-row"><span>${photo}${swatch}${name}${partyLabel}</span><span>${votes.toLocaleString()} (${pct}%)</span></div>`;
    })
    .join("");
  multiselectTotalsEl.innerHTML = `
    <div class="multiselect-results-card">
      <h4>Combined Results — ${withResults.length} ${withResults.length === 1 ? nounSingular : nounPlural}</h4>
      ${rows}
    </div>
    ${missingLine}`;
}

function showCountyDetail(countyFips, countyName) {
  if (!selectedRaceId) {
    countyDetailEl.innerHTML = `<h4>${countyName}</h4><p class="hint">Select a race to see results.</p>`;
    return;
  }
  fetch(`/api/state/${currentStateFips}/race/${selectedRaceId}/county/${countyFips}`)
    .then((r) => r.json())
    .then((data) => {
      if (!data.available) {
        countyDetailEl.innerHTML = `<h4>${countyName}</h4><p class="hint">No ${countyNoun(currentStateFips)}-level breakdown for this race.</p>`;
        return;
      }
      // County-level data is always first-choice only — the state doesn't
      // publish per-county ranked-choice round tabulations, only a
      // statewide one (see the RCV rounds shown in the statewide panel).
      const rcvCaveat = data.is_rcv_statewide
        ? `<p class="hint">First-choice results — this race went to ranked-choice tabulation; ${countyNoun(currentStateFips)}-level round data isn’t published.</p>`
        : "";
      countyDetailEl.innerHTML = `
        <h4>${countyName}</h4>
        ${rcvCaveat}
        ${candidateRowsHtml(data.candidates, { showResult: false, countyLevel: true, blanketPrimary: !!data.is_blanket_primary })}
        ${reportingBarHtml(data.pct_reporting)}
        <div class="reporting">${(data.pct_reporting * 100).toFixed(0)}% reporting${data.is_final ? " — FINAL" : ""}</div>
      `;
    });
}

// One round of ranked-choice tabulation: that round's standings plus
// whoever was eliminated afterward (everyone else implicitly advances to
// the next round — there's no separate "advanced" list to render).
function rcvRoundHtml(round) {
  const eliminatedLine = round.eliminated
    ? `<div class="rcv-eliminated">Eliminated: ${round.eliminated.join(", ")}</div>`
    : "";
  return `
    <div class="rcv-round">
      <h4 class="round-label">Round ${round.round}</h4>
      ${candidateRowsHtml(round.candidates)}
      ${eliminatedLine}
    </div>
  `;
}

// Aggregate polling — a plain average of every real, sourced poll on file
// for this race (see ingestion/load_polls.py), shown as a horizontal bar
// per candidate. A poll from a pollster with a known partisan lean is
// included, not excluded, but the backend has already corrected it toward
// zero lean (see _apply_house_effect in routes_map.py) using that
// pollster's independently-measured bias before it factored into the
// average — pollLinks below labels which ones so that's never presented as
// an unadjusted number. Most races have no polls on file at all (public
// polling essentially only exists for competitive Senate/Governor races),
// which renders as an honest "no polling available" rather than an empty
// section.
function pollBarRowHtml(c) {
  const pct = c.avg_pct * 100;
  const family = partyColorFamily(c.party).toLowerCase();
  const partyLabel = abbreviateParty(c.party);
  return `
    <div class="poll-bar-row">
      <div class="poll-bar-label">${c.name}${partyLabel ? ` (${partyLabel})` : ""}</div>
      <div class="poll-bar-track">
        <div class="poll-bar-track-bg"><div class="poll-bar-fill ${family}" style="width: ${pct.toFixed(1)}%"></div></div>
        <div class="poll-bar-pct">${pct.toFixed(1)}%</div>
      </div>
    </div>
  `;
}

// Deliberately no pollster names/links in this panel — just the aggregate
// bar chart plus how many polls and how recent, per the user's call to drop
// source identification from the display. The underlying Poll rows still
// carry pollster/date/source_url (see the API response), so that provenance
// isn't lost, just not shown here.
// targetEl/trendId let this same renderer serve both the state sidebar's
// per-race polling panel (#polling-summary / #polling-trend-chart, the
// defaults) and the national generic-ballot panel below the US map
// (#national-polling-summary / #national-polling-trend-chart) — same
// function, same bar-chart/trend-chart behavior, just a different mount
// point, since the underlying data shape (available/candidates/polls) is
// identical for both (see /api/generic-ballot/polling).
function renderPollingSummary(data, race, targetEl = pollingSummaryEl, trendId = "polling-trend-chart") {
  if (!targetEl) return;
  if (!data || !data.available) {
    targetEl.innerHTML = '<h3>Polling Average</h3><p class="hint">No public polling available yet.</p>';
    return;
  }
  const latest = formatRaceDate(data.latest_field_end_date);
  targetEl.innerHTML = `
    <h3>Polling Average</h3>
    ${data.candidates.map(pollBarRowHtml).join("")}
    <div class="reporting">Average of ${data.n_polls} poll${data.n_polls === 1 ? "" : "s"} — latest field date ${latest}. Polls from pollsters with a measured partisan lean are included, adjusted to correct for it.</div>
    <h3>Polling Over Time</h3>
    <div id="${trendId}"></div>
  `;
  renderPollingTrendChart(data, race, trendId);
}

function fetchPolling(fips, raceId, race) {
  if (!pollingSummaryEl) return Promise.resolve();
  pollingSummaryEl.innerHTML = '<h3>Polling Average</h3><p class="hint">Loading polling…</p>';
  return fetch(`/api/state/${fips}/race/${raceId}/polling`)
    .then((r) => r.json())
    .then((data) => {
      renderPollingSummary(data, race);
      return data;
    });
}

// The national generic congressional ballot tracker — "Generic Democrat"
// vs "Generic Republican", not tied to any race/state, rendered below the
// national map (see #national-polling-summary in map.html). Treated as a
// synthetic GENERAL race for buildTrendSeries' purposes (a fixed two-way
// Dem/Rep/Other/Undecided choice, same shape as any other general
// election) so it reuses that branch unmodified; election_date is the
// actual 2026 general election date so the trend chart's x-axis runs
// through election day like any other GENERAL race's, not just "today".
const GENERIC_BALLOT_RACE = { election_type: "GENERAL", election_date: "2026-11-03" };

function fetchNationalGenericBallotPolling() {
  if (!nationalPollingSummaryEl) return Promise.resolve();
  nationalPollingSummaryEl.innerHTML = '<h3>Polling Average</h3><p class="hint">Loading polling…</p>';
  return fetch("/api/generic-ballot/polling")
    .then((r) => r.json())
    .then((data) => {
      renderPollingSummary(data, GENERIC_BALLOT_RACE, nationalPollingSummaryEl, "national-polling-trend-chart");
      return data;
    });
}

// ---------- polling trend-over-time chart ----------
//
// Plots each race's real, dated polls (see ingestion/load_polls.py) as a
// line per candidate (GENERAL: Dem nominee / Rep nominee / Other / Undecided
// — PRIMARY: one line per candidate, no Other/Undecided since "the field"
// isn't a fixed two-way choice). Only ever plots the actual field_end_date
// of a real poll — curveMonotoneX draws a smooth line THROUGH those exact
// points (never overshooting them), and small dots mark where a real poll
// actually sits, so a handful of real data points never gets dressed up to
// look like a dense daily tracking poll that doesn't exist. Axis runs from
// Jan 1 2026 to today, or to the race's own election_date once that's
// passed (a concluded race's trend doesn't extend past when it was decided).
const POLLING_TREND_START = new Date(2026, 0, 1);
const OTHER_UNDECIDED_COLORS = { OTHER: "#8a8a8a", UNDECIDED: "#c7c7c7" };

function buildTrendSeries(data, race) {
  // The chart's x-axis starts Jan 1 2026 — a poll from before then (this
  // app's aggregate can include one if that's genuinely the only polling
  // that exists for a race) still counts toward the bar-chart average
  // above, just isn't plotted on a trend line that doesn't extend back
  // that far.
  const polls = (data.polls || [])
    .filter((p) => p.field_end_date >= "2026-01-01")
    .sort((a, b) => a.field_end_date.localeCompare(b.field_end_date));
  if (race && race.election_type === "GENERAL") {
    const dem = data.candidates.find((c) => partyColorFamily(c.party) === "DEM");
    const rep = data.candidates.find((c) => partyColorFamily(c.party) === "REP");
    const series = [];
    if (dem) series.push({ key: dem.name, label: dem.name, color: PARTY_COLORS.DEM, dashed: false });
    if (rep) series.push({ key: rep.name, label: rep.name, color: PARTY_COLORS.REP, dashed: false });
    series.push({ key: "__other__", label: "Other", color: OTHER_UNDECIDED_COLORS.OTHER, dashed: false });
    series.push({ key: "__undecided__", label: "Undecided", color: OTHER_UNDECIDED_COLORS.UNDECIDED, dashed: true });

    const points = polls.map((p) => {
      const demPct = dem ? (p.responses[dem.name] || 0) : 0;
      const repPct = rep ? (p.responses[rep.name] || 0) : 0;
      let otherPct = 0;
      Object.keys(p.responses).forEach((name) => {
        if (name !== (dem && dem.name) && name !== (rep && rep.name)) otherPct += p.responses[name];
      });
      const undecidedPct = Math.max(0, 1 - demPct - repPct - otherPct);
      return {
        date: p.field_end_date,
        values: { [dem ? dem.name : "__dem__"]: demPct, [rep ? rep.name : "__rep__"]: repPct, __other__: otherPct, __undecided__: undecidedPct },
      };
    });
    return { series, points };
  }

  // PRIMARY (or a blanket primary with no fixed party) — one line per
  // candidate, colored to match the same per-candidate palette the map/bar
  // chart already uses for this race, so the trend chart's colors agree
  // with everything else on screen instead of introducing a second palette.
  const series = data.candidates.map((c) => ({
    key: c.name,
    label: c.name,
    color: candidateColorMap[c.name] || (partyColorFamily(c.party) === "DEM" ? PARTY_COLORS.DEM : partyColorFamily(c.party) === "REP" ? PARTY_COLORS.REP : OTHER_UNDECIDED_COLORS.OTHER),
    dashed: false,
  }));
  const points = polls.map((p) => ({ date: p.field_end_date, values: { ...p.responses } }));
  return { series, points };
}

// Same shared tooltip element county/state/district hover already use — one
// date's full set of series values at once, the same way a county tooltip
// shows every candidate for that county at once.
//
// asOfDate is wherever the marker's been dragged to (any day — see
// pointAsOf in renderPollingTrendChart); point is the most recent *real*
// poll on or before that day, since the marker can sit on a day nobody
// actually polled. When the two dates differ, the tooltip says so plainly
// ("as of ... — latest poll ...") rather than implying a poll happened on
// the exact day the marker's sitting on.
function trendTooltipHtml(asOfDate, point, series) {
  const fmt = d3.timeFormat("%b %-d, %Y");
  if (!point) {
    return `<strong>${fmt(asOfDate)}</strong><div class="hint">No polling yet as of this date.</div>`;
  }
  const pollDate = new Date(`${point.date}T00:00:00`);
  const rows = series
    .map((s) => {
      const v = point.values[s.key];
      if (v === undefined) return "";
      const swatch = `<span class="color-swatch" style="background:${s.color}"></span>`;
      return `<div>${swatch}${s.label}: ${(v * 100).toFixed(1)}%</div>`;
    })
    .join("");
  const header = pollDate.getTime() === asOfDate.getTime()
    ? `<strong>${fmt(asOfDate)}</strong>`
    : `<strong>As of ${fmt(asOfDate)}</strong><div class="tooltip-more">Latest poll: ${fmt(pollDate)}</div>`;
  return `${header}${rows}`;
}

function renderPollingTrendChart(data, race, containerId = "polling-trend-chart") {
  const container = document.getElementById(containerId);
  if (!container) return;

  const { series, points } = buildTrendSeries(data, race);
  if (points.length < 2) {
    container.innerHTML = '<p class="hint">Not enough dated polls since Jan 1, 2026 yet for a trend line.</p>';
    return;
  }

  const today = new Date();
  const electionDate = race ? new Date(`${race.election_date}T00:00:00`) : today;
  const end = electionDate < today ? electionDate : today;

  const parseDate = (s) => new Date(`${s}T00:00:00`);
  // Starts at the earliest real poll on the chart (points is already sorted
  // ascending), not always Jan 1 — a race with its first poll in June
  // shouldn't spend two-thirds of the chart as flat dead space. Jan 1 2026
  // is a floor, not a default: this can never start earlier than that
  // regardless of how early a poll's date is (buildTrendSeries already
  // drops anything before it, so points[0] is guaranteed to qualify).
  const start = parseDate(points[0].date) < POLLING_TREND_START ? POLLING_TREND_START : parseDate(points[0].date);

  const width = Math.max(container.clientWidth || 260, 200);
  const height = 200;
  const margin = { top: 10, right: 10, bottom: 24, left: 34 };

  const x = d3.scaleTime().domain([start, end]).range([margin.left, width - margin.right]);

  let allVals = [];
  points.forEach((pt) => series.forEach((s) => { if (pt.values[s.key] !== undefined) allVals.push(pt.values[s.key] * 100); }));
  if (!allVals.length) allVals = [0, 100];
  const yPad = 4;
  const yMin = Math.max(0, Math.min(...allVals) - yPad);
  const yMax = Math.min(100, Math.max(...allVals) + yPad);
  const y = d3.scaleLinear().domain([yMin, yMax]).nice().range([height - margin.bottom, margin.top]);

  const svg = d3.select(container).append("svg").attr("width", width).attr("height", height + 40);

  svg.append("g")
    .attr("class", "trend-grid")
    .selectAll("line")
    .data(y.ticks(4))
    .join("line")
    .attr("x1", margin.left).attr("x2", width - margin.right)
    .attr("y1", (d) => y(d)).attr("y2", (d) => y(d));

  svg.append("g")
    .attr("class", "trend-axis")
    .attr("transform", `translate(0,${height - margin.bottom})`)
    .call(d3.axisBottom(x).ticks(Math.min(5, points.length)).tickFormat(d3.timeFormat("%b %-d")));

  svg.append("g")
    .attr("class", "trend-axis")
    .attr("transform", `translate(${margin.left},0)`)
    .call(d3.axisLeft(y).ticks(4).tickFormat((d) => `${d}%`));

  const line = d3.line()
    .defined((d) => d.value !== undefined)
    .x((d) => x(parseDate(d.date)))
    .y((d) => y(d.value * 100))
    .curve(d3.curveMonotoneX);

  series.forEach((s) => {
    const seriesPoints = points
      .map((pt) => ({ date: pt.date, value: pt.values[s.key] }))
      .filter((d) => d.value !== undefined);
    if (seriesPoints.length < 2) return;
    svg.append("path")
      .datum(seriesPoints)
      .attr("class", "trend-line")
      .attr("d", line)
      .attr("stroke", s.color)
      .attr("stroke-dasharray", s.dashed ? "4,3" : null);
    svg.selectAll(`.trend-dot-${series.indexOf(s)}`)
      .data(seriesPoints)
      .join("circle")
      .attr("class", "trend-dot")
      .attr("cx", (d) => x(parseDate(d.date)))
      .attr("cy", (d) => y(d.value * 100))
      .attr("r", 2.5)
      .attr("fill", s.color);
  });

  // A persistent, draggable marker (not something that only appears on
  // hover) — defaults to today/the end of the chart and stays wherever it's
  // dragged to even after the cursor leaves. It moves in whole-day steps
  // across ANY day in range (not just days a real poll landed on) — how far
  // back or forward it goes is entirely up to how far the cursor is
  // dragged. Since most days have no real poll, the data shown for a given
  // day is the most recent real poll on or before it (a step function —
  // "here's what was known as of this day"), never an invented number for
  // the exact day; trendTooltipHtml labels this plainly whenever the
  // marker's day and the underlying poll's day differ.
  const bisectDate = d3.bisector((d) => parseDate(d.date));

  function roundToDay(date) {
    const floor = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const next = new Date(floor);
    next.setDate(next.getDate() + 1);
    return (date - floor < next - date) ? floor : next;
  }

  // Clamped AFTER rounding (not before): "end" is often literally "today,
  // right now" with a sub-day time-of-day, and rounding a value near the
  // boundary can round up past it — clamping only the raw value first
  // wouldn't catch that, so the marker could briefly point off the
  // right-hand edge of its own domain.
  function clampToDomain(date) {
    if (date < start) return start;
    if (date > end) return end;
    return date;
  }

  // Midnight-normalized from the start (not just after a drag) so
  // trendTooltipHtml's exact-date comparison against a poll's own midnight
  // timestamp is meaningful even before the marker's ever been touched.
  let markerDate = clampToDomain(roundToDay(end));

  const hoverLine = svg.append("line")
    .attr("class", "trend-hover-line")
    .attr("y1", margin.top)
    .attr("y2", height - margin.bottom);

  function pointAsOf(date) {
    const i = bisectDate.right(points, date) - 1;
    return i >= 0 ? points[i] : null;
  }

  function moveMarkerTo(mx) {
    markerDate = clampToDomain(roundToDay(x.invert(mx)));
    hoverLine.attr("x1", x(markerDate)).attr("x2", x(markerDate));
  }

  function positionTooltip(event) {
    tooltip.style.left = `${event.pageX + 12}px`;
    tooltip.style.top = `${event.pageY + 12}px`;
    tooltip.innerHTML = trendTooltipHtml(markerDate, pointAsOf(markerDate), series);
  }

  hoverLine.attr("x1", x(markerDate)).attr("x2", x(markerDate));

  const dragBehavior = d3.drag().on("start drag", (event) => {
    moveMarkerTo(event.x);
    tooltip.style.display = "block";
    positionTooltip(event.sourceEvent);
  });

  svg.append("rect")
    .attr("class", "trend-hover-overlay")
    .attr("x", margin.left)
    .attr("y", margin.top)
    .attr("width", Math.max(0, width - margin.left - margin.right))
    .attr("height", Math.max(0, height - margin.top - margin.bottom))
    .call(dragBehavior)
    .on("mouseenter", (event) => {
      tooltip.style.display = "block";
      positionTooltip(event);
    })
    .on("mousemove", (event) => {
      // Only repositions the tooltip box near the cursor — dragging (above)
      // is the only thing that moves which date the marker/tooltip shows.
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
    })
    .on("mouseleave", () => {
      tooltip.style.display = "none";
    });

  const legend = d3.select(container).append("div").attr("class", "trend-legend");
  series.forEach((s) => {
    const item = legend.append("span").attr("class", "trend-legend-item");
    item.append("span").attr("class", "trend-legend-swatch").style("background", s.color);
    item.append("span").text(s.label);
  });
}

// Only set for a BALLOT_MEASURE race (see Office.title/description) — a
// candidate race's office already has an obvious name ("U.S. Senate"), but
// a ballot measure's actual question text has nowhere else to come from.
// Replaces the generic "Statewide Results"/"... Ballot" heading with the
// measure's real title (plus its summary, if sourced) wherever present.
function measureHeaderHtml(data) {
  if (!data.title) return null;
  // Only wrap in quotation marks when `description` is the verbatim
  // official ballot question/title (Office.official_text) — an
  // AI-paraphrased summary must never be displayed as if it were the real
  // ballot language voters see on election day.
  const description = data.description
    ? (data.official_text ? `“${data.description}”` : data.description)
    : "";
  return `<h3>${data.title}</h3>${description ? `<p class="hint">${description}</p>` : ""}`;
}

// A Margin Map hypothetical scenario is the first synthetic/derived numeric
// data in the app (see app/services/margin_scenario_service.py) — this
// badge is the one thing standing between it and looking like a real 2026
// result, so every branch below that can render is_modeled_scenario data
// prepends it.
function modeledScenarioBadgeHtml(data) {
  return data.is_modeled_scenario
    ? '<div class="modeled-scenario-badge">Modeled Scenario — Not a Real Result</div>'
    : "";
}

function renderRaceSummary(data) {
  if (!data.available) {
    raceSummaryEl.innerHTML = '<p class="hint">No results available for this race yet.</p>';
    return;
  }

  // A future election whose candidate list is already known (a primary
  // with filed candidates, or a general election with nominees set from
  // primary winners plus any sourced third-party/independent candidates)
  // but where no votes have been cast yet — show the ballot, not a
  // vote-share panel. Labeled by the currently-selected race's own type,
  // not hardcoded to "General" — an upcoming primary's ballot is a primary
  // ballot.
  if (data.no_votes_yet) {
    const ballotLabel = selectedRaceElectionType === "PRIMARY" ? "Primary Election Ballot" : "General Election Ballot";
    raceSummaryEl.innerHTML = `
      ${modeledScenarioBadgeHtml(data)}
      ${measureHeaderHtml(data) || `<h3>${ballotLabel}</h3>`}
      ${candidateRowsHtml(data.candidates, { showResult: false })}
      <div class="reporting">${
        selectedRaceElectionType === "PRIMARY"
          ? "No votes cast yet — candidate list may change before Election Day."
          : "No votes cast yet — nominees based on primary results and may change before Election Day."
      }</div>
      ${projectedVotesLeftHtml(data)}
    `;
    return;
  }

  const when = new Date(data.timestamp).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });

  // A race actually decided by ranked-choice tabulation shows every round
  // (who was eliminated, who advanced) instead of a single vote-share list.
  if (data.is_rcv) {
    raceSummaryEl.innerHTML = `
      <h3>Statewide Results — Ranked-Choice Tabulation</h3>
      ${data.rounds.map(rcvRoundHtml).join("")}
      ${reportingBarHtml(data.pct_reporting)}
      <div class="reporting">${(data.pct_reporting * 100).toFixed(0)}% reporting as of ${when}${data.is_final ? " — FINAL" : ""}</div>
      ${expectedVotesLeftHtml(data)}
      ${projectedVotesLeftHtml(data)}
    `;
    return;
  }

  const rowOpts = { blanketPrimary: !!data.is_blanket_primary };
  raceSummaryEl.innerHTML = `
    ${modeledScenarioBadgeHtml(data)}
    ${measureHeaderHtml(data) || "<h3>Statewide Results</h3>"}
    ${candidateRowsHtml(data.candidates, rowOpts)}
    ${reportingBarHtml(data.pct_reporting)}
    <div class="reporting">${(data.pct_reporting * 100).toFixed(0)}% reporting as of ${when}${data.is_final ? " — FINAL" : ""}</div>
    ${expectedVotesLeftHtml(data)}
    ${projectedVotesLeftHtml(data)}
  `;
}

// Below the vote counts: a real, disclosed *estimate* of outstanding votes
// (see routes_map.py's _expected_votes_left — derived from votes counted so
// far and % precincts reporting, not a certified number). Omitted entirely
// rather than showing a fabricated figure when there isn't enough reported
// data yet to estimate from (expected_votes_left is null, not 0, in that case).
function expectedVotesLeftHtml(data) {
  if (data.expected_votes_left === null || data.expected_votes_left === undefined) return "";
  return `<div class="expected-votes-left">${data.expected_votes_left.toLocaleString("en-US")} expected votes left.</div>`;
}

// Deliberately separate from expectedVotesLeftHtml/its styling: this is a
// pre-election historical-turnout baseline, not derived from any vote cast
// in this race, and must never read with the same confident phrasing as a
// live in-progress estimate (see turnout_service.py's module docstring).
function projectedVotesLeftHtml(data) {
  if (data.projected_votes_left === null || data.projected_votes_left === undefined) return "";
  const year = data.projected_votes_left_year;
  return `<div class="projected-votes-left">~${data.projected_votes_left.toLocaleString("en-US")} votes projected${year ? ` (based on ${year} turnout)` : ""}.</div>`;
}

function fetchRaceResults(fips, raceId) {
  raceSummaryEl.innerHTML = '<p class="hint">Loading results…</p>';
  return fetch(`/api/state/${fips}/race/${raceId}/results`)
    .then((r) => r.json())
    .then((data) => {
      selectedRaceIsBlanketPrimary = !!data.is_blanket_primary;
      // Whether the color map was reset or preserved (for a runoff, to keep
      // its first round's colors) was already decided by the race-list
      // click handler via ensureCandidateColorMapFor before this ran.
      if (selectedRaceElectionType === "PRIMARY" && data.available) {
        buildCandidateColorMap(data.candidates);
      }
      renderRaceSummary(data);
      return data;
    });
}

function formatRaceDate(isoDate) {
  return new Date(`${isoDate}T00:00:00`).toLocaleDateString("en-US", {
    month: "short",
    day: "numeric",
    year: "numeric",
  });
}

// Not every state has all six of Senate, Governor, Lieutenant Governor,
// Attorney General, Secretary of State, and House races this cycle (only a
// third of Senate seats are up each midterm, not every state elects a
// governor/Lt. Gov/AG/SoS in a midterm year — some elect them on a
// different cycle, on a joint ticket with the governor, or don't elect them
// at all — House is up everywhere, but checked the same way for
// consistency) — hide whichever toggle button(s) have no races at all for
// this state. /api/state/{fips}/races returns every office type together,
// so this same races list (and this same visibility pass) works for the
// toggle whether it's called from Senate/Governor/Lt. Gov/AG/SoS mode
// (renderRaceList) or House mode (enterHouseView), which never otherwise
// fetches this endpoint.
function applyStateOfficeToggleVisibility(races) {
  const available = new Set(races.map((r) => r.office_type));
  document.querySelectorAll("#state-office-toggle button[data-office]").forEach((btn) => {
    btn.classList.toggle("hidden", !available.has(btn.dataset.office));
  });
  // The "Other" trigger itself has no data-office of its own — hide it only
  // when none of the offices behind it has a race in this state.
  if (stateOfficeOtherBtn) {
    const hasOther = available.has("LIEUTENANT_GOVERNOR") || available.has("ATTORNEY_GENERAL") || available.has("SECRETARY_OF_STATE") || available.has("BALLOT_MEASURE");
    stateOfficeOtherBtn.classList.toggle("hidden", !hasOther);
  }
}

// Preference order when the currently-selected statewide office has no
// race in this state this cycle and something else needs to be shown
// instead — arbitrary but stable, roughly "most commonly contested first".
const STATEWIDE_OFFICE_FALLBACK_ORDER = ["SENATE", "GOVERNOR", "LIEUTENANT_GOVERNOR", "ATTORNEY_GENERAL", "SECRETARY_OF_STATE", "BALLOT_MEASURE"];

// The national map only ever shows these three — Lieutenant Governor/
// Attorney General/Secretary of State are state-view-only ("Other" doesn't
// exist on the national topbar). currentNationalOfficeType can still end up
// as one of them though (picking any from the state sidebar's "Other"
// dropdown sets it, so the national map picks up where the state view left
// off if it's later shown something it *can* display) — zoomOutToNational
// falls back to Senate rather than trying to render an office the national
// toggle doesn't offer.
const NATIONAL_OFFICE_TYPES = ["SENATE", "HOUSE", "GOVERNOR", "MARGIN_MAP", "VOTER_REGISTRATION"];

function updateOfficeToggleAvailability(races) {
  const available = new Set(races.map((r) => r.office_type));

  if (!available.has(currentOfficeType)) {
    const fallback = STATEWIDE_OFFICE_FALLBACK_ORDER.find((o) => available.has(o));
    if (fallback) currentOfficeType = fallback;
  }

  applyStateOfficeToggleVisibility(races);
  // Only ever called while showing Senate/Governor results (renderRaceList),
  // so House is definitely not the active office here.
  document.querySelectorAll("#state-office-toggle button[data-office]").forEach((btn) => {
    if (btn.dataset.office === "HOUSE") {
      btn.classList.remove("active");
      return;
    }
    btn.classList.toggle("active", btn.dataset.office === currentOfficeType);
  });
  updateStateOtherButtonActive();
}

// The "Other" trigger buttons aren't data-office buttons themselves, so the
// generic active-class sweeps above (which key off dataset.office) skip
// them — this reflects whether the office currently showing is one of the
// three tucked behind "Other" instead.
function updateStateOtherButtonActive() {
  if (!stateOfficeOtherBtn) return;
  stateOfficeOtherBtn.classList.toggle(
    "active",
    currentOfficeType === "LIEUTENANT_GOVERNOR" || currentOfficeType === "ATTORNEY_GENERAL" || currentOfficeType === "SECRETARY_OF_STATE" || currentOfficeType === "BALLOT_MEASURE"
  );
}

// "Other" (Lieutenant Governor / Attorney General / Secretary of State)
// only exists on the state/district sidebar — the national map only ever
// shows Senate, House, or Governor, so there's no national counterpart to
// any of this.
function closeStateOtherMenu() {
  if (stateOfficeOtherMenu) stateOfficeOtherMenu.classList.remove("open");
}
function openStateOtherMenu() {
  if (!stateOfficeOtherMenu || !stateOfficeOtherBtn) return;
  stateOfficeOtherMenu.classList.add("open");
}
function toggleStateOtherMenu() {
  if (!stateOfficeOtherMenu) return;
  if (stateOfficeOtherMenu.classList.contains("open")) closeStateOtherMenu();
  else openStateOtherMenu();
}

if (stateOfficeOtherBtn) {
  stateOfficeOtherBtn.addEventListener("click", (e) => {
    e.stopPropagation();
    toggleStateOtherMenu();
  });
}
document.addEventListener("click", (e) => {
  if (stateOfficeOtherMenu && stateOfficeOtherMenu.classList.contains("open") && !stateOfficeOtherMenu.contains(e.target) && e.target !== stateOfficeOtherBtn) {
    closeStateOtherMenu();
  }
});

function renderRaceList(races) {
  racesCache[currentStateFips] = races;
  updateOfficeToggleAvailability(races);
  // Ballot measures are always a GENERAL Yes/No vote — no primary exists to
  // switch to, so the Primary/General toggle is pure clutter there. Hidden
  // rather than removed from the DOM so it comes right back for every other
  // office type; forcing currentElectionType back to GENERAL here covers a
  // user arriving from a Primary-selected office (e.g. a House primary)
  // straight into Ballot Measures, which would otherwise filter the list to
  // nothing.
  if (electionTypeToggleEl) {
    electionTypeToggleEl.classList.toggle("hidden", currentOfficeType === "BALLOT_MEASURE");
  }
  if (currentOfficeType === "BALLOT_MEASURE" && currentElectionType !== "GENERAL") {
    currentElectionType = "GENERAL";
    document.querySelectorAll("#election-sidebar .election-type-toggle button").forEach((b) =>
      b.classList.toggle("active", b.dataset.type === "GENERAL")
    );
  }
  if (topbarKeyRaceBadge) {
    topbarKeyRaceBadge.style.display = races.some((r) => r.is_key_race) ? "inline-block" : "none";
  }
  raceListEl.innerHTML = "";

  const filtered = races
    .filter((r) => r.election_type === currentElectionType && r.office_type === currentOfficeType)
    .slice()
    .sort((a, b) => a.election_date.localeCompare(b.election_date));

  if (!filtered.length) {
    const empty = document.createElement("li");
    empty.className = "empty-hint";
    empty.textContent = `No ${officeTypeLabel(currentOfficeType)} ${currentElectionType.toLowerCase()} races.`;
    raceListEl.appendChild(empty);
    raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
    countyDetailEl.innerHTML = "";
    return;
  }

  filtered.forEach((r) => {
    const li = document.createElement("li");
    // A ballot measure's own district value IS its ballot identifier ("Question 1",
    // "Amendment 3") — showing it alone (no "Ballot Measure" prefix) matches how
    // House already lists just "District 5" once you're inside that category.
    const label = r.office_type === "BALLOT_MEASURE"
      ? r.district
      : (r.district ? `${officeTypeLabel(r.office_type)} ${r.district}` : officeTypeLabel(r.office_type));
    const runoffTag = r.is_runoff ? '<span class="runoff-tag">RUNOFF</span>' : "";
    const keyRaceTag = r.is_key_race ? '<span class="key-race-tag">★ KEY RACE</span>' : "";
    // Just two colors: whether this race's polls have already closed or not.
    const displayStatus = r.status === "UPCOMING" ? "UPCOMING" : "PAST";
    li.innerHTML = `${label}${r.party ? " (" + abbreviateParty(r.party) + ")" : ""}${runoffTag}${keyRaceTag} <span class="status ${displayStatus}">${displayStatus}</span><span class="race-date">${formatRaceDate(r.election_date)}</span>`;
    li.addEventListener("click", () => {
      document.querySelectorAll("#race-list li").forEach((el) => el.classList.remove("selected"));
      li.classList.add("selected");
      selectedRaceId = r.id;
      selectedRaceElectionType = r.election_type;
      countyDetailEl.innerHTML = "";
      // Only clears existing candidate colors when this race isn't a runoff
      // continuation of whatever was selected before, so a runoff keeps the
      // same colors its candidates had in the first round.
      ensureCandidateColorMapFor(r);
      // Fetch results first so the per-candidate color map (primaries) is
      // built before county coloring runs, then render counties.
      fetchRaceResults(currentStateFips, selectedRaceId).then(() => {
        loadCounties(currentStateFips, selectedRaceId);
      });
      fetchPolling(currentStateFips, selectedRaceId, r);
    });
    raceListEl.appendChild(li);
  });
}

// Fetch + cache only, no rendering — used by House mode just to learn which
// of Senate/Governor this state has this cycle (see enterHouseView), without
// loadRaces' side effects (rendering into the Senate/Governor race list,
// toggling the key-race badge off whatever House's own state already set).
function fetchAndCacheRaces(fips) {
  if (racesCache[fips]) return Promise.resolve(racesCache[fips]);
  return fetch(`/api/state/${fips}/races`)
    .then((r) => r.json())
    .then((races) => {
      racesCache[fips] = races;
      return races;
    });
}

function loadRaces(fips) {
  return fetchAndCacheRaces(fips).then(renderRaceList);
}

// Scoped to #election-sidebar specifically — the House sidebar has its own
// General/Primary toggle (#house-election-type-toggle) with its own handler
// further down; both share the .election-type-toggle class purely for
// visual styling, so a bare ".election-type-toggle button" selector here
// would double-fire on House's toggle too.
document.querySelectorAll("#election-sidebar .election-type-toggle button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#election-sidebar .election-type-toggle button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    currentElectionType = btn.dataset.type;
    selectedRaceId = null;
    selectedRaceElectionType = null;
    selectedRaceIsBlanketPrimary = false;
    resetCandidateColorMap();
    if (currentStateFips) {
      renderRaceList(racesCache[currentStateFips] || []);
      loadCounties(currentStateFips, null);
      raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
      countyDetailEl.innerHTML = "";
    }
  });
});

// Switches the whole state view between Senate, Governor, Attorney General,
// Secretary of State, and House — the single shared #state-office-toggle
// (always visible while in state mode, regardless of which of
// election-sidebar/house-sidebar is showing). Swapping between any two of
// the non-House statewide offices while already off House just swaps the
// office in place; any transition to/from House re-enters the state view
// fresh, since House drills one level deeper (districts -> counties) than
// the statewide offices do.
function switchStateOfficeType(newType) {
  const fips = currentStateFips;
  const name = currentStateName();
  const wasHouse = currentNationalOfficeType === "HOUSE";
  const alreadyShowing = newType === "HOUSE" ? wasHouse : (!wasHouse && currentOfficeType === newType);
  if (alreadyShowing) return;

  currentNationalOfficeType = newType;

  if (newType === "HOUSE") {
    // Senate/Governor -> House: land on the statewide district overview
    // (or, for an at-large state, its one district — same as arriving here
    // from the national House map).
    enterHouseView(fips, name);
    return;
  }

  currentOfficeType = newType;
  if (wasHouse) {
    // House -> Senate/Governor: zoom back out to the whole state, since a
    // district-level view has no Senate/Governor equivalent to stay zoomed into.
    enterStateView(fips, name, newType);
    return;
  }

  // Senate <-> Governor, already off House: refresh in place, no re-zoom.
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  renderRaceList(racesCache[fips] || []);
  loadCounties(fips, null);
  raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";
}

// Senate/House/Governor sit directly on the toggle bar — picking one is a
// deliberate move away from "Other", so its dropdown (if open) collapses.
document.querySelectorAll("#state-office-toggle > button[data-office]").forEach((btn) => {
  btn.addEventListener("click", () => {
    switchStateOfficeType(btn.dataset.office);
    closeStateOtherMenu();
  });
});
// Attorney General/Secretary of State live inside the dropdown itself —
// picking one leaves it open, with the pick highlighted, so it keeps
// showing which of the two "Other" options is currently on screen.
document.querySelectorAll("#state-office-other-menu button[data-office]").forEach((btn) => {
  btn.addEventListener("click", () => {
    switchStateOfficeType(btn.dataset.office);
  });
});

// Re-renders whichever county choropleth is currently on screen (Senate/
// Governor's state view, or House's district-counties view) from its cached
// geojson — same "which view is active" branching the resize handler uses.
function rerenderCurrentCountyView() {
  if (currentNationalOfficeType === "HOUSE") {
    if (houseView === "district-counties" && currentDistrictFips) {
      const cached = districtCountiesCache[`${currentStateFips}:${currentDistrictFips}:${selectedRaceId || ""}`];
      if (cached) renderDistrictCounties(cached);
    }
    return;
  }
  if (!currentStateFips) return;
  const cached = countyGeojsonCache[`${currentStateFips}:${selectedRaceId || ""}`];
  if (cached) renderCounties(cached);
}

document.querySelectorAll("#color-mode-toggle button").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#color-mode-toggle button").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    countyColorMode = btn.dataset.mode;
    rerenderCurrentCountyView();
  });
});

const nationalOfficeToggleEl = document.getElementById("national-office-toggle");

// Highlights whichever top-level dropdown ("Election Maps" / "Data
// Visualization Maps") contains the currently-active office/mode button, so
// that group reads as "on" even while its dropdown is closed — mirrors the
// button's own .active state one level up.
function syncNavDropdownActive() {
  document.querySelectorAll(".nav-dropdown").forEach((group) => {
    group.classList.toggle("active", !!group.querySelector("button[data-office].active"));
  });
}

document.querySelectorAll("#national-office-toggle button[data-office]").forEach((btn) => {
  btn.addEventListener("click", () => {
    document.querySelectorAll("#national-office-toggle button[data-office]").forEach((b) => b.classList.remove("active"));
    btn.classList.add("active");
    syncNavDropdownActive();
    currentNationalOfficeType = btn.dataset.office;
    fetchNationalGeojson(currentNationalOfficeType).then(() => {
      if (mode === "national") renderNational();
    });
  });
});

if (voterRegistrationModeToggleEl) {
  voterRegistrationModeToggleEl.querySelectorAll("button[data-vp-mode]").forEach((btn) => {
    btn.addEventListener("click", () => selectVoterRegistrationMode(btn.dataset.vpMode));
  });
}

// Switching TO multiselect keeps whatever was already selected (there's
// nothing to keep — single mode never adds to selectedCountyFips). Switching
// back to single, though, drops whatever's been multiselected: single mode
// has no UI showing those counties anymore, so leaving them highlighted on
// the map with no visible list of what they are would be confusing —
// clearing on the way out keeps "what's highlighted" always explained by
// something currently on screen. Navigating to a different state/race/
// district also still clears it independently (see clearCountySelection's
// other call sites).
if (countySelectModeToggleEl) {
  countySelectModeToggleEl.querySelectorAll("button[data-select-mode]").forEach((btn) => {
    btn.addEventListener("click", () => {
      countySelectMode = btn.dataset.selectMode;
      countySelectModeToggleEl.querySelectorAll("button[data-select-mode]").forEach((b) =>
        b.classList.toggle("active", b.dataset.selectMode === countySelectMode)
      );
      if (countySelectMode === "single") {
        clearCountySelection();
      } else {
        renderMultiselectSummary();
      }
    });
  });
}
if (multiselectClearBtn) {
  multiselectClearBtn.addEventListener("click", clearCountySelection);
}

// Multiselect hotkeys — F adds whatever county the pointer is currently
// over (see hoveredCountyFips, kept live by every county view's own
// mousemove/mouseleave handlers), a keyboard-only alternative to clicking
// each one; D removes it instead; R clears the whole selection, same as
// the Clear button. F/D are deliberately add-only/remove-only, not a
// toggle (see addCountySelection/removeCountySelection) — each key does
// one thing regardless of the hovered county's current state. All three
// are no-ops outside multi mode/off any county so a stray keystroke
// elsewhere in the app never does anything surprising. Advertised to the
// user via the small hint under the mode toggle (see map.html's
// .county-select-mode-hotkeys).
document.addEventListener("keydown", (event) => {
  if (countySelectMode !== "multi" || event.metaKey || event.ctrlKey || event.altKey) return;
  const key = event.key.toLowerCase();
  if (key === "f" && hoveredCountyFips) {
    addCountySelection(hoveredCountyFips);
  } else if (key === "d" && hoveredCountyFips) {
    removeCountySelection(hoveredCountyFips);
  } else if (key === "r") {
    clearCountySelection();
  }
});

// ---------- zoom transition: national -> state ----------

function zoomIntoState(fips, name) {
  if (mode !== "national") return;
  stopCountdownTimer(); // leaving the national state-hover view — don't keep ticking in the background
  resetZoom(); // clear any user pan/zoom before the built-in drill-in animation
  const node = nationalLayer.selectAll("path").filter((d) => d.properties.fips === fips).node();
  const { width, height } = dims();

  hideBanner();

  // Kick off this state's data now, in parallel with the zoom-in animation
  // below, instead of waiting until the animation finishes and only then
  // starting to fetch (the previous behavior — animation, then fetch, then
  // fade-in, fully serialized). By the time the animation ends the response
  // is often already back, so the county/district layer has nothing left to
  // wait on before it can fade in. Every call here already self-dedupes
  // against enterStateView/enterHouseView's own identical calls a moment
  // later (see fetchAndCacheRaces, fetchDistricts, and loadCounties's
  // no-race-selected cache check), so this never double-fetches.
  if (currentNationalOfficeType === "HOUSE") {
    fetchAndCacheRaces(fips);
    fetchDistricts(fips);
  } else if (currentNationalOfficeType === "MARGIN_MAP") {
    // No race to select in this mode — just the county boundaries.
    loadCounties(fips, null);
  } else if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    // Always starts a freshly-clicked state on General — matches the reset
    // enterVoterRegistrationView performs a moment later.
    loadVoterRegistrationCounties(fips, "general");
  } else {
    loadCounties(fips, null);
    fetchAndCacheRaces(fips);
  }

  const finish = currentNationalOfficeType === "HOUSE"
    ? () => enterHouseView(fips, name)
    : currentNationalOfficeType === "MARGIN_MAP"
    ? () => enterMarginMapView(fips, name)
    : currentNationalOfficeType === "VOTER_REGISTRATION"
    ? () => enterVoterRegistrationView(fips, name)
    : () => enterStateView(fips, name, currentNationalOfficeType);

  // Alaska (02) and Hawaii (15) are drawn via d3.geoAlbersUsa's built-in
  // insets — deliberately shrunk, repositioned thumbnails tucked into the
  // bottom-left corner, not the state's true relative size or position.
  // Computing a pan/zoom transform from that inset's own bounding box (as
  // done below for every other state) zooms into the distorted thumbnail
  // itself — a tiny, badly-cropped view — rather than anything resembling
  // the real state. These two skip straight to the same no-animation path
  // already used when a state's path can't be found at all (the `!node`
  // case), and let the state view's own from-scratch projection (fit to
  // that state's real county geometry, not the national inset) take over
  // cleanly with a plain fade instead.
  if (!node || fips === "02" || fips === "15") {
    finish();
    return;
  }

  const bbox = node.getBBox();
  const padding = 0.9;
  const scale = Math.min(
    10,
    Math.min((width * padding) / bbox.width, (height * padding) / bbox.height)
  );
  const tx = width / 2 - scale * (bbox.x + bbox.width / 2);
  const ty = height / 2 - scale * (bbox.y + bbox.height / 2);

  nationalLayer.selectAll("path")
    .transition()
    .duration(ZOOM_DURATION)
    .attr("opacity", (d) => (d.properties.fips === fips ? 1 : 0));

  nationalLayer
    .transition()
    .duration(ZOOM_DURATION)
    .attr("transform", `translate(${tx},${ty}) scale(${scale})`)
    .on("end", finish);
}

function enterStateView(fips, name, initialOfficeType = "SENATE") {
  resetZoom();
  resetCountySelectMode(fips);
  mode = "state";
  currentStateFips = fips;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  currentElectionType = "GENERAL";
  currentOfficeType = initialOfficeType;
  // currentNationalOfficeType is the caller's responsibility (set before
  // calling, e.g. by switchStateOfficeType) — not touched here, since
  // arriving via the national map's own click handler already has it set
  // correctly and shouldn't have it silently overwritten.
  document.querySelectorAll("#election-sidebar .election-type-toggle button").forEach((b) =>
    b.classList.toggle("active", b.dataset.type === "GENERAL")
  );
  document.querySelectorAll("#state-office-toggle button[data-office]").forEach((b) => {
    b.classList.toggle("active", b.dataset.office === initialOfficeType);
    b.classList.remove("hidden"); // avoid a stale hidden button from the previous state while this one loads
  });
  updateStateOtherButtonActive();
  if (stateOfficeOtherBtn) stateOfficeOtherBtn.classList.remove("hidden");
  closeStateOtherMenu();

  setBackButtonLabel("US Map");
  appLayout.classList.add("state-mode");
  appLayout.classList.remove("margin-map-mode"); // defensive — in case the previous view was a Margin Map
  appLayout.classList.remove("voter-registration-mode"); // defensive — in case the previous view was Voter Registration Map
  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.add("hidden");
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  if (electionSidebarEl) electionSidebarEl.style.display = "";
  if (houseSidebarEl) houseSidebarEl.style.display = "none";
  if (topbarStateName) topbarStateName.textContent = name || "";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none"; // avoid a stale badge from the previous state while this one loads
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none"; // Senate/Governor/AG/SoS statewide view — no single district's PVI to show
  document.title = `${name || ""} — 2026 Midterms`.trim();
  raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";

  const url = `/state/${fips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips }, "", url);

  countyLayer.style("display", null).attr("opacity", 0);

  Promise.all([loadCounties(fips, null), loadRaces(fips)]).then(() => {
    nationalLayer.style("display", "none");
    countyLayer.transition().duration(FADE_DURATION).attr("opacity", 1);
  });
}

// A state's Margin Map: just a Statewide/By-Congressional-District toggle
// and the map — no office/race picker, and the right-hand result panel is
// hidden too, since no race backs either sub-view yet (the per-race margin
// coloring is a later step; see PARTY_RGB's margin-gradient math in
// countyColor, already built for exactly this and ready to reuse once a
// race is wired in here).
function enterMarginMapView(fips, name) {
  resetZoom();
  resetCountySelectMode(fips);
  mode = "state";
  currentStateFips = fips;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  activeMarginScenario = null;

  appLayout.classList.add("state-mode");
  appLayout.classList.add("margin-map-mode");
  appLayout.classList.remove("scenario-active");
  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.add("hidden");
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  // election-sidebar/house-sidebar carry inline display styles left over
  // from enterStateView/enterHouseView (whichever view was last shown) that
  // would otherwise outrank the CSS .margin-map-mode rule — clear them
  // explicitly rather than relying on cascade order against an inline style.
  if (electionSidebarEl) electionSidebarEl.style.display = "none";
  if (houseSidebarEl) houseSidebarEl.style.display = "none";
  if (marginScenarioToggleEl) marginScenarioToggleEl.classList.add("hidden");
  fetchMarginScenarios(fips).then(() => updateMarginScenarioToggleVisibility(fips));
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none";
  raceSummaryEl.innerHTML = "";
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";

  setBackButtonLabel("US Map");
  if (topbarStateName) topbarStateName.textContent = name || "";
  document.title = `${name || ""} — Margin Map — 2026 Midterms`.trim();

  const url = `/state/${fips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips, marginMap: true }, "", url);

  countyLayer.style("display", null).attr("opacity", 0);

  loadCounties(fips, null).then(() => {
    nationalLayer.style("display", "none");
    countyLayer.transition().duration(FADE_DURATION).attr("opacity", 1);
  });
}

// Voter Registration Map's state view: no office/race picker or per-county
// result panel — just the map, the three General/Republican/Democratic
// mode buttons in the left sidebar, and that mode's state total in the
// right sidebar (see renderVoterRegistrationSummary).
function enterVoterRegistrationView(fips, name) {
  resetZoom();
  resetCountySelectMode(fips);
  mode = "state";
  currentStateFips = fips;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();

  // Always start a freshly-entered state on General — a mode selected in a
  // previously-viewed state shouldn't silently carry over.
  voterRegistrationMode = "general";
  // Republican/Democratic/Third Party-Independent are disabled outright for
  // a state with zero sourced party-registration data — many states
  // genuinely never publish one (open-primary states with no party field on
  // the registration form at all), so this isn't "no data yet," it's "no
  // data ever." Third Party/Independent is derived from the same dem+rep
  // columns (registered_voters minus both), so it's gated by the exact same
  // flag — there's no state with dem/rep sourced but "other" missing. A
  // disabled <button> can't fire its click handler, so this alone is
  // enough to keep those modes unreachable — no extra guard needed in
  // selectVoterRegistrationMode.
  const stateFeature = nationalGeojson && nationalGeojson.features.find((f) => f.properties.fips === fips);
  const hasPartyData = !!(stateFeature && stateFeature.properties.has_party_voter_data);
  if (voterRegistrationModeToggleEl) {
    voterRegistrationModeToggleEl.querySelectorAll("button[data-vp-mode]").forEach((b) => {
      b.classList.toggle("active", b.dataset.vpMode === "general");
      const isPartyButton = b.dataset.vpMode !== "general";
      b.disabled = isPartyButton && !hasPartyData;
      b.title = b.disabled ? "No party voter registration data sourced for this state" : "";
    });
  }

  appLayout.classList.add("state-mode");
  appLayout.classList.add("voter-registration-mode");
  appLayout.classList.remove("margin-map-mode");
  appLayout.classList.remove("scenario-active");
  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.add("hidden");
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  // election-sidebar/house-sidebar/margin-map-sidebar carry inline display
  // styles left over from whichever view was last shown that would
  // otherwise outrank the CSS .voter-registration-mode rule.
  if (electionSidebarEl) electionSidebarEl.style.display = "none";
  if (houseSidebarEl) houseSidebarEl.style.display = "none";
  if (marginMapSidebarEl) marginMapSidebarEl.style.display = "none";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none";
  // raceSummaryEl is populated once county data loads (renderVoterRegistrationSummary) — left as-is here rather than cleared, to avoid a visible flash to empty.
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";

  setBackButtonLabel("US Map");
  if (topbarStateName) topbarStateName.textContent = name || "";
  document.title = `${name || ""} — Voter Registration Map — 2026 Midterms`.trim();

  const url = `/state/${fips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips, voterRegistration: true }, "", url);

  countyLayer.style("display", null).attr("opacity", 0);

  loadVoterRegistrationCounties(fips, "general").then(() => {
    nationalLayer.style("display", "none");
    countyLayer.transition().duration(FADE_DURATION).attr("opacity", 1);
  });
}

// Looks up which real Race backs each of this state's two hypothetical
// scenarios (see /api/state/{fips}/margin-scenarios and
// ingestion/compute_margin_scenarios.py) — cached per state fips, since the
// underlying data only changes via a fresh ingestion run, not per page view.
function fetchMarginScenarios(fips) {
  if (marginScenarioCache[fips]) return Promise.resolve(marginScenarioCache[fips]);
  return fetch(`/api/state/${fips}/margin-scenarios`)
    .then((r) => r.json())
    .then((data) => {
      marginScenarioCache[fips] = data;
      return data;
    });
}

// Shows the scenario toggle only once this state actually has at least one
// computed scenario (Phase 1's presidential-only backbone won't cover every
// state on day one — see ingestion/compute_margin_scenarios.py's per-state
// skip log), and hides whichever individual button has no race_id yet —
// mirrors applyStateOfficeToggleVisibility's hide-if-no-data pattern.
function updateMarginScenarioToggleVisibility(fips) {
  if (!marginScenarioToggleEl) return;
  const cached = marginScenarioCache[fips];
  const hasAny = !!(cached && (cached.GOP_51 || cached.DEM_51));
  marginScenarioToggleEl.classList.toggle("hidden", !hasAny);
  marginScenarioToggleEl.querySelectorAll("li[data-scenario]").forEach((b) => {
    b.classList.toggle("hidden", !(cached && cached[b.dataset.scenario]));
  });
}

// Deselects whichever scenario (if any) is active, reverting to the plain
// neutral county view — used when re-clicking an already-selected scenario.
function clearMarginScenario() {
  if (!activeMarginScenario) return;
  activeMarginScenario = null;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  appLayout.classList.remove("scenario-active");
  if (marginScenarioToggleEl) {
    marginScenarioToggleEl.querySelectorAll("li[data-scenario]").forEach((b) => b.classList.remove("selected"));
  }
  raceSummaryEl.innerHTML = "";
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";
}

// Selecting a scenario is just "select a race" into the app's existing
// single-race-selection machinery (selectedRaceId, loadCounties,
// fetchRaceResults, the WebSocket handler's msg.race_id check) — no
// parallel rendering path needed, since countyColor/PARTY_RGB/showCountyDetail
// already do everything a scenario's results need with zero changes.
function selectMarginScenario(key) {
  const fips = currentStateFips;
  const cached = marginScenarioCache[fips];
  const raceId = cached && cached[key];
  if (!raceId) return;

  activeMarginScenario = key;
  selectedRaceId = raceId;
  selectedRaceElectionType = "GENERAL";
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  appLayout.classList.add("scenario-active");
  if (marginScenarioToggleEl) {
    marginScenarioToggleEl.querySelectorAll("li[data-scenario]").forEach((b) =>
      b.classList.toggle("selected", b.dataset.scenario === key)
    );
  }
  countyDetailEl.innerHTML = "";

  loadCounties(fips, raceId);
  fetchRaceResults(fips, raceId);
}

document.querySelectorAll("#margin-scenario-toggle li[data-scenario]").forEach((li) => {
  li.addEventListener("click", () => {
    if (li.dataset.scenario === activeMarginScenario) {
      clearMarginScenario();
      if (currentStateFips) loadCounties(currentStateFips, null);
      return;
    }
    selectMarginScenario(li.dataset.scenario);
  });
});

function zoomOutToNational() {
  if (mode !== "state") return;
  resetZoom();
  clearCountySelection();
  mode = "national";
  currentStateFips = null;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  houseView = null;
  currentDistrictFips = null;
  houseViaAtLarge = false;

  // The state view may have left this on Attorney General/Secretary of
  // State (via the sidebar's "Other" dropdown) — the national map has no
  // way to show either, so fall back to its default rather than trying.
  if (!NATIONAL_OFFICE_TYPES.includes(currentNationalOfficeType)) {
    currentNationalOfficeType = "SENATE";
  }

  setBackButtonLabel("US Map");
  appLayout.classList.remove("state-mode");
  appLayout.classList.remove("margin-map-mode");
  appLayout.classList.remove("voter-registration-mode");
  if (zoomControlEl) zoomControlEl.classList.add("hidden");
  if (nationalOfficeToggleEl) {
    nationalOfficeToggleEl.classList.remove("hidden");
    // currentNationalOfficeType may have changed while inside the state
    // (via #state-office-toggle) without ever touching this topbar
    // control — keep it in sync so it reflects what's about to render.
    document.querySelectorAll("#national-office-toggle button[data-office]").forEach((b) =>
      b.classList.toggle("active", b.dataset.office === currentNationalOfficeType)
    );
    syncNavDropdownActive();
  }
  closeStateOtherMenu();
  if (topbarStateName) topbarStateName.textContent = "";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none";
  document.title = "2026 Midterms — National Map";

  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.remove("hidden");
  fetchNationalGenericBallotPolling();

  const url = "/";
  if (window.location.pathname !== url) window.history.pushState({}, "", url);

  // Also re-fetches if the state view switched to an office type the
  // national map has never shown yet this session — same reasoning.
  fetchNationalGeojson(currentNationalOfficeType).then(() => {
    nationalLayer.style("display", null);
    renderNational();

    countyLayer.transition().duration(FADE_DURATION).attr("opacity", 0).on("end", () => {
      countyLayer.style("display", "none");
    });
    nationalLayer.selectAll("path").transition().duration(ZOOM_DURATION).attr("opacity", 1);
    nationalLayer.transition().duration(ZOOM_DURATION).attr("transform", null);
  });
}

// ---------- House view: national -> state districts -> a district's counties ----------
//
// Reuses countyLayer for both the district-list and district-counties
// renders (never shown at the same time as the Senate/Governor county view
// or each other). Once a district is selected, its own race list/results/
// county breakdown work exactly like Senate/Governor's (same countyColor,
// showCountyDetail, fetchRaceResults) — a district is just a smaller,
// per-district "state" for these purposes.

function districtTooltipHtml(props) {
  const keyRaceLine = props.is_key_race ? `<div class="tooltip-key-race">★ KEY RACE</div>` : "";
  if (props.status === "UPCOMING") {
    let line = `<strong>${props.name}</strong>${keyRaceLine}<br>General election — upcoming`;
    if (props.next_poll_close_et) {
      const d = new Date(props.next_poll_close_et);
      line += `<br>Polls close: ${d.toLocaleString("en-US", { timeZone: "America/New_York", dateStyle: "medium", timeStyle: "short" })} ET`;
    }
    return line;
  }
  return `<strong>${props.name}</strong>${keyRaceLine}<br>Click to see counties`;
}

function renderDistricts(geojson) {
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitStateProjection(geojson, [[pad, pad], [width - pad, height - pad]]);
  const path = d3.geoPath(projection);

  const paths = countyLayer.selectAll("path").data(geojson.features, (d) => d.properties.fips);

  paths
    .enter()
    .append("path")
    .attr("class", "district-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", statusColor)
    .on("mousemove", (event, d) => {
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = districtTooltipHtml(d.properties);
    })
    .on("mouseleave", () => {
      tooltip.style.display = "none";
    })
    .on("click", (event, d) => {
      showDistrictCounties(currentStateFips, d.properties.fips, d.properties.name, false, d.properties.cook_pvi);
    });

  paths.exit().remove();
}

function renderDistrictCounties(geojson) {
  lastCountyFeatures = geojson.features || [];
  lastCountyGeojsonSummary = null;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitStateProjection(geojson, [[pad, pad], [width - pad, height - pad]]);
  const path = d3.geoPath(projection);

  const paths = countyLayer.selectAll("path").data(geojson.features, (d) => d.properties.fips);

  paths
    .enter()
    .append("path")
    .attr("class", "county-path")
    .merge(paths)
    .attr("d", path)
    .attr("fill", countyColor)
    .classed("selected", (d) => selectedCountyFips.has(d.properties.fips))
    .on("mousemove", (event, d) => {
      hoveredCountyFips = d.properties.fips;
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = countyTooltipHtml(d.properties);
    })
    .on("mouseleave", () => {
      hoveredCountyFips = null;
      tooltip.style.display = "none";
    })
    .on("click", (event, d) => {
      if (countySelectMode === "multi") {
        toggleCountySelection(d.properties.fips);
        return;
      }
      showCountyDetail(d.properties.fips, d.properties.name);
    });

  paths.exit().remove();
  renderMultiselectSummary();
}

function fetchDistricts(fips) {
  if (districtGeojsonCache[fips]) return Promise.resolve(districtGeojsonCache[fips]);
  return fetch(`/api/state/${fips}/districts.geojson`)
    .then((r) => r.json())
    .then((geojson) => {
      districtGeojsonCache[fips] = geojson;
      return geojson;
    });
}

function fetchDistrictCounties(fips, districtFips, raceId) {
  const key = `${fips}:${districtFips}:${raceId || ""}`;
  if (districtCountiesCache[key]) return Promise.resolve(districtCountiesCache[key]);
  const url = raceId
    ? `/api/state/${fips}/district/${districtFips}/counties.geojson?race_id=${raceId}`
    : `/api/state/${fips}/district/${districtFips}/counties.geojson`;
  return fetch(url)
    .then((r) => r.json())
    .then((geojson) => {
      districtCountiesCache[key] = geojson;
      return geojson;
    });
}

function loadDistrictCounties(fips, districtFips, raceId) {
  return fetchDistrictCounties(fips, districtFips, raceId).then((geojson) => {
    if (selectedRaceElectionType === "PRIMARY") {
      extendCandidateColorMapFromCounties(geojson);
    }
    renderDistrictCounties(geojson);
    return geojson;
  });
}

// Mirrors renderRaceList, but for one district's races (no office-type
// toggle — a district only ever has one office) rendered into the same
// district-list sidebar element used for picking a district in the first
// place, since the two views are never shown at once.
function renderHouseRaceList(races) {
  districtRacesCache[`${currentStateFips}:${currentDistrictFips}`] = races;
  if (topbarKeyRaceBadge) {
    topbarKeyRaceBadge.style.display = races.some((r) => r.is_key_race) ? "inline-block" : "none";
  }
  districtListEl.innerHTML = "";

  const filtered = races
    .filter((r) => r.election_type === currentHouseElectionType)
    .slice()
    .sort((a, b) => a.election_date.localeCompare(b.election_date));

  if (!filtered.length) {
    const empty = document.createElement("li");
    empty.className = "empty-hint";
    empty.textContent = `No ${currentHouseElectionType.toLowerCase()} races.`;
    districtListEl.appendChild(empty);
    raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
    countyDetailEl.innerHTML = "";
    return;
  }

  filtered.forEach((r) => {
    const li = document.createElement("li");
    const runoffTag = r.is_runoff ? '<span class="runoff-tag">RUNOFF</span>' : "";
    const keyRaceTag = r.is_key_race ? '<span class="key-race-tag">★ KEY RACE</span>' : "";
    const displayStatus = r.status === "UPCOMING" ? "UPCOMING" : "PAST";
    const label = r.party ? `${abbreviateParty(r.party)} Primary` : "General";
    li.innerHTML = `${label}${runoffTag}${keyRaceTag} <span class="status ${displayStatus}">${displayStatus}</span><span class="race-date">${formatRaceDate(r.election_date)}</span>`;
    li.addEventListener("click", () => {
      document.querySelectorAll("#district-list li").forEach((el) => el.classList.remove("selected"));
      li.classList.add("selected");
      selectedRaceId = r.id;
      selectedRaceElectionType = r.election_type;
      countyDetailEl.innerHTML = "";
      ensureCandidateColorMapFor(r);
      fetchRaceResults(currentStateFips, selectedRaceId).then(() => {
        loadDistrictCounties(currentStateFips, currentDistrictFips, selectedRaceId);
      });
      fetchPolling(currentStateFips, selectedRaceId, r);
    });
    districtListEl.appendChild(li);
  });
}

function loadHouseRaces(fips, districtFips) {
  return fetch(`/api/state/${fips}/district/${districtFips}/races`)
    .then((r) => r.json())
    .then(renderHouseRaceList);
}

const houseElectionToggleEl = document.getElementById("house-election-type-toggle");
if (houseElectionToggleEl) {
  houseElectionToggleEl.querySelectorAll("button").forEach((btn) => {
    btn.addEventListener("click", () => {
      houseElectionToggleEl.querySelectorAll("button").forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      currentHouseElectionType = btn.dataset.type;
      selectedRaceId = null;
      selectedRaceElectionType = null;
      selectedRaceIsBlanketPrimary = false;
      resetCandidateColorMap();
      if (currentStateFips && currentDistrictFips) {
        renderHouseRaceList(districtRacesCache[`${currentStateFips}:${currentDistrictFips}`] || []);
        loadDistrictCounties(currentStateFips, currentDistrictFips, null);
        raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
        countyDetailEl.innerHTML = "";
      }
    });
  });
}

function districtNumberSortKey(props) {
  return (props.district_number || "").padStart(3, "0");
}

function renderDistrictSidebarList(geojson) {
  districtListEl.innerHTML = "";
  const features = (geojson.features || [])
    .slice()
    .sort((a, b) => districtNumberSortKey(a.properties).localeCompare(districtNumberSortKey(b.properties)));
  features.forEach((f) => {
    const li = document.createElement("li");
    li.textContent = f.properties.name;
    li.dataset.districtFips = f.properties.fips;
    li.addEventListener("click", () => {
      showDistrictCounties(currentStateFips, f.properties.fips, f.properties.name, false, f.properties.cook_pvi);
    });
    districtListEl.appendChild(li);
  });
}

function currentStateName() {
  return (nationalGeojson?.features || []).find((f) => f.properties.fips === currentStateFips)?.properties.name || "";
}

function showDistrictCounties(fips, districtFips, districtName, viaAtLarge, cookPvi) {
  resetCountySelectMode(fips);
  houseView = "district-counties";
  currentDistrictFips = districtFips;
  houseViaAtLarge = viaAtLarge;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  currentHouseElectionType = "GENERAL";
  resetCandidateColorMap();

  // Fully zoomed into one district — the list of other districts isn't
  // relevant here, so it's cleared (and replaced by this district's own
  // race list once loadHouseRaces resolves) rather than just highlighting
  // the selected one (restored by backToDistrictList when backing out).
  districtListEl.innerHTML = "";
  if (houseElectionToggleEl) {
    houseElectionToggleEl.style.display = "";
    houseElectionToggleEl.querySelectorAll("button").forEach((b) => b.classList.toggle("active", b.dataset.type === "GENERAL"));
  }

  const stateName = currentStateName();
  if (topbarStateName) topbarStateName.textContent = stateName ? `${stateName} — ${districtName}` : districtName;
  countyDetailEl.innerHTML = "";
  raceSummaryEl.innerHTML = '<p class="hint">Select a race to see results.</p>';
      if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none"; // avoid a stale badge while this district's races load
  if (houseSidebarHintEl) {
    houseSidebarHintEl.textContent = viaAtLarge
      ? `${districtName} — at-large, covers the whole state.`
      : `Viewing ${districtName}.`;
  }
  // Cook PVI: how many points more R/D this district voted than the nation
  // as a whole (2020+2024 presidential blend), sourced per district by
  // ingestion/load_cook_pvi.py — null for the handful of newly-redrawn
  // districts no reliable recalculated PVI exists for yet, shown honestly
  // as "not available" rather than a guessed number. Top-right of the
  // topbar, only while a specific district is on screen (hidden again by
  // every other view — see enterStateView/zoomOutToNational/
  // backToDistrictList/enterHouseView).
  if (topbarDistrictPvi) {
    topbarDistrictPvi.textContent = `Cook PVI: ${cookPvi || "not available"}`;
    topbarDistrictPvi.style.display = "inline-block";
  }
  // An at-large district has no district list to go "back" to — that back
  // button still just leads to the national map.
  setBackButtonLabel(viaAtLarge ? "US Map" : "Statewide Map");

  const url = `/state/${fips}/district/${districtFips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips, districtFips }, "", url);

  loadDistrictCounties(fips, districtFips, null);
  loadHouseRaces(fips, districtFips);
}

function backToDistrictList() {
  clearCountySelection();
  houseView = "districts";
  currentDistrictFips = null;
  selectedRaceId = null;
  selectedRaceElectionType = null;
  selectedRaceIsBlanketPrimary = false;
  resetCandidateColorMap();
  countyDetailEl.innerHTML = "";
  raceSummaryEl.innerHTML = "";
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (houseElectionToggleEl) houseElectionToggleEl.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none"; // back to the district list — no single district selected anymore
  setBackButtonLabel("US Map");

  const stateName = currentStateName();
  if (topbarStateName) topbarStateName.textContent = stateName;

  const url = `/state/${currentStateFips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips: currentStateFips }, "", url);

  const cached = districtGeojsonCache[currentStateFips];
  if (cached) {
    if (houseSidebarHintEl) {
      houseSidebarHintEl.textContent = `${stateName} has ${cached.features.length} congressional districts. Click one to zoom in.`;
    }
    renderDistrictSidebarList(cached);
    renderDistricts(cached);
  }
}

function enterHouseView(fips, name) {
  resetZoom();
  resetCountySelectMode(fips);
  mode = "state";
  currentStateFips = fips;
  houseView = null;
  currentDistrictFips = null;
  houseViaAtLarge = false;

  setBackButtonLabel("US Map");
  appLayout.classList.add("state-mode");
  appLayout.classList.remove("margin-map-mode"); // defensive — in case the previous view was a Margin Map
  appLayout.classList.remove("voter-registration-mode"); // defensive — in case the previous view was Voter Registration Map
  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.add("hidden");
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  document.querySelectorAll("#state-office-toggle button[data-office]").forEach((b) => {
    b.classList.toggle("active", b.dataset.office === "HOUSE");
  });
  if (stateOfficeOtherBtn) stateOfficeOtherBtn.classList.remove("active"); // House isn't behind "Other"
  closeStateOtherMenu();
  // House mode never otherwise needs the statewide Senate/Governor race
  // list — fetch (or reuse cached) it purely to know which of those two
  // buttons this state actually has this cycle.
  fetchAndCacheRaces(fips).then(applyStateOfficeToggleVisibility);
  if (electionSidebarEl) electionSidebarEl.style.display = "none";
  if (houseSidebarEl) houseSidebarEl.style.display = "";
  if (topbarStateName) topbarStateName.textContent = name || "";
  if (topbarKeyRaceBadge) topbarKeyRaceBadge.style.display = "none";
  if (topbarDistrictPvi) topbarDistrictPvi.style.display = "none"; // landing on the district list, not one specific district yet
  document.title = `${name || ""} — 2026 Midterms`.trim();
  raceSummaryEl.innerHTML = "";
  countyDetailEl.innerHTML = "";
  if (pollingSummaryEl) pollingSummaryEl.innerHTML = "";
  if (houseSidebarHintEl) houseSidebarHintEl.textContent = "Loading districts…";
  districtListEl.innerHTML = "";

  const url = `/state/${fips}`;
  if (window.location.pathname !== url) window.history.pushState({ fips }, "", url);

  countyLayer.style("display", null).attr("opacity", 0);

  fetchDistricts(fips).then((geojson) => {
    nationalLayer.style("display", "none");
    countyLayer.transition().duration(FADE_DURATION).attr("opacity", 1);

    const features = geojson.features || [];
    if (features.length === 1) {
      // At-large: this state's one district covers the whole state, so
      // skip the district-list step entirely, same as Senate/Governor.
      const only = features[0];
      if (houseSidebarHintEl) houseSidebarHintEl.textContent = `${name} has one at-large congressional district.`;
      showDistrictCounties(fips, only.properties.fips, only.properties.name, true, only.properties.cook_pvi);
    } else {
      houseView = "districts";
      if (houseSidebarHintEl) {
        houseSidebarHintEl.textContent = `${name} has ${features.length} congressional districts. Click one to zoom in.`;
      }
      renderDistrictSidebarList(geojson);
      renderDistricts(geojson);
    }
  });
}

backButton.addEventListener("click", () => {
  // A district reached by manually clicking it (not the at-large auto-skip)
  // backs up one level, to the district list, rather than all the way to
  // the national map.
  if (currentNationalOfficeType === "HOUSE" && houseView === "district-counties" && !houseViaAtLarge) {
    backToDistrictList();
    return;
  }
  zoomOutToNational();
});

window.addEventListener("popstate", () => {
  const { fips, districtFips } = window.INITIAL_STATE_FIPS_FROM_PATH();

  if (fips && mode === "national") {
    fetchNationalGeojson().then(() => {
      if (currentNationalOfficeType === "HOUSE") {
        enterHouseViaHistory(fips, districtFips);
      } else {
        enterStateViaHistory(fips);
      }
    });
    return;
  }
  if (fips && mode === "state" && currentNationalOfficeType === "HOUSE") {
    if (districtFips) {
      fetchDistricts(fips).then((geojson) => {
        const match = (geojson.features || []).find((f) => f.properties.fips === districtFips);
        showDistrictCounties(fips, districtFips, match ? match.properties.name : "District", geojson.features.length === 1, match ? match.properties.cook_pvi : null);
      });
    } else if (houseView !== "districts") {
      backToDistrictList();
    }
    return;
  }
  if (!fips && mode === "state") {
    zoomOutToNational();
  }
});

// Matches "/state/{fips}" or "/state/{fips}/district/{districtFips}".
window.INITIAL_STATE_FIPS_FROM_PATH = () => {
  const m = window.location.pathname.match(/^\/state\/(\w+)(?:\/district\/(\w+))?/);
  return { fips: m ? m[1] : null, districtFips: m ? m[2] || null : null };
};

function enterStateViaHistory(fips) {
  // Browser back/forward landed on a state URL without a click — render directly, no zoom animation.
  const feature = (nationalGeojson.features || []).find((f) => f.properties.fips === fips);
  nationalLayer.style("display", "none");
  if (currentNationalOfficeType === "MARGIN_MAP") {
    enterMarginMapView(fips, feature ? feature.properties.name : "");
    return;
  }
  if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    enterVoterRegistrationView(fips, feature ? feature.properties.name : "");
    return;
  }
  enterStateView(fips, feature ? feature.properties.name : "", currentNationalOfficeType);
}

function enterHouseViaHistory(fips, districtFips) {
  const feature = (nationalGeojson.features || []).find((f) => f.properties.fips === fips);
  nationalLayer.style("display", "none");
  const name = feature ? feature.properties.name : "";
  if (!districtFips) {
    enterHouseView(fips, name);
    return;
  }
  // Landed directly on a specific district's URL (e.g. forward navigation).
  mode = "state";
  currentStateFips = fips;
  appLayout.classList.add("state-mode");
  if (nationalPollingPanelEl) nationalPollingPanelEl.classList.add("hidden");
  if (nationalOfficeToggleEl) nationalOfficeToggleEl.classList.add("hidden");
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  document.querySelectorAll("#state-office-toggle button[data-office]").forEach((b) => {
    b.classList.toggle("active", b.dataset.office === "HOUSE");
  });
  if (stateOfficeOtherBtn) stateOfficeOtherBtn.classList.remove("active");
  closeStateOtherMenu();
  fetchAndCacheRaces(fips).then(applyStateOfficeToggleVisibility);
  if (electionSidebarEl) electionSidebarEl.style.display = "none";
  if (houseSidebarEl) houseSidebarEl.style.display = "";
  if (topbarStateName) topbarStateName.textContent = name;
  countyLayer.style("display", null).attr("opacity", 1);
  fetchDistricts(fips).then((geojson) => {
    renderDistrictSidebarList(geojson);
    const match = (geojson.features || []).find((f) => f.properties.fips === districtFips);
    showDistrictCounties(fips, districtFips, match ? match.properties.name : "District", geojson.features.length === 1, match ? match.properties.cook_pvi : null);
  });
}

window.addEventListener("resize", () => {
  resetZoom();
  if (mode === "national") {
    renderNational();
    return;
  }
  if (!currentStateFips) return;
  if (currentNationalOfficeType === "HOUSE") {
    if (houseView === "district-counties" && currentDistrictFips) {
      const cached = districtCountiesCache[`${currentStateFips}:${currentDistrictFips}:${selectedRaceId || ""}`];
      if (cached) renderDistrictCounties(cached);
    } else {
      const cached = districtGeojsonCache[currentStateFips];
      if (cached) renderDistricts(cached);
    }
    return;
  }
  if (currentNationalOfficeType === "VOTER_REGISTRATION") {
    const cached = voterRegistrationGeojsonCache[`${currentStateFips}:${voterRegistrationMode}`];
    if (cached) renderVoterRegistrationCounties(cached, voterRegistrationMode);
    return;
  }
  const cached = countyGeojsonCache[`${currentStateFips}:${selectedRaceId || ""}`];
  if (cached) renderCounties(cached);
});

// ---------- live updates ----------

const wsProto = window.location.protocol === "https:" ? "wss" : "ws";
const ws = new WebSocket(`${wsProto}://${window.location.host}/ws/live`);
ws.onmessage = (evt) => {
  const msg = JSON.parse(evt.data);
  if (msg.type === "race_update" && mode === "state" && msg.race_id === selectedRaceId) {
    loadCounties(currentStateFips, selectedRaceId);
  }
};

// ---------- initial load ----------

fetchNationalGeojson()
  .then(() => {
    if (window.INITIAL_STATE_FIPS) {
      const fips = window.INITIAL_STATE_FIPS;
      const feature = nationalGeojson.features.find((f) => f.properties.fips === fips);
      nationalLayer.style("display", "none");
      enterStateView(fips, feature ? feature.properties.name : topbarStateName?.textContent || "");
    } else {
      renderNational();
      fetchNationalGenericBallotPolling();
    }
  })
  .catch((err) => {
    showBanner((err && err.detail) || "Could not load state boundary data.");
  });

// Upcoming elections (2027 and later, and any other election still ahead): the controls and behaviour every election map of this app has, on the maps that
// have no votes yet. Their own files draw the map and the sidebars (France, Italy, Poland, Estonia, Slovakia, Andorra, Slovenia, Mongolia, Switzerland, and the
// generic legislative / presidential / combined shells driven by the manifests); this file adds what a typical presidential or parliamentary election map has and
// they lacked, once, for all of them:
//   * Shade by (Candidate Strength on a presidential map, Party Strength on a parliamentary one, Flat) -- the same buttons as every other election map;
//   * Map Selection Mode Single / Multiselect with its F / D / R hotkeys and a Combined Results card in the left panel. Before any vote the card says so and
//     adds what the map's own units really carry (the seats of a parliamentary unit), never an invented figure;
//   * the First Round / Runoff buttons on the two-round presidential maps that had none (France, Slovenia, Mongolia). The runoff stays disabled -- with the reason
//     as its tooltip -- until a first round has produced finalists, as on the generic presidential shell.
// Loaded after map_app.js, whose layers, state and helpers it uses. A new upcoming map needs only an entry in UPCOMING_BESPOKE below (or a manifest event).

// The maps drawn by their own code: unit path selector, what a unit is called, and the round dates/notes of a two-round presidential election.
const UPCOMING_BESPOKE = {
  france: { path: "path.france-department-path", noun: ["department", "departments"], rounds: () => ({ first: FRANCE_ELECTION_DATES.round1, runoff: FRANCE_ELECTION_DATES.round2 }) },
  italy: { path: "path.italy-constituency-path", noun: ["constituency", "constituencies"] },
  poland: { path: "path.poland-constituency-path", noun: ["constituency", "constituencies"] },
  estonia: { path: "path.estonia-constituency-path", noun: ["electoral district", "electoral districts"] },
  slovakia: { path: "path.slovakia-constituency-path", noun: ["region", "regions"] },
  andorra: { path: "path.andorra-constituency-path", noun: ["parish", "parishes"] },
  slovenia: { path: "path.slovenia-constituency-path", noun: ["municipality", "municipalities"], rounds: () => ({ first: SLOVENIA_ELECTION_NOTE }) },
  mongolia: { path: "path.mongolia-constituency-path", noun: ["aimag", "aimags"], rounds: () => ({ first: MONGOLIA_ELECTION_NOTE }) },
  switzerland: { path: "path.switzerland-constituency-path", noun: ["canton", "cantons"] },
};

function upcomingKey() {
  return mode === "country" && !showingWorld ? activeCountryMap : null;
}
// The manifest event of the active map, if it is one of the generic shells.
function upcomingManifestEvent(key) {
  if (!key) return null;
  if (typeof legislativeEventFor === "function" && legislativeEventFor(key)) return { kind: "legislative", ev: legislativeEventFor(key), path: "path.legislative-unit-path" };
  if (typeof presidentialEventFor === "function" && presidentialEventFor(key)) return { kind: "presidential", ev: presidentialEventFor(key), path: "path.presidential-unit-path" };
  if (typeof combinedEventFor === "function" && combinedEventFor(key)) return { kind: "presidential", ev: combinedEventFor(key), path: "path.combined-unit-path" };
  return null;
}
function upcomingSelector(key = upcomingKey()) {
  if (!key) return null;
  return UPCOMING_BESPOKE[key]?.path || upcomingManifestEvent(key)?.path || null;
}
function upcomingActive() {
  return Boolean(upcomingSelector());
}
function upcomingNoun() {
  const key = upcomingKey();
  const bespoke = key && UPCOMING_BESPOKE[key];
  if (bespoke) return { singular: bespoke.noun[0], plural: bespoke.noun[1] };
  const found = upcomingManifestEvent(key);
  const geography = found?.ev?.geography;
  if (!geography?.kind) return null;
  return { singular: geography.kind.toLowerCase(), plural: (geography.label || `${geography.kind}s`).toLowerCase() };
}
function upcomingUnitId(d) {
  const id = d?.properties?.id ?? d?.id ?? d?.properties?.name;
  return id == null ? null : String(id);
}
// The units on screen, in the shape the shared multiselect reads. The seats are the unit's own figure where its file carries one.
function upcomingFeatures() {
  const selector = upcomingSelector();
  if (!selector) return [];
  return svg.selectAll(selector).data().filter(Boolean).map((d) => ({
    properties: {
      fips: upcomingUnitId(d), name: d.properties?.name || String(upcomingUnitId(d)), has_results: false, votes: null, candidates: [],
      seats: Number.isFinite(d.properties?.seats) ? d.properties.seats : null,
    },
  })).filter((f) => f.properties.fips != null);
}
function upcomingHighlightSelection() {
  const selector = upcomingSelector();
  if (selector) svg.selectAll(selector).classed("selected", (d) => selectedCountyFips.has(upcomingUnitId(d)));
}
// Combined Results before a vote: which units, the seats they carry together, and that nothing is counted.
function upcomingMultiselectHtml(selected) {
  const noun = countyNoun(null, { plural: selected.length !== 1 });
  const seats = selected.map((f) => f.properties.seats);
  const seatLine = seats.every((n) => n != null) && seats.length
    ? `<div class="multiselect-total-number">${seats.reduce((a, b) => a + b, 0)}</div><p class="multiselect-total-label">seats in the selected ${noun}</p>` : "";
  const names = selected.map((f) => escapeHtmlAttr(f.properties.name)).join(", ");
  return `<div class="multiselect-results-card"><h4>Combined Results — ${selected.length} ${noun}</h4>${seatLine}<p class="hint">No votes cast yet.</p><div class="multiselect-total-label">${names}</div></div>`;
}

// ---- the same Single / Multiselect behaviour as every other map: a click adds or removes the unit (the map's own click handler never runs) ----
function upcomingUnitUnderPointer(event) {
  const selector = upcomingSelector();
  const path = selector && event.target instanceof Element ? event.target.closest("path") : null;
  return path && path.matches(selector) ? path : null;
}
function setupUpcomingSelection() {
  const node = svg.node();
  node.addEventListener("click", (event) => {
    if (countySelectMode !== "multi") return;
    const path = upcomingUnitUnderPointer(event);
    if (!path) return;
    event.stopPropagation();
    event.preventDefault();
    lastCountyFeatures = upcomingFeatures();
    toggleCountySelection(upcomingUnitId(path.__data__));
  }, true);
  node.addEventListener("mousemove", (event) => {
    const path = upcomingUnitUnderPointer(event);
    if (path) hoveredCountyFips = upcomingUnitId(path.__data__);
  }, true);
  node.addEventListener("mouseleave", () => { if (upcomingActive()) hoveredCountyFips = null; });
}

// ---- the round buttons of the two-round maps that drew none ----
function syncUpcomingRoundToggle(key) {
  const toggle = document.getElementById(`${key}-round-toggle`);
  const rounds = UPCOMING_BESPOKE[key]?.rounds?.();
  if (!toggle || !rounds) return;
  const first = toggle.querySelector('button[data-round="ROUND1"]');
  const runoff = toggle.querySelector('button[data-round="RUNOFF"]');
  if (first) { first.classList.add("active"); first.title = rounds.first || ""; }
  if (runoff) {
    runoff.disabled = true;
    runoff.classList.remove("active");
    runoff.title = `${rounds.runoff ? `${rounds.runoff}. ` : ""}The runoff opens only once the first round shows no candidate has won.`;
  }
}

// ---- keep the layout classes in step with the map on screen ----
let upcomingShownKey = null;
function syncUpcomingMode() {
  const key = upcomingActive() ? upcomingKey() : null;
  appLayout.classList.toggle("upcoming-election-mode", Boolean(key));
  const presidential = Boolean(key) && (key in UPCOMING_BESPOKE ? Boolean(UPCOMING_BESPOKE[key].rounds) : upcomingManifestEvent(key).kind === "presidential");
  appLayout.classList.toggle("upcoming-presidential", presidential);
  if (key) appLayout.dataset.upcoming = key; else delete appLayout.dataset.upcoming;
  if (key === upcomingShownKey) return;
  upcomingShownKey = key;
  if (key) {
    resetCountySelectMode();                               // a map is always entered in Single mode, with nothing selected
    syncUpcomingRoundToggle(key);
  }
}
new MutationObserver(syncUpcomingMode).observe(appLayout, { attributes: true, attributeFilter: ["class"] });
setupUpcomingSelection();

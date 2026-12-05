// The Gambia: the presidential election of 5 December 2026, one round, most votes wins (ingestion/build_gambia_presidential_results.py: the constituency
// declarations as The Standard and The Alkamba Times publish them, and the Electoral Commission's own 2021 sheet). Built like Brazil's presidential map: the same rows,
// ballots, hover boxes and single / multiple selection. The national map shades each of the seven administrative
// areas by who leads it (Candidate Strength / Flat / Votes Left), with Greater Banjul repeated larger in an inset box. Clicking an area opens its
// constituencies: the area's own result takes the right sidebar and a clicked constituency's goes to the left card.
// Loaded after map_app.js, whose layers, helpers and shared election panels it uses.

const GAMBIA_FLAG_HTML = `<img src="/static/images/flags/gambia.svg" alt="" class="tooltip-flag-icon">`;
const GAMBIA_INSET = { label: "Greater Banjul", areas: ["banjul", "kanifing"] };
const GAMBIA_DETAIL_PADDING_RATIO = 0.08;
const GAMBIA_CITY_LABEL_ROOM = 72;          // the country reaches its western edge with Serekunda and Gunjur, whose names sit to the left of their pins
// The capital and the larger towns; positions from each town's English Wikipedia article.
const GAMBIA_CITIES = [
  ["Banjul", 13.4542, -16.5753, true], ["Serekunda", 13.445, -16.675], ["Brikama", 13.2667, -16.65], ["Bakau", 13.4806, -16.6697], ["Sukuta", 13.4167, -16.7],
  ["Farafenni", 13.5667, -15.6], ["Soma", 13.4333, -15.5333], ["Gunjur", 13.1786, -16.7594], ["Janjanbureh", 13.5341, -14.7662], ["Bansang", 13.4333, -14.65], ["Basse Santa Su", 13.3092, -14.2192],
].map(([name, lat, lon, capital], i) => ({ fips: `GM-CITY-${i}`, name, lat, lon, is_capital: Boolean(capital), cluster_rep: true }));

let gambiaResults = null;
let gambiaAreaShapes = null;
let gambiaConstituencyShapes = null;
let gambiaView = "areas";                 // "areas" (the national map) | "area" (one area's constituencies)
let gambiaAreaId = null;
let gambiaSelected = null;                // the constituency shown in the left card
let gambiaShown = "";                     // what the last repaint drew, so an unchanged refresh leaves the page alone

// no-store: this file is rewritten every minute while the count is in progress
function fetchGambiaResults(force = false) {
  if (gambiaResults && !force) return Promise.resolve(gambiaResults);
  return fetch("/static/data/gambia_presidential_results.json", { cache: "no-store" })
    .then((r) => { if (!r.ok) throw new Error("Gambia results unavailable"); return r.json(); })
    .then((data) => {
      gambiaResults = data;
      if (typeof worldRecolor === "function" && showingWorld) worldRecolor("GMB", gambiaWorldColor());
      return data;
    });
}
function fetchGambiaShapes() {
  if (gambiaAreaShapes && gambiaConstituencyShapes) return Promise.resolve(true);
  return Promise.all([fetchCountryGeometry("gambia_areas.geojson"), fetchCountryGeometry("gambia_constituencies.geojson")]).then(([areas, constituencies]) => {
    gambiaAreaShapes = areas;
    gambiaConstituencyShapes = constituencies;
    return true;
  });
}

function gambiaCandidate(id) {
  return gambiaResults?.candidates.find((c) => c.id === id) || null;
}
function gambiaPollsClosed() {
  return Boolean(gambiaResults) && Date.now() >= Date.parse(gambiaResults.pollsClose);
}
function gambiaIsLive() {
  return Boolean(gambiaResults?.national.reporting);
}
function gambiaWinner() {
  return gambiaResults?.national.winner?.candidate || null;
}
function gambiaWorldColor() {
  if (gambiaWinner()) return PERU_ACCENT_GREEN;
  const day = gambiaResults ? gambiaResults.electionDate : "2026-12-05";
  return Date.now() >= Date.parse(`${day}T00:00:00Z`) ? MIXED_STATUS_WORLD_MAP_COLOR : STATUS_COLORS.UPCOMING;
}
// Times are held with their zone (Banjul keeps GMT) and shown in Eastern Time.
function gambiaPollsCloseText() {
  return new Date(gambiaResults.pollsClose).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
}
function gambiaStatusText() {
  if (!gambiaPollsClosed()) return `Polls close ${gambiaPollsCloseText()}`;
  return "Awaiting the first constituency declaration. Polls have closed.";
}

// [{candidate, votes, pct}] for the whole ballot of a place with a count, most first.
function gambiaRanked(unit) {
  if (!unit || !unit.votes || !unit.total) return [];
  return Object.entries(unit.votes).map(([id, votes]) => ({ candidate: gambiaCandidate(id), votes, pct: (100 * votes) / unit.total }))
    .filter((e) => e.candidate).sort((a, b) => b.votes - a.votes);
}
// A constituency's estimated votes still to come, as the builder worked it out: 0 once whole, null before anything anywhere is in.
function gambiaConstituencyVotesLeft(c) {
  return c.votesLeft ?? null;
}
function gambiaAreaConstituencies(area = gambiaAreaId) {
  return Object.entries(gambiaResults?.constituencies || {}).filter(([, c]) => c.area === area).map(([id, c]) => ({ id, ...c }));
}
function gambiaVotesLeftOf(unit) {
  return unit.constituencies === undefined ? gambiaConstituencyVotesLeft(unit) : unit.votesLeft;
}
function gambiaVotesLeftCap() {
  const units = gambiaView === "area" ? gambiaAreaConstituencies() : Object.values(gambiaResults?.areas || {});
  return Math.max(0, ...units.map((u) => (u.total || 0) + (gambiaVotesLeftOf(u) || 0)));
}
function gambiaUnitColor(unit) {
  if (!unit) return NO_RESULT_COLOR;
  if (countyColorMode === "VOTES_LEFT") {
    if (!gambiaPollsClosed()) return STATUS_COLORS.UPCOMING;
    const left = gambiaVotesLeftOf(unit);
    return left == null ? votesLeftShade(1) : votesLeftCountShade(left, gambiaVotesLeftCap());
  }
  const [first, second] = gambiaRanked(unit);
  if (!first) return gambiaIsLive() ? NO_RESULT_COLOR : STATUS_COLORS.UPCOMING;
  if (countyColorMode === "RAW") return first.candidate.color;
  return marginTintCss(hexToRgb(first.candidate.color), Math.max(0, first.pct - (second ? second.pct : 0)) / 100);
}
// The colours on screen, for the map key: the candidates leading a place on the map, or everyone on the ballot before any count.
function gambiaKeyCandidates() {
  if (!gambiaResults) return [];
  const units = gambiaView === "area" ? gambiaAreaConstituencies() : Object.values(gambiaResults.areas);
  const leading = new Set(units.map((u) => gambiaRanked(u)[0]?.candidate.id).filter(Boolean));
  return gambiaResults.candidates.filter((c) => !leading.size || leading.has(c.id));
}

function gambiaCandidateLabel(c) {
  return `${c.name} (${c.partyShort})`;
}
function gambiaWinnerBadge(color) {
  return `<span class="badge badge-winner" style="background:${color};color:${contrastTextColor(hexToRgb(color))}">WINNER</span>`;
}
// One row, the same markup as Brazil's (brazilResultRowHtml): portrait, name (party), votes and share, the bar in the candidate's colour; only a winner is highlighted.
function gambiaRowHtml(c, votes, pct, { won = false, margin = "" } = {}) {
  const rgb = hexToRgb(c.color);
  const incumbent = c.incumbent ? '<span class="badge badge-incumbent">INC</span>' : "";
  const highlight = won ? ` style="--winner-bg: rgba(${rgb.join(", ")}, 0.15); --winner-border: rgba(${rgb.join(", ")}, 0.55);"` : "";
  const figures = votes == null ? "—" : `${votes.toLocaleString("en-US")} — ${pct.toFixed(2)}%`;
  return `<div class="candidate-row${won ? " winner" : ""}"${highlight} data-bar-color="${c.color}"><span>${partyColorPhotoHtml(c.photo, c.color)}${escapeHtmlAttr(gambiaCandidateLabel(c))}${incumbent}${won ? gambiaWinnerBadge(c.color) : ""}</span><span>${figures}</span>${margin}</div>`;
}
// A unit's whole ballot, the leader carrying the "Leads by" margin. `winner` marks the national winner.
function gambiaResultRowsHtml(unit, { winner = null } = {}) {
  const ranked = gambiaRanked(unit);
  const margin = leadMarginHtml(ranked.map((e) => e.votes));
  return ranked.map((e, i) => gambiaRowHtml(e.candidate, e.votes, e.pct, { won: winner === e.candidate.id, margin: i === 0 ? margin : "" })).join("");
}
function gambiaBallotRowsHtml() {
  return gambiaResults.candidates.map((c) => gambiaRowHtml(c, null, null)).join("");
}
// The 4 December 2021 result of a place, shown while it has none of its own.
function gambiaPreviousHtml(record) {
  const previous = gambiaResults.previous;
  if (!record || !record.total) return "";
  const rows = Object.entries(record.votes).sort((a, b) => b[1] - a[1]).filter(([, votes]) => votes > 0).map(([id, votes]) => {
    const c = previous.candidates.find((p) => p.id === id);
    return gambiaRowHtml(c, votes, (100 * votes) / record.total);
  }).join("");
  return `<div class="gambia-previous"><div class="gambia-office">${escapeHtmlAttr(previous.label)} presidential result</div>${rows}</div>`;
}
function gambiaReportedLine(unit) {
  const partial = unit.partial ? ` · ${unit.partial} partial` : "";
  return `<div class="gambia-office">${unit.reporting} of ${unit.constituencies} constituencies reporting${partial}</div>`;
}
function gambiaCountHtml(unit) {
  if (!unit.reporting) return countedBarHtml(0, `No votes counted yet — Election Day: ${formatRaceDate(gambiaResults.electionDate)}`);
  return expectedVoteInHtml(unit.expectedFraction, unit.votesLeft) + gambiaReportedLine(unit);
}

function gambiaUnitTooltipHtml(name, subtitle, unit, { fraction, left, footer = "", previous = null } = {}) {
  const head = `<strong>${escapeHtmlAttr(name)}</strong><div class="tooltip-more">${escapeHtmlAttr(subtitle)}</div>`;
  const ranked = gambiaRanked(unit);
  if (!ranked.length) {
    const last = previous && previous.total ? Object.entries(previous.votes).sort((a, b) => b[1] - a[1])[0] : null;
    const was = last ? gambiaResults.previous.candidates.find((p) => p.id === last[0]) : null;
    return `${head}<div class="tooltip-candidate">${gambiaPollsClosed() ? "No result declared yet" : gambiaStatusText()}</div>`
      + `<div class="tooltip-more">${unit.registered.toLocaleString("en-US")} registered voters</div>`
      + (was ? `<div class="tooltip-more">2021: ${escapeHtmlAttr(gambiaCandidateLabel(was))} ${((100 * last[1]) / previous.total).toFixed(1)}%</div>` : "");
  }
  const rows = ranked.slice(0, 3).map((e) =>
    `<div class="tooltip-candidate">${partyColorPhotoHtml(e.candidate.photo, e.candidate.color)}${escapeHtmlAttr(gambiaCandidateLabel(e.candidate))}: ${e.votes.toLocaleString("en-US")} - ${e.pct.toFixed(2)}%</div>`).join("");
  const rest = ranked.length - 3;
  const margin = ranked.length > 1
    ? `<div class="tooltip-margin">Margin: ${(ranked[0].pct - ranked[1].pct).toFixed(2)} pts</div><div class="tooltip-margin">Leads by ${(ranked[0].votes - ranked[1].votes).toLocaleString("en-US")} votes</div>` : "";
  return `${head}${rows}${rest > 0 ? `<div class="tooltip-more">+${rest} more candidate(s)</div>` : ""}${margin}`
    + (left == null ? "" : `<div class="tooltip-votes-left">~${left.toLocaleString("en-US")} votes left</div>`)
    + `${reportingBarHtml(fraction, { tooltip: true })}<div class="tooltip-reporting">${Math.floor(fraction * 1000 + 1e-9) / 10}% Expected Vote In</div>${footer}`;
}
function gambiaAreaTooltipHtml(id) {
  const area = gambiaResults?.areas[id];
  if (!area) return "<strong>The Gambia</strong><br>Result unavailable";
  return gambiaUnitTooltipHtml(area.name, "Administrative area — President", area, {
    fraction: area.expectedFraction, left: area.votesLeft, previous: gambiaResults.previous.areas[id],
    footer: `<div class="tooltip-more">${area.reporting} of ${area.constituencies} constituencies reporting</div>`,
  });
}
function gambiaConstituencyStateText(c) {
  if (c.partial) return c.note || "Partial count";
  return c.status === "declared" ? "Declared result" : c.status === "provisional" ? "Provisional result" : "No result declared yet";
}
function gambiaConstituencyTooltipHtml(id) {
  const c = gambiaResults?.constituencies[id];
  if (!c) return "<strong>The Gambia</strong><br>Result unavailable";
  return gambiaUnitTooltipHtml(c.name, `${gambiaResults.areas[c.area].name} — constituency`, c, {
    fraction: c.fraction, left: c.votesLeft, previous: gambiaResults.previous.constituencies[id],
    footer: `<div class="tooltip-more">${escapeHtmlAttr(gambiaConstituencyStateText(c))}</div>`,
  });
}

// The right sidebar, nationally: the candidates (ballot order until there is a count), the call, the count progress and the polls.
function renderGambiaSummary() {
  const el = document.getElementById("gambia-candidate-list");
  if (!el || !gambiaResults) return;
  const nat = gambiaResults.national;
  const live = gambiaIsLive();
  const rows = live ? gambiaResultRowsHtml(nat, { winner: gambiaWinner() }) : gambiaBallotRowsHtml();
  el.innerHTML = `<h3>Nationwide Results</h3>`
    + (live ? callStateBadgeHtml(nat.callCharacterization && nat.callCharacterization.state) : `<p class="hint">${escapeHtmlAttr(gambiaStatusText())}</p>`)
    + `<div class="candidate-list-scroll">${rows}</div>${gambiaCountHtml(nat)}`
    + `<p class="hint">${escapeHtmlAttr(gambiaResults.source)}.</p>`
    + `<div id="gambia-polling-block" class="country-polling-block"></div>`;
  loadCountryPollingBlock("gambia-polling-block", "/api/gambia/polling", "/polls/gambia", "Polling Average", (c) => c.color || NO_RESULT_COLOR);
}

// The open area's own result, on the right where the national summary was.
function gambiaAreaHeading(id) {
  return `${gambiaResults.areas[id].name} Results`;
}
function renderGambiaAreaSummary() {
  const el = document.getElementById("gambia-candidate-list");
  const area = gambiaResults?.areas[gambiaAreaId];
  if (!el || !area) return;
  const body = area.reporting
    ? `<div class="candidate-list-scroll">${gambiaResultRowsHtml(area)}</div>${gambiaCountHtml(area)}`
    : `<p class="hint">${escapeHtmlAttr(gambiaPollsClosed() ? "No results declared in this area yet." : gambiaStatusText())}</p>`
      + `<div class="candidate-list-scroll">${gambiaBallotRowsHtml()}${gambiaPreviousHtml(gambiaResults.previous.areas[gambiaAreaId])}</div>${gambiaCountHtml(area)}`;
  el.innerHTML = `<h3>${escapeHtmlAttr(gambiaAreaHeading(gambiaAreaId))}</h3><div class="gambia-office">President · ${area.registered.toLocaleString("en-US")} registered voters</div>${body}`;
}

// One clicked constituency, in the left card.
function showGambiaConstituencyDetail(id) {
  const el = document.getElementById("gambia-region-detail");
  const c = gambiaResults?.constituencies[id];
  if (!el || !c) return;
  gambiaSelected = id;
  const centres = c.pollingCentres ? ` · ${c.pollingCentres} polling centre${c.pollingCentres === 1 ? "" : "s"}` : "";
  const body = c.votes
    ? `<div class="candidate-list-scroll">${gambiaResultRowsHtml(c)}</div>${expectedVoteInHtml(c.fraction, c.votesLeft)}<div class="gambia-office">${escapeHtmlAttr(gambiaConstituencyStateText(c))}</div>`
    : `<p class="hint">${escapeHtmlAttr(gambiaPollsClosed() ? "No results declared here yet." : gambiaStatusText())}</p>`
      + `<div class="candidate-list-scroll">${gambiaPreviousHtml(gambiaResults.previous.constituencies[id])}</div>`;
  el.innerHTML = `<h4>${escapeHtmlAttr(c.name)}</h4><div class="gambia-office">${c.registered.toLocaleString("en-US")} registered voters${centres}</div>${body}`;
}
// Multiselect: the candidates' votes added up over the chosen areas (nationally) or constituencies (inside an area).
function gambiaMultiselectHtml(selected) {
  const totals = {};
  selected.forEach((f) => Object.entries(f.properties.votes || {}).forEach(([id, votes]) => { totals[id] = (totals[id] || 0) + votes; }));
  const unit = { votes: totals, total: Object.values(totals).reduce((a, b) => a + b, 0) };
  const noun = countyNoun(null, { plural: selected.length !== 1 });
  const title = `Combined Results — ${selected.length} ${noun}`;
  const rows = unit.total ? gambiaResultRowsHtml(unit) : `<p class="hint">No results declared in the selection yet.</p>`;
  return `<div class="multiselect-results-card"><h4>${title}</h4><div class="candidate-list-scroll">${rows}</div></div>`;
}

function gambiaPaths(layer, features, cls, fill, tooltipHtml, onClick) {
  const paths = layer.selectChildren("path").data(features, (d) => d.id);
  paths.enter().append("path").attr("class", cls).merge(paths)
    .interrupt()
    .attr("opacity", 1)
    .attr("fill", (d) => fill(d.id))
    .on("mousemove", (event, d) => {
      hoveredCountyFips = d.id;
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = tooltipHtml(d.id);
    })
    .on("mouseleave", () => { hoveredCountyFips = null; tooltip.style.display = "none"; })
    .on("click", (event, d) => onClick(d.id));
  paths.exit().remove();
  return layer.selectChildren("path");
}
function gambiaFrame() {
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  return { width, height };
}

// A map unit in the shape the shared multiselect reads.
function gambiaAsCountyFeature(feature, unit) {
  return {
    properties: {
      fips: feature.id, name: feature.properties.name, has_results: Boolean(unit?.total), votes: unit?.total ? unit.votes : null,
      candidates: gambiaRanked(unit).map((e) => ({ name: e.candidate.name, party: e.candidate.partyShort, votes: e.votes, photo_url: e.candidate.photo })),
    },
  };
}
function selectGambiaArea(id) {
  if (countySelectMode === "multi") toggleCountySelection(id);
  else enterGambiaArea(id);
}

function renderGambiaAreas() {
  if (!gambiaAreaShapes || !gambiaResults || mode !== "country" || activeCountryMap !== "gambia") return;
  const { width, height } = gambiaFrame();
  gambiaLayer.style("display", null);
  gambiaLayer.interrupt().attr("transform", null);
  const features = gambiaAreaShapes.features;
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const specs = [bakedRegionSpec(GAMBIA_INSET.label, "gambia-area-path", features.filter((f) => GAMBIA_INSET.areas.includes(f.id)),
    (f) => gambiaUnitColor(gambiaResults.areas[f.id]), (f) => gambiaAreaTooltipHtml(f.id), (f) => enterGambiaArea(f.id))];
  lastCountyFeatures = features.map((f) => gambiaAsCountyFeature(f, gambiaResults.areas[f.id]));
  const insets = bakedInsetLayout(width, height, pad, specs.map((s) => s.aspect));
  const projection = fitClearOfControls(d3.geoMercator(), [[Math.max(pad, GAMBIA_CITY_LABEL_ROOM), pad], [insets.mapRight, height - pad]], gambiaAreaShapes);
  gambiaPaths(gambiaLayer, features, "gambia-area-path", (id) => gambiaUnitColor(gambiaResults.areas[id]), gambiaAreaTooltipHtml, selectGambiaArea)
    .attr("d", d3.geoPath(projection));
  renderBakedInsets(gambiaLayer, insets.boxes, specs);
  applySelectedCountyHighlight();
  renderMultiselectSummary();
  citiesLayer.style("display", null);
  renderCities(GAMBIA_CITIES, projection);
}

function selectGambiaConstituency(id) {
  if (countySelectMode === "multi") toggleCountySelection(id);
  else showGambiaConstituencyDetail(id);
}
// One area's constituencies.
function renderGambiaConstituencies() {
  if (!gambiaConstituencyShapes || !gambiaResults || mode !== "country" || activeCountryMap !== "gambia" || gambiaView !== "area") return;
  const { width, height } = gambiaFrame();
  const features = gambiaConstituencyShapes.features.filter((f) => f.properties.area === gambiaAreaId);
  lastCountyFeatures = features.map((f) => gambiaAsCountyFeature(f, gambiaResults.constituencies[f.id]));
  gambiaConstituencyLayer.style("display", null);
  const pad = Math.min(width, height) * GAMBIA_DETAIL_PADDING_RATIO;
  const projection = fitClearOfControls(d3.geoMercator(), [[pad, pad], [width - pad, height - pad]], { type: "FeatureCollection", features });
  gambiaPaths(gambiaConstituencyLayer, features, "gambia-constituency-path", (id) => gambiaUnitColor(gambiaResults.constituencies[id]), gambiaConstituencyTooltipHtml, selectGambiaConstituency)
    .attr("d", d3.geoPath(projection));
  applySelectedCountyHighlight();
  renderMultiselectSummary();
  const area = gambiaAreaShapes.features.find((f) => f.id === gambiaAreaId);
  citiesLayer.style("display", null);
  renderCities(GAMBIA_CITIES.filter((city) => d3.geoContains(area, [city.lon, city.lat])), projection);
}

function openGambiaArea(id) {
  if (!countryViewCurrent("gambia") || !gambiaResults?.areas[id]) return;
  gambiaView = "area";
  gambiaAreaId = id;
  gambiaSelected = null;
  appLayout.classList.add("gambia-constituency-selected");
  gambiaLayer.interrupt().attr("transform", null).style("display", "none");
  clearBakedInsets(gambiaLayer);
  gambiaConstituencyLayer.selectAll("*").remove();
  setBackButtonLabel("National Map");
  hideCountryResultsPanel();
  tooltip.style.display = "none";
  const detail = document.getElementById("gambia-region-detail");
  if (detail) detail.innerHTML = "";
  showConstituencySummary("gambia", gambiaAreaHeading(id), renderGambiaAreaSummary);
  resetCountySelectMode();
  renderGambiaConstituencies();
  updateShadeKey();
}

// The map zooms into the clicked area before its constituencies appear.
function enterGambiaArea(id) {
  if (mode !== "country" || activeCountryMap !== "gambia" || gambiaView !== "areas") return;
  resetZoom();
  tooltip.style.display = "none";
  const node = gambiaLayer.selectChildren("path").filter((d) => d.id === id).node();
  if (!node) {
    openGambiaArea(id);
    return;
  }
  const { width, height } = dims();
  const bbox = node.getBBox();
  const room = 1 - 2 * GAMBIA_DETAIL_PADDING_RATIO;
  const scale = Math.min(40, Math.min((width * room) / bbox.width, (height * room) / bbox.height));
  const tx = width / 2 - scale * (bbox.x + bbox.width / 2);
  const ty = height / 2 - scale * (bbox.y + bbox.height / 2);
  citiesLayer.style("display", "none");
  gambiaLayer.selectChildren("path").transition().duration(ZOOM_DURATION).attr("opacity", (d) => (d.id === id ? 1 : 0));
  gambiaLayer.selectChildren("g.baked-inset-layer").transition().duration(ZOOM_DURATION).attr("opacity", 0);
  gambiaLayer.transition().duration(ZOOM_DURATION).attr("transform", `translate(${tx},${ty}) scale(${scale})`).on("end", () => openGambiaArea(id));
}

function backToGambiaAreas() {
  clearConstituencySummary("gambia");
  gambiaView = "areas";
  gambiaAreaId = null;
  gambiaSelected = null;
  appLayout.classList.remove("gambia-constituency-selected");
  setBackButtonLabel("World Map");
  hideCountryResultsPanel();
  tooltip.style.display = "none";
  const detail = document.getElementById("gambia-region-detail");
  if (detail) detail.innerHTML = "";
  resetZoom();
  gambiaConstituencyLayer.style("display", "none").selectAll("*").remove();
  resetCountySelectMode();
  repaintGambia();
}

function renderGambiaMap() {
  if (gambiaView === "area") renderGambiaConstituencies();
  else renderGambiaAreas();
}

function repaintGambia() {
  if (mode !== "country" || activeCountryMap !== "gambia" || !gambiaResults) return;
  gambiaShown = JSON.stringify(gambiaResults) + gambiaPollsClosed();
  renderGambiaMap();
  if (gambiaView === "area") {
    renderGambiaAreaSummary();
    if (gambiaSelected && document.getElementById("gambia-region-detail")?.innerHTML.trim()) showGambiaConstituencyDetail(gambiaSelected);
  } else {
    renderGambiaSummary();
  }
  updateShadeKey();
}

function enterGambiaFromWorld() {
  clearConstituencySummary("gambia");
  gambiaView = "areas";
  gambiaAreaId = null;
  gambiaSelected = null;
  prepareCountryMapEntry();
  resetZoom();
  hideCountryResultsPanel();
  tooltip.style.display = "none";
  showingWorld = false;
  worldLayer.style("display", "none");
  worldLakesLayer.style("display", "none");
  worldBordersLayer.style("display", "none");
  if (nationalLegendPanelEl) nationalLegendPanelEl.classList.add("hidden");
  mode = "country";
  activeCountryMap = "gambia";
  gambiaConstituencyLayer.style("display", "none").selectAll("*").remove();
  document.querySelectorAll("#color-mode-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mode === countyColorMode));
  appLayout.classList.add("country-mode", "gambia-mode", "gambia-election-selected");
  setBackButtonLabel("World Map");
  ["gambia-region-detail", "gambia-candidate-list"].forEach((id) => { const el = document.getElementById(id); if (el) el.innerHTML = ""; });
  resetCountySelectMode();
  setWorldNavVisible(false);
  if (pollsNavLinkEl) {
    setPollsNavVisible(true);
    pollsNavLinkEl.href = "/polls?country=GMB";
  }
  if (navDropdownElectionEl) navDropdownElectionEl.classList.add("hidden");
  document.getElementById("gambia-topbar-label")?.classList.remove("hidden");
  document.title = "2026 Presidential Election — The Gambia";
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  Promise.all([fetchGambiaShapes(), fetchGambiaResults(true)])
    .then(() => { if (countryViewCurrent("gambia")) repaintGambia(); })
    .catch(() => showBanner("The Gambia's results are unavailable."));
}

// While the count is coming in, re-read it every half minute and redraw the open view only when something changed.
setInterval(() => {
  if (mode !== "country" || activeCountryMap !== "gambia" || showingWorld || !gambiaAreaShapes) return;
  fetchGambiaResults(true).then(() => {
    if (JSON.stringify(gambiaResults) + gambiaPollsClosed() !== gambiaShown) repaintGambia();
  }).catch(() => {});                                  // a failed refresh leaves the last count on screen
}, 30000);
setTimeout(() => fetchGambiaResults().catch(() => {}), 0);            // the world map's colour and tooltip

registerWorld2026Shell("GMB", {
  get color() { return gambiaWorldColor(); },
  enter: () => enterGambiaFromWorld(),
  tooltipHtml: () => {
    const winner = gambiaCandidate(gambiaWinner());
    const state = winner ? `Winner: ${escapeHtmlAttr(gambiaCandidateLabel(winner))}`
      : gambiaIsLive() ? `Counting: ${gambiaResults.national.reporting} of ${gambiaResults.national.constituencies} constituencies` : "";
    return `<strong>${GAMBIA_FLAG_HTML}The Gambia</strong><br>Presidential Election: December 5, 2026${state ? `<br>${state}` : ""}<br><br>Click for details`;
  },
});

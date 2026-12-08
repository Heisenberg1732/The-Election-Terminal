// Angola: the 2027 general election of the 235-seat National Assembly (ingestion/build_angola_election_results.py: the Comissao Nacional Eleitoral's count once there is one, and its 2022 result).
// One ballot: 130 seats from the whole country's vote (abroad included) and five in each of the 21 provinces; the head of the list with the most votes becomes President.
// Built like Spain's multi-member map: provinces shaded by the leading list (Candidate Strength / Flat / Votes Left), "Leader (ABBR)" rows with seats, a clicked province's result in the left card,
// five seat dots a province (seat_dots.js). The 130 national seats are a table of dots on the map (grey until the count is complete) and the vote abroad is a box on the map, as the other
// parliamentary maps carry theirs. No municipal drill-down: no municipal results have been published to match.
// Loaded BEFORE map_app.js (it registers Angola for 2027 before that script reads the opening link); its functions run later and use map_app.js's layers, helpers and shared election panels.

const ANGOLA_FLAG_HTML = `<img src="/static/images/flags/angola.svg" alt="" class="tooltip-flag-icon">`;
// The capital and the larger cities; positions from each city's English Wikipedia article.
const ANGOLA_CITIES = [
  ["Luanda", -8.82, 13.24, true], ["Benguela", -12.58, 13.4], ["Cabinda", -5.56, 12.19], ["Huambo", -12.77, 15.74], ["Lubango", -14.91, 13.49], ["Kuito", -12.38, 16.94],
  ["Malanje", -9.54, 16.34], ["Lobito", -12.36, 13.53], ["Uíge", -7.62, 15.05], ["Moçâmedes", -15.19, 12.16], ["Luena", -11.79, 19.9],
].map(([name, lat, lon, capital], i) => ({ fips: `AO-CITY-${i}`, name, lat, lon, is_capital: Boolean(capital), cluster_rep: true }));
const ANGOLA_SEAT_COLUMNS = [10, 13, 20, 26];
const ANGOLA_ABROAD = "abroad";

let angolaResults = null;
let angolaShapes = null;
let angolaSelected = null;                 // the province (or "abroad") shown in the left card
let angolaShown = "";                      // what the last repaint drew, so an unchanged refresh leaves the page alone
let angolaPlacement = null;                // where the map was drawn, for the boxes that sit on it

// no-store: this file is rewritten while the count is in progress
function fetchAngolaResults(force = false) {
  if (angolaResults && !force) return Promise.resolve(angolaResults);
  return fetch("/static/data/angola_election_results.json", { cache: "no-store" })
    .then((r) => { if (!r.ok) throw new Error("Angola results unavailable"); return r.json(); })
    .then((data) => (angolaResults = data));
}
function fetchAngolaShapes() {
  if (angolaShapes) return Promise.resolve(angolaShapes);
  return fetchCountryGeometry("angola_provinces.geojson").then((g) => (angolaShapes = g));
}

function angolaParty(id) {
  return [...(angolaResults?.parties || []), ...(angolaResults?.previousParties || [])].find((p) => p.id === id)
    || { id, abbr: id, name: id, leader: null, color: NO_RESULT_COLOR, photo: null };
}
function angolaPartyTitle(p) {
  return `${p.leader || p.name} (${p.abbr})`;
}
// Lists named before the count only once the electoral authority has admitted them (ingestion/ballot_rosters_2027.json).
function angolaBallot() {
  return verifiedBallotData("angola_election_results.json", { parties: angolaResults?.parties || [] }).parties;
}
function angolaBlock(id = null) {
  if (!angolaResults) return null;
  if (!id) return angolaResults.national;
  return id === ANGOLA_ABROAD ? angolaResults.abroad : angolaResults.provinces[id] || null;
}
function angolaHasReturns(block) {
  return Boolean(block && block.votes > 0);
}
function angolaIsFinal() {
  return angolaResults?.meta.status === "FINAL";
}
function angolaPollsClosed() {
  return Boolean(angolaResults?.pollsClose) && Date.now() >= Date.parse(angolaResults.pollsClose);
}
// Times are held with their zone (Luanda is UTC+1) and shown in Eastern Time.
function angolaStatusText() {
  if (!angolaResults.pollsClose) return `No votes cast yet — ${angolaResults.dateNote}`;
  if (angolaPollsClosed()) return "Awaiting the first results. Polls have closed.";
  const close = new Date(angolaResults.pollsClose).toLocaleString("en-US", { timeZone: "America/New_York", month: "short", day: "numeric", hour: "numeric", minute: "2-digit", timeZoneName: "short" });
  return `Awaiting Election Day — polls close ${close}`;
}
function angolaDateText() {
  return angolaResults.electionDate ? formatRaceDate(angolaResults.electionDate) : angolaResults.dateNote;
}
function angolaWorldColor() {
  if (angolaIsFinal()) return PERU_ACCENT_GREEN;
  return angolaHasReturns(angolaResults?.national) || angolaPollsClosed() ? MIXED_STATUS_WORLD_MAP_COLOR : STATUS_COLORS.UPCOMING;
}

// ---------------- the map's colours ----------------
function angolaVotesLeftCap() {
  return Math.max(0, ...Object.values(angolaResults?.provinces || {}).map((b) => (b.cast || 0) + (b.votesLeft || 0)));
}
function angolaBlockColor(block) {
  if (countyColorMode === "VOTES_LEFT") {
    if (!angolaPollsClosed()) return STATUS_COLORS.UPCOMING;
    return block?.votesLeft == null ? votesLeftShade(1) : votesLeftCountShade(block.votesLeft, angolaVotesLeftCap());
  }
  if (!angolaHasReturns(block)) return angolaHasReturns(angolaResults?.national) ? NO_RESULT_COLOR : STATUS_COLORS.UPCOMING;
  const [first, second] = block.parties;
  if (!first?.votes || (second && second.votes === first.votes)) return NO_RESULT_COLOR;
  const color = angolaParty(first.id).color;
  if (countyColorMode === "RAW") return color;
  return marginTintCss(hexToRgb(color), Math.max(0, first.votePct - (second?.votePct || 0)) / 100);
}
// The colours on screen, for the map key: the lists leading a province, or every party before any count.
function angolaKeyParties() {
  if (!angolaResults) return [];
  const leading = new Set(Object.values(angolaResults.provinces).filter(angolaHasReturns).map((b) => b.parties[0].id));
  return leading.size ? [...leading].map(angolaParty) : angolaResults.parties;
}

// ---------------- rows ----------------
function angolaBadge(color, label) {
  return ` <span class="badge badge-winner" style="background:${color};color:${contrastTextColor(hexToRgb(color))}">${label}</span>`;
}
function angolaHighlight(color) {
  const rgb = hexToRgb(color).join(",");
  return ` style="--winner-bg: rgba(${rgb}, 0.15); --winner-border: rgba(${rgb}, 0.55);"`;
}
function angolaSeatsText(seats, exact) {
  return seats == null ? "" : `${exact ? "" : "~"}${parliamentSeatsPhrase(seats)}`;
}
function angolaSeatMap(record) {
  return record ? Object.fromEntries(record.parties.map((p) => [p.id, p.seats])) : null;
}
// The nation's lists: projected seats (app/services/angola_projection.py) with their range while the count is open, the change from 2022, and -- once the call is made -- the largest party.
function angolaNationalRows() {
  const block = angolaResults.national, projected = block.seatProjection;
  const previous = angolaSeatMap(angolaResults.previous.national);
  const rows = [...block.parties];
  const seatsOf = (r) => projected?.lists?.[r.id]?.seats ?? r.seats;
  rows.sort((a, b) => seatsOf(b) - seatsOf(a) || b.votes - a.votes);
  const called = block.projection?.state === "PROJECTED" ? block.projection.candidate : null;
  return rows.map((row) => {
    const outlook = projected?.lists?.[row.id], seats = seatsOf(row), p = angolaParty(row.id);
    const exact = angolaIsFinal() || Boolean(projected?.final);
    const range = outlook && !exact && outlook.low !== outlook.high ? ` (${outlook.low}–${outlook.high})` : "";
    const largest = called === row.id ? `${angolaBadge(p.color, "LARGEST PARTY")}${governmentTypeBadgeHtml(seatGovernmentKind(outlook, projected), p.color)}` : "";
    return parliamentPartyRowHtml({
      color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(angolaPartyTitle(p)) + largest,
      votes: row.votes, pct: row.votePct, seatsText: angolaSeatsText(seats, exact) + range,
      changeHtml: seats || previous[row.id] ? parliamentChangeSinceLast(seats, previous[row.id]) : "", share: seats / angolaResults.seats.total,
      rowClass: largest ? " winner" : "", rowStyle: largest ? angolaHighlight(p.color) : "",
    });
  }).join("");
}
// One province's lists: every list holding one of its five seats is a WINNER; the change from 2022 only where the province's borders are the same. Abroad elects nobody of its own.
function angolaPlaceRows(id) {
  const block = angolaBlock(id), abroad = id === ANGOLA_ABROAD;
  const previous = abroad ? null : angolaSeatMap(angolaResults.previous.provinces[id]);
  return block.parties.map((row) => {
    const p = angolaParty(row.id), won = !abroad && row.seats > 0;
    return parliamentPartyRowHtml({
      color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(angolaPartyTitle(p)) + (won ? angolaBadge(p.color, "WINNER") : ""),
      votes: row.votes, pct: row.votePct, seatsText: abroad ? "" : angolaSeatsText(row.seats, block.pctCounted >= 100),
      changeHtml: previous && (row.seats || previous[row.id]) ? parliamentChangeSinceLast(row.seats, previous[row.id]) : "",
      share: row.votePct == null ? null : row.votePct / 100, rowClass: won ? " winner" : "", rowStyle: won ? angolaHighlight(p.color) : "",
    });
  }).join("");
}
// The 2022 result of a place, shown while it has none of its own. A province drawn from a larger 2022 one carries that former province's result, and says so.
function angolaPreviousHtml(id) {
  const previous = angolaResults.previous;
  const former = previous.formerProvinces[id];
  const record = id === ANGOLA_ABROAD ? previous.abroad : previous.provinces[id] || former;
  if (!record) return "";
  const seats = id !== ANGOLA_ABROAD;
  const rows = record.parties.filter((r) => r.votes > 0).map((r) => {
    const p = angolaParty(r.id);
    return parliamentPartyRowHtml({
      color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(angolaPartyTitle(p)), votes: r.votes, pct: r.votePct,
      seatsText: seats ? parliamentSeatsPhrase(r.seats) : "", share: r.votePct / 100,
    });
  }).join("");
  const where = former ? ` for the larger ${former.formerName} province, before it was divided` : "";
  return `<div class="angola-previous"><div class="angola-office">${escapeHtmlAttr(previous.label)} result${escapeHtmlAttr(where)}</div>${rows}</div>`;
}
// Before the count: the admitted lists only, with no numbers.
function angolaBallotRowsHtml() {
  return angolaBallot().map((row) => {
    const p = angolaParty(row.id);
    return countryPartyRowHtml({
      color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(angolaPartyTitle(p)),
      note: p.leader ? escapeHtmlAttr(p.name) : "", noteClass: " party-full-name",
    });
  }).join("");
}
function angolaProgressHtml(block) {
  return block?.pctCounted == null ? "" : expectedVoteInHtml(block.pctCounted / 100, block.votesLeft);
}

// ---------------- tooltips and cards ----------------
function angolaTooltipProgressHtml(block) {
  if (block?.pctCounted == null) return "";
  const pct = block.pctCounted;
  const text = pct >= 100 ? "100" : (Math.floor(pct * 10) / 10).toFixed(1);
  return (block.votesLeft == null ? "" : `<div class="tooltip-votes-left">~${block.votesLeft.toLocaleString("en-US")} votes left</div>`)
    + `${reportingBarHtml(pct / 100, { tooltip: true })}<div class="tooltip-reporting">${text}% Expected Vote In</div>`;
}
function angolaPlaceName(id) {
  return id === ANGOLA_ABROAD ? "Abroad (consulates)" : angolaResults?.provinces[id]?.name || "Angola";
}
function angolaSeatNote(id) {
  return id === ANGOLA_ABROAD ? `No seats of its own: counts toward the ${angolaResults.seats.national} national seats` : `${angolaResults.seats.perProvince} seats`;
}
function angolaTooltipHtml(id) {
  const block = angolaBlock(id);
  if (!block) return "<strong>Angola</strong><br>Result unavailable";
  const head = `<strong>${escapeHtmlAttr(angolaPlaceName(id))}</strong><div class="tooltip-more">${escapeHtmlAttr(angolaSeatNote(id))}</div>`;
  if (!angolaHasReturns(block)) return `${head}<div class="tooltip-candidate">${angolaPollsClosed() ? "No results are in" : "No votes cast yet"}</div>`;
  const rows = block.parties.slice(0, 3).map((r) => {
    const p = angolaParty(r.id), won = id !== ANGOLA_ABROAD && r.seats > 0;
    const seats = id === ANGOLA_ABROAD ? "" : ` · ${angolaSeatsText(r.seats, block.pctCounted >= 100)}`;
    return `<div class="tooltip-candidate">${partyColorPhotoHtml(p.photo, p.color)}${escapeHtmlAttr(angolaPartyTitle(p))}${won ? angolaBadge(p.color, "WINNER") : ""}: ${r.votes.toLocaleString("en-US")} - ${r.votePct.toFixed(2)}%${seats}</div>`;
  }).join("");
  const rest = block.parties.length - 3;
  return `${head}${rows}${rest > 0 ? `<div class="tooltip-more">+${rest} more list(s)</div>` : ""}${angolaTooltipProgressHtml(block)}`;
}
function angolaShowTooltip(event, id) {
  tooltip.style.display = "block";
  tooltip.style.left = `${event.pageX + 12}px`;
  tooltip.style.top = `${event.pageY + 12}px`;
  tooltip.innerHTML = angolaTooltipHtml(id);
}
// One province, or the vote abroad, in the left card.
function renderAngolaDetail(id) {
  const el = document.getElementById("angola-province-detail");
  const block = angolaBlock(id);
  if (!el || !block) return false;
  angolaSelected = id;
  const body = angolaHasReturns(block)
    ? `<div class="candidate-list-scroll">${angolaPlaceRows(id)}</div>${angolaProgressHtml(block)}`
    : `<p class="hint">${escapeHtmlAttr(angolaStatusText())}</p><div class="candidate-list-scroll">${angolaPreviousHtml(id)}</div>`;
  el.innerHTML = `<h4>${escapeHtmlAttr(angolaPlaceName(id))}</h4><div class="angola-office">${escapeHtmlAttr(angolaSeatNote(id))}</div>${body}`;
  return true;
}
function selectAngolaPlace(id) {
  selectParliamentaryLeaf("angola", id, () => angolaResults, () => renderAngolaDetail(id));
}

// The right sidebar: the nation's lists, the call, the count progress.
function renderAngolaSummary() {
  const el = document.getElementById("angola-candidate-list");
  if (!el || !angolaResults) return;
  const block = angolaResults.national, seats = angolaResults.seats;
  const facts = `<div class="angola-office">${seats.total} seats · ${seats.majority} for a majority · the head of the list with the most votes becomes President</div>`;
  if (angolaHasReturns(block)) {
    el.innerHTML = `<h3>Nationwide Results</h3>${callStateBadgeHtml(block.callCharacterization?.state)}${facts}`
      + `<div class="candidate-list-scroll">${angolaNationalRows()}</div>${angolaProgressHtml(block)}`;
    return;
  }
  const rows = angolaBallotRowsHtml();
  el.innerHTML = `<h3>Nationwide Results</h3>${facts}`
    + (rows ? `<p class="hint">${escapeHtmlAttr(angolaStatusText())}</p><div class="candidate-list-scroll">${rows}</div>` : `<p class="hint">Official ballot not confirmed.</p>`)
    + countedBarHtml(0, `No votes counted yet — Election Day: ${escapeHtmlAttr(angolaDateText())}`);
}

// ---------------- the boxes on the map ----------------
// The 130 national seats: grey until the count is complete.
function renderAngolaSeatTable() {
  const grid = document.getElementById("angola-national-seats-grid");
  const legend = document.getElementById("angola-national-seats-legend");
  if (!grid || !legend || !angolaResults) return;
  const total = angolaResults.seats.national;
  const awarded = angolaIsFinal() ? angolaResults.national.parties.filter((p) => p.nationalSeats > 0).sort((a, b) => b.nationalSeats - a.nationalSeats) : [];
  const dots = awarded.flatMap((p) => Array(p.nationalSeats).fill(angolaParty(p.id)));
  grid.innerHTML = "";
  for (let i = 0; i < total; i += 1) {
    const dot = document.createElement("div");
    dot.className = "national-seat-dot";
    dot.style.background = dots[i] ? dots[i].color : NO_RESULT_COLOR;
    dot.title = dots[i] ? angolaPartyTitle(dots[i]) : "National seat not yet awarded";
    grid.appendChild(dot);
  }
  legend.innerHTML = nationalSeatLegendHtml(awarded.map((p) => {
    const party = angolaParty(p.id);
    return { color: party.color, label: `${escapeHtmlAttr(party.abbr)} (${p.nationalSeats})`, count: p.nationalSeats };
  }));
}
function renderAngolaAbroad() {
  const node = document.getElementById("angola-abroad-svg");
  if (!node) return Promise.resolve();
  return fetchWorldGeojson().then((world) => {
    const width = 150, height = 78;
    const land = { type: "FeatureCollection", features: world.features.filter((f) => f.id !== "ATA") };
    const path = d3.geoPath(d3.geoEquirectangular().fitExtent([[2, 2], [width - 2, height - 2]], land));
    const fill = angolaBlockColor(angolaResults.abroad);
    const paths = d3.select(node).attr("viewBox", `0 0 ${width} ${height}`).selectAll("path").data(land.features);
    paths.enter().append("path").merge(paths).attr("d", path).attr("fill", fill).attr("stroke", "rgba(0,0,0,0.35)").attr("stroke-width", 0.3);
  });
}
function placeAngolaBoxes() {
  if (!angolaPlacement || !countryViewCurrent("angola")) return;
  const { projection, features, width, height } = angolaPlacement;
  placeSeatsPanelBestFit("angola-national-seats-panel", "angola-national-seats-grid", angolaPlacement, ANGOLA_SEAT_COLUMNS);
  placeWidgetClearOfCountry("angola-abroad-panel", projection, features, width, height, ["angola-national-seats-panel"]);
}

// ---------------- drawing ----------------
function renderAngolaMap() {
  if (!angolaShapes || !angolaResults || !countryViewCurrent("angola")) return;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  angolaLayer.style("display", null);
  angolaLayer.interrupt().attr("transform", null);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitClearOfControls(d3.geoMercator(), [[pad, pad], [width - pad, height - pad]], angolaShapes);
  const paths = angolaLayer.selectChildren("path").data(angolaShapes.features, (d) => d.id);
  paths.enter().append("path").attr("class", "angola-province-path").merge(paths)
    .interrupt()
    .attr("d", d3.geoPath(projection))
    .attr("opacity", 1)
    .attr("fill", (d) => angolaBlockColor(angolaBlock(d.id)))
    .on("mousemove", (event, d) => angolaShowTooltip(event, d.id))
    .on("mouseleave", () => { tooltip.style.display = "none"; })
    .on("click", (event, d) => selectAngolaPlace(d.id));
  paths.exit().remove();
  citiesLayer.style("display", null);
  renderCities(ANGOLA_CITIES, projection);
  angolaPlacement = { projection, features: angolaShapes.features, width, height };
  renderAngolaSeatTable();
  renderAngolaAbroad().then(() => requestAnimationFrame(() => setTimeout(placeAngolaBoxes, 0)));
}

function repaintAngola() {
  if (!angolaResults || !countryViewCurrent("angola")) return;
  angolaShown = JSON.stringify(angolaResults) + angolaPollsClosed();
  renderAngolaMap();
  renderAngolaSummary();
  if (angolaSelected) refreshParliamentaryLeaf("angola");
  updateShadeKey();
}

function enterAngolaFromWorld() {
  if (!worldCountryEntryAllowed("AGO")) return;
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
  activeCountryMap = "angola";
  angolaSelected = null;
  angolaPlacement = null;
  document.querySelectorAll("#color-mode-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mode === countyColorMode));
  appLayout.classList.add("country-mode", "angola-mode", "angola-election-selected");
  setBackButtonLabel("World Map");
  ["angola-province-detail", "angola-candidate-list"].forEach((id) => { const el = document.getElementById(id); if (el) el.innerHTML = ""; });
  resetCountySelectMode();
  setWorldNavVisible(false);
  setPollsNavVisible(false);                  // no usable voting-intention poll is published
  if (navDropdownElectionEl) navDropdownElectionEl.classList.add("hidden");
  document.getElementById("angola-topbar-label")?.classList.remove("hidden");
  document.title = "2027 General Election — Angola";
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  Promise.all([fetchAngolaShapes(), fetchAngolaResults(true)])
    .then(() => { if (countryViewCurrent("angola")) repaintAngola(); })
    .catch(() => showBanner("Angola's election data is unavailable."));
}

document.getElementById("angola-abroad-box")?.addEventListener("mousemove", (event) => { if (angolaResults) angolaShowTooltip(event, ANGOLA_ABROAD); });
document.getElementById("angola-abroad-box")?.addEventListener("mouseleave", () => { tooltip.style.display = "none"; });
document.getElementById("angola-abroad-box")?.addEventListener("click", () => selectAngolaPlace(ANGOLA_ABROAD));
// While a count is coming in, re-read it every half minute and redraw only when something changed.
setInterval(() => {
  if (!angolaShapes || !countryViewCurrent("angola") || document.hidden) return;
  fetchAngolaResults(true).then(() => {
    if (JSON.stringify(angolaResults) + angolaPollsClosed() !== angolaShown) repaintAngola();
  }).catch(() => {});                                  // a failed refresh leaves the last count on screen
}, 30000);

registerWorldYearCountry(2027, "AGO", {
  get color() { return angolaWorldColor(); },
  enter: () => enterAngolaFromWorld(),
  tooltipHtml: () => {
    const when = angolaResults ? angolaDateText() : "due August 2027";
    const state = angolaIsFinal() ? "<br>Final results" : angolaHasReturns(angolaResults?.national) ? "<br>Counting" : "";
    return `<strong>${ANGOLA_FLAG_HTML}Angola</strong><div class="tooltip-more">General Election — ${escapeHtmlAttr(when)}${state}</div>`;
  },
});
// The world map's colour and tooltip: repaint it if the file arrives after the map was drawn.
fetchAngolaResults().then(() => {
  if (typeof worldYear === "number" && worldYear === 2027 && showingWorld) {
    worldLayer.selectAll("path.country-path").filter((d) => d.id === "AGO").attr("fill", angolaWorldColor());
  }
}).catch(() => {});

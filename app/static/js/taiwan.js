// Taiwan: the 28 November 2026 local elections -- the 22 mayor and county magistrate races, one per county/city (ingestion/build_taiwan_local_results.py: the Central Election Commission's
// polling-station sheets; build_taiwan_boundaries.py: the Interior Ministry's county and township boundaries). The map shades each county by who won it (Party Strength / Flat / Votes Left),
// a hover shows the three leading candidates and the count, and the right sidebar reads like a parliamentary result -- each party's leader, the mayoralties it won and the change from 2022.
// Clicking a county works like a Swedish constituency: its townships and city districts open (map or Tree Map), the county's own candidates take the right sidebar, and a clicked township's
// results go to the left card. Kinmen and Lienchiang (Matsu), off the Chinese coast, are drawn in inset boxes on the national map.
// Loaded after map_app.js, whose layers, helpers and shared election panels it uses.

const TAIWAN_FLAG_HTML = `<img src="/static/images/flags/taiwan.svg" alt="" class="tooltip-flag-icon">`;
const TAIWAN_INSET_COUNTIES = [{ code: "09020", label: "Kinmen" }, { code: "09007", label: "Lienchiang (Matsu)" }];
let taiwanResults = null;
let taiwanGeojson = null;
let taiwanTownships = null;
let taiwanTownshipShapes = null;
let taiwanView = "counties";                // "counties" (the national map) | "county" (one county's townships and districts)
let taiwanCountyCode = null;
let taiwanTownshipSelected = null;
const TAIWAN_DETAIL_PADDING_RATIO = 0.08;
// Townships far from the rest of their county, drawn in an inset box so the county itself keeps its size (Wuqiu lies 130 km from the other Kinmen islands).
const TAIWAN_INSET_TOWNSHIPS = { "09020060": "Wuqiu" };

function fetchTaiwanData() {
  if (taiwanResults && taiwanGeojson) return Promise.resolve(true);
  const read = (file) => fetch(staticDataUrl(file)).then((r) => { if (!r.ok) throw new Error(`${file} unavailable`); return r.json(); });
  return Promise.all([read("taiwan_local_results.json"), read("taiwan_counties.geojson")]).then(([results, geojson]) => {
    taiwanResults = results;
    taiwanGeojson = geojson;
    return true;
  });
}

function fetchTaiwanTownships() {
  if (taiwanTownships && taiwanTownshipShapes) return Promise.resolve(true);
  const read = (file) => fetch(staticDataUrl(file)).then((r) => { if (!r.ok) throw new Error(`${file} unavailable`); return r.json(); });
  return Promise.all([read("taiwan_township_results.json"), read("taiwan_townships.geojson")]).then(([results, geojson]) => {
    taiwanTownships = results;
    taiwanTownshipShapes = geojson;
    return true;
  });
}

function taiwanCounty(code) {
  return taiwanResults?.counties?.[code] || null;
}
function taiwanParty(code) {
  return taiwanResults?.parties?.find((p) => p.code === code) || null;
}
// Cities elect a mayor, counties a magistrate.
function taiwanOfficeName(county) {
  return county.name.endsWith("County") ? "County Magistrate" : "Mayor";
}
function taiwanTownshipRows(code = taiwanCountyCode) {
  return taiwanTownships?.counties?.[code] || [];
}
function taiwanTownship(id) {
  return taiwanTownshipRows().find((t) => t.id === id) || null;
}
// A county is divided into townships (and county-run cities); a city into districts.
function taiwanSubdivisionNoun() {
  return taiwanCounty(taiwanCountyCode)?.name.endsWith("County") ? { singular: "township", plural: "townships" } : { singular: "district", plural: "districts" };
}
function taiwanVotesLeftCap() {
  const units = taiwanView === "county" ? taiwanTownshipRows() : Object.values(taiwanResults?.counties || {});
  return Math.max(0, ...units.map((u) => (u.votes || 0) + (u.votesLeft || 0)));
}
// The colours on screen, for the map key: the parties that won a county, or the parties leading in the open county's townships.
function taiwanKeyParties() {
  const parties = taiwanResults?.parties || [];
  if (taiwanView !== "county") return parties.filter((p) => p.seats > 0);
  const leading = new Set(taiwanTownshipRows().map((t) => t.candidates[0]?.party));
  return parties.filter((p) => leading.has(p.code));
}
function taiwanUnitColor(unit) {
  if (!unit) return NO_RESULT_COLOR;
  if (countyColorMode === "VOTES_LEFT") return unit.votesLeft == null ? NO_RESULT_COLOR : votesLeftCountShade(unit.votesLeft, taiwanVotesLeftCap());
  const [first, second] = unit.candidates;
  if (!first || !first.votes) return NO_RESULT_COLOR;
  if (countyColorMode === "RAW") return first.color;
  return marginTintCss(hexToRgb(first.color), Math.max(0, first.votePct - (second?.votePct || 0)) / 100);
}
function taiwanCountyColor(code) {
  return taiwanUnitColor(taiwanCounty(code));
}

function taiwanWinnerBadge(color) {
  return ` <span class="badge badge-winner" style="background:${color};color:${contrastTextColor(hexToRgb(color))}">WINNER</span>`;
}
function taiwanCandidateTitle(candidate) {
  return `${candidate.name} (${candidate.party})`;
}
function taiwanUnitTooltipHtml(unit, office) {
  const rows = unit.candidates.slice(0, 3).map((c) =>
    `<div class="tooltip-candidate">${partyColorPhotoHtml(null, c.color)}${escapeHtmlAttr(taiwanCandidateTitle(c))}${c.winner ? taiwanWinnerBadge(c.color) : ""}: ${c.votes.toLocaleString("en-US")} - ${c.votePct.toFixed(2)}%</div>`).join("");
  const rest = unit.candidates.length - 3;
  const pct = unit.pctCounted;
  return `<strong>${escapeHtmlAttr(unit.name)}</strong><div class="tooltip-more">${escapeHtmlAttr(office)}</div>${rows}${rest > 0 ? `<div class="tooltip-more">+${rest} more</div>` : ""}`
    + (unit.votesLeft == null ? "" : `<div class="tooltip-votes-left">~${unit.votesLeft.toLocaleString("en-US")} votes left</div>`)
    + `${reportingBarHtml(pct / 100, { tooltip: true })}<div class="tooltip-reporting">${pct}% Expected Vote In</div>`;
}
function taiwanTooltipHtml(code) {
  const county = taiwanCounty(code);
  return county ? taiwanUnitTooltipHtml(county, taiwanOfficeName(county)) : "<strong>Taiwan</strong><br>Result unavailable";
}
// A township does not elect the mayor on its own, so no candidate "wins" it: the same three leading candidates, without a winner label.
function taiwanTownshipTooltipHtml(id) {
  const township = taiwanTownship(id);
  const county = taiwanCounty(taiwanCountyCode);
  return township ? taiwanUnitTooltipHtml(township, `${county.name} — ${taiwanOfficeName(county)} vote`) : "<strong>Taiwan</strong><br>Result unavailable";
}

// The open county's own result, on the right where the national summary was: every candidate; the winner's party shows the mayoralty it holds there and the change from 2022, and the party
// that held it before and lost it shows the loss.
function taiwanCountyHeading(county) {
  return `${county.name} Results`;
}
function renderTaiwanCountySummary() {
  const el = document.getElementById("taiwan-candidate-list");
  const county = taiwanCounty(taiwanCountyCode);
  if (!el || !county) return;
  const winner = county.candidates.find((c) => c.winner);
  const loser = county.previousWinnerParty !== winner?.party && county.previousWinnerParty !== "IND" ? county.candidates.find((c) => c.party === county.previousWinnerParty) : null;
  const rows = county.candidates.map((c) => {
    const rgb = hexToRgb(c.color);
    const held = c.party === county.previousWinnerParty && (c.winner || c === loser);
    const seats = c.winner || c === loser;
    return parliamentPartyRowHtml({
      color: c.color, photoHtml: partyColorPhotoHtml(null, c.color), label: escapeHtmlAttr(taiwanCandidateTitle(c)) + (c.winner ? taiwanWinnerBadge(c.color) : ""),
      votes: c.votes, pct: c.votePct, seatsText: seats ? parliamentSeatsPhrase(c.winner ? 1 : 0) : "",
      changeHtml: seats ? parliamentSeatChangeHtml({ seatChange: (c.winner ? 1 : 0) - (held ? 1 : 0) }, "line") : "", share: c.votePct / 100,
      rowClass: c.winner ? " winner" : "", rowStyle: c.winner ? ` style="--winner-bg: rgba(${rgb.join(",")}, 0.15); --winner-border: rgba(${rgb.join(",")}, 0.55);"` : "",
    });
  }).join("");
  const previous = taiwanParty(county.previousWinnerParty);
  el.innerHTML = `<h3>${escapeHtmlAttr(taiwanCountyHeading(county))}</h3><div class="taiwan-office">${taiwanOfficeName(county)} · 2022: ${escapeHtmlAttr(previous ? previous.name : county.previousWinnerParty)}</div>`
    + `<div class="candidate-list-scroll">${rows}</div>${expectedVoteInHtml(county.pctCounted / 100, county.votesLeft)}`;
}

function taiwanPlainRowHtml(c, votes, pct) {
  return parliamentPartyRowHtml({ color: c.color, photoHtml: partyColorPhotoHtml(null, c.color), label: escapeHtmlAttr(taiwanCandidateTitle(c)), votes, pct, share: pct / 100 });
}
// One clicked township or district, in the left card.
function showTaiwanTownshipDetail(id) {
  const el = document.getElementById("taiwan-county-detail");
  const township = taiwanTownship(id);
  if (!el || !township) return;
  taiwanTownshipSelected = id;
  el.innerHTML = `<h4>${escapeHtmlAttr(township.name)}</h4><div class="taiwan-office">${escapeHtmlAttr(taiwanCounty(taiwanCountyCode).name)}</div>`
    + `<div class="candidate-list-scroll">${township.candidates.map((c) => taiwanPlainRowHtml(c, c.votes, c.votePct)).join("")}</div>`
    + expectedVoteInHtml(township.pctCounted / 100, township.votesLeft);
}
// Multiselect: the candidates' votes added up over the chosen townships.
function taiwanMultiselectHtml(selected) {
  const totals = new Map();
  let all = 0;
  selected.forEach((f) => f.properties.candidates.forEach((c) => {
    const entry = totals.get(c.name) || { ...c, votes: 0 };
    entry.votes += c.votes;
    all += c.votes;
    totals.set(c.name, entry);
  }));
  const noun = taiwanSubdivisionNoun();
  const rows = [...totals.values()].sort((a, b) => b.votes - a.votes).map((c) => taiwanPlainRowHtml(c, c.votes, all ? Math.round((10000 * c.votes) / all) / 100 : 0)).join("");
  return `<div class="multiselect-results-card"><h4>Combined Results — ${selected.length} ${selected.length === 1 ? noun.singular : noun.plural}</h4><div class="candidate-list-scroll">${rows}</div></div>`;
}

// The right sidebar, like a parliamentary result: each party's leader, its votes, the mayoralties it won and the change from 2022.
function renderTaiwanSummary() {
  const el = document.getElementById("taiwan-candidate-list");
  if (!el || !taiwanResults) return;
  const largest = parliamentLargestParty(taiwanResults.parties);
  const rows = taiwanResults.parties.map((p) => {
    const rgb = hexToRgb(p.color);
    const label = p.leader ? `${p.leader} (${p.code})` : p.code === "IND" ? "Independents (IND)" : `${p.name} (${p.code})`;
    return parliamentPartyRowHtml({
      color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(label), badge: p === largest ? parliamentLargestBadge(p.color, rgb) : "",
      votes: p.votes, pct: p.votePct, seatsText: parliamentSeatsPhrase(p.seats), changeHtml: parliamentChangeSinceLast(p.seats, p.previousSeats), share: p.votePct / 100,
      rowClass: p === largest ? " winner" : "", rowStyle: p === largest ? ` style="--winner-bg: rgba(${rgb.join(",")}, 0.15); --winner-border: rgba(${rgb.join(",")}, 0.55);"` : "",
    });
  }).join("");
  el.innerHTML = `<h3>Mayors and Magistrates</h3><div class="candidate-list-scroll">${rows}</div>${expectedVoteInHtml(taiwanResults.pctCounted / 100, taiwanResults.votesLeft)}`;
}

function renderTaiwanCounties() {
  if (!taiwanGeojson || mode !== "country" || activeCountryMap !== "taiwan") return;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  taiwanLayer.style("display", null);
  taiwanLayer.interrupt().attr("transform", null);
  const insetCodes = new Set(TAIWAN_INSET_COUNTIES.map((i) => i.code));
  const main = taiwanGeojson.features.filter((f) => !insetCodes.has(f.id));
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const specs = TAIWAN_INSET_COUNTIES.map((inset) => bakedRegionSpec(inset.label, "taiwan-county-path", taiwanGeojson.features.filter((f) => f.id === inset.code),
    (f) => taiwanCountyColor(f.id), (f) => taiwanTooltipHtml(f.id), (f) => enterTaiwanCounty(f.id)));
  const insets = bakedInsetLayout(width, height, pad, specs.map((s) => s.aspect));
  const projection = d3.geoMercator().fitExtent([[pad, pad], [insets.mapRight, height - pad]], { type: "FeatureCollection", features: main });
  const path = d3.geoPath(projection);
  const paths = taiwanLayer.selectChildren("path").data(main, (d) => d.id);
  paths
    .enter()
    .append("path")
    .attr("class", "taiwan-county-path")
    .merge(paths)
    .interrupt()
    .attr("opacity", 1)
    .attr("d", path)
    .attr("fill", (d) => taiwanCountyColor(d.id))
    .on("mousemove", (event, d) => {
      tooltip.style.display = "block";
      tooltip.style.left = `${event.pageX + 12}px`;
      tooltip.style.top = `${event.pageY + 12}px`;
      tooltip.innerHTML = taiwanTooltipHtml(d.id);
    })
    .on("mouseleave", () => { tooltip.style.display = "none"; })
    .on("click", (event, d) => enterTaiwanCounty(d.id));
  paths.exit().remove();
  renderBakedInsets(taiwanLayer, insets.boxes, specs);
}

function selectTaiwanTownship(id) {
  if (countySelectMode === "multi") toggleCountySelection(id);
  else showTaiwanTownshipDetail(id);
}
function showTaiwanTownshipHover(event, id) {
  hoveredCountyFips = id;
  tooltip.style.display = "block";
  tooltip.style.left = `${event.pageX + 12}px`;
  tooltip.style.top = `${event.pageY + 12}px`;
  tooltip.innerHTML = taiwanTownshipTooltipHtml(id);
}

// One county's townships and city districts: shapes, or (Tree Map) tiles sized by the votes cast in each.
function renderTaiwanTownships() {
  if (!taiwanTownshipShapes || mode !== "country" || activeCountryMap !== "taiwan" || taiwanView !== "county") return;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  const features = taiwanTownshipShapes.features.filter((f) => f.properties.county === taiwanCountyCode);
  lastCountyFeatures = features.map((f) => {
    const township = taiwanTownship(f.id);
    return { properties: { fips: f.id, name: f.properties.name, has_results: !!township, candidates: township ? township.candidates : [] } };
  });
  if (mapType === "TREE") {
    taiwanTownshipLayer.style("display", "none");
    renderGenericTreeMap(taiwanTownshipRows().map((t) => ({
      id: t.id, name: t.name, weight: t.votes, fillColor: taiwanUnitColor(t), tooltipHtml: taiwanTownshipTooltipHtml(t.id), onClick: () => selectTaiwanTownship(t.id),
    })), width, height, "");                    // no sizing caption, as on Latvia's: it would sit under the drawing tools
    populationTileLayer.selectAll("g.population-tile")
      .on("mouseenter.taiwan", (event, d) => { hoveredCountyFips = d.data.id; })
      .on("mouseleave.taiwan", () => { hoveredCountyFips = null; });
  } else {
    clearPopulationTileMap();
    populationTileLayer.style("display", "none");
    taiwanTownshipLayer.style("display", null);
    const pad = Math.min(width, height) * TAIWAN_DETAIL_PADDING_RATIO;
    const main = features.filter((f) => !TAIWAN_INSET_TOWNSHIPS[f.id]);
    const specs = features.filter((f) => TAIWAN_INSET_TOWNSHIPS[f.id]).map((feature) => bakedRegionSpec(TAIWAN_INSET_TOWNSHIPS[feature.id], "taiwan-township-path", [feature],
      (f) => taiwanUnitColor(taiwanTownship(f.id)), (f) => taiwanTownshipTooltipHtml(f.id), (f) => showTaiwanTownshipDetail(f.id)));
    const insets = bakedInsetLayout(width, height, pad, specs.map((s) => s.aspect));
    const path = d3.geoPath(d3.geoMercator().fitExtent([[pad, pad], [insets.mapRight, height - pad]], { type: "FeatureCollection", features: main }));
    const paths = taiwanTownshipLayer.selectChildren("path").data(main, (d) => d.id);
    paths
      .enter()
      .append("path")
      .attr("class", "taiwan-township-path")
      .merge(paths)
      .attr("d", path)
      .attr("fill", (d) => taiwanUnitColor(taiwanTownship(d.id)))
      .on("mousemove", (event, d) => showTaiwanTownshipHover(event, d.id))
      .on("mouseleave", () => { hoveredCountyFips = null; tooltip.style.display = "none"; })
      .on("click", (event, d) => selectTaiwanTownship(d.id));
    paths.exit().remove();
    renderBakedInsets(taiwanTownshipLayer, insets.boxes, specs);
  }
  applySelectedCountyHighlight();
  renderMultiselectSummary();
}

function setTaiwanGeographicMapType() {
  mapType = "GEOGRAPHIC";
  document.querySelectorAll("#map-type-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mapType === "GEOGRAPHIC"));
}

function openTaiwanCounty(code) {
  return fetchTaiwanTownships().then(() => {
    if (!countryViewCurrent("taiwan") || !taiwanCounty(code)) return;
    taiwanView = "county";
    taiwanCountyCode = code;
    taiwanTownshipSelected = null;
    appLayout.classList.add("taiwan-constituency-selected");
    setTaiwanGeographicMapType();
    taiwanLayer.interrupt().attr("transform", null).style("display", "none");
    clearBakedInsets(taiwanLayer);
    taiwanTownshipLayer.selectAll("*").remove();
    setBackButtonLabel("National Map");
    hideCountryResultsPanel();
    tooltip.style.display = "none";
    const detail = document.getElementById("taiwan-county-detail");
    if (detail) detail.innerHTML = "";
    showConstituencySummary("taiwan", taiwanCountyHeading(taiwanCounty(code)), renderTaiwanCountySummary);
    resetCountySelectMode();
    renderTaiwanTownships();
    updateShadeKey();
  }).catch(() => {
    renderTaiwanCounties();                 // (puts the faded national map back)
    showBanner("Taiwan's township results are unavailable.");
  });
}

// A county on the main map zooms in before its townships appear; one in an inset box opens at once.
function enterTaiwanCounty(code) {
  if (mode !== "country" || activeCountryMap !== "taiwan" || taiwanView !== "counties") return;
  resetZoom();
  tooltip.style.display = "none";
  const node = taiwanLayer.selectChildren("path").filter((d) => d.id === code).node();
  if (!node) {
    openTaiwanCounty(code);
    return;
  }
  const { width, height } = dims();
  const bbox = node.getBBox();
  const room = 1 - 2 * TAIWAN_DETAIL_PADDING_RATIO;
  const scale = Math.min(10, Math.min((width * room) / bbox.width, (height * room) / bbox.height));
  const tx = width / 2 - scale * (bbox.x + bbox.width / 2);
  const ty = height / 2 - scale * (bbox.y + bbox.height / 2);
  taiwanLayer.selectChildren("path").transition().duration(ZOOM_DURATION).attr("opacity", (d) => (d.id === code ? 1 : 0));
  taiwanLayer.selectChildren("g.baked-inset-layer").transition().duration(ZOOM_DURATION).attr("opacity", 0);
  taiwanLayer.transition().duration(ZOOM_DURATION).attr("transform", `translate(${tx},${ty}) scale(${scale})`).on("end", () => openTaiwanCounty(code));
}

function backToTaiwanCounties() {
  clearConstituencySummary("taiwan");
  taiwanView = "counties";
  taiwanCountyCode = null;
  taiwanTownshipSelected = null;
  appLayout.classList.remove("taiwan-constituency-selected");
  setTaiwanGeographicMapType();
  setBackButtonLabel("World Map");
  hideCountryResultsPanel();
  tooltip.style.display = "none";
  const detail = document.getElementById("taiwan-county-detail");
  if (detail) detail.innerHTML = "";
  resetZoom();
  taiwanTownshipLayer.style("display", "none").selectAll("*").remove();
  clearPopulationTileMap();
  populationTileLayer.style("display", "none");
  resetCountySelectMode();
  repaintTaiwan();
}

function renderTaiwanMap() {
  if (taiwanView === "county") renderTaiwanTownships();
  else renderTaiwanCounties();
}

function repaintTaiwan() {
  if (mode !== "country" || activeCountryMap !== "taiwan") return;
  renderTaiwanMap();
  if (taiwanView === "county") {
    renderTaiwanCountySummary();
    if (taiwanTownshipSelected && document.getElementById("taiwan-county-detail")?.innerHTML.trim()) showTaiwanTownshipDetail(taiwanTownshipSelected);
  } else {
    renderTaiwanSummary();
  }
  updateShadeKey();
}

function enterTaiwanFromWorld() {
  clearConstituencySummary("taiwan");
  taiwanView = "counties";
  taiwanCountyCode = null;
  taiwanTownshipSelected = null;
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
  activeCountryMap = "taiwan";
  setTaiwanGeographicMapType();
  clearPopulationTileMap();
  populationTileLayer.style("display", "none");
  taiwanTownshipLayer.style("display", "none").selectAll("*").remove();
  document.querySelectorAll("#color-mode-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mode === countyColorMode));
  appLayout.classList.add("country-mode", "taiwan-mode", "taiwan-election-selected");
  setBackButtonLabel("World Map");
  const detail = document.getElementById("taiwan-county-detail");
  if (detail) detail.innerHTML = "";
  resetCountySelectMode();
  setWorldNavVisible(false);
  if (pollsNavLinkEl) setPollsNavVisible(false);
  if (navDropdownElectionEl) navDropdownElectionEl.classList.add("hidden");
  const label = document.getElementById("taiwan-topbar-label");
  if (label) label.classList.remove("hidden");
  document.title = "2026 Local Elections — Taiwan";
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  fetchTaiwanData().then(() => {
    repaintTaiwan();
    fetchTaiwanTownships().catch(() => {});             // ready for the first click; a failure is reported then
  }).catch(() => showBanner("Taiwan's results are unavailable."));
}

registerWorld2026Shell("TWN", {
  color: PERU_ACCENT_GREEN,
  enter: () => enterTaiwanFromWorld(),
  tooltipHtml: () => `<strong>${TAIWAN_FLAG_HTML}Taiwan</strong><br>Local Elections: Mayors and County Magistrates<br><br>Election Day: November 28, 2026<br><br>Click for details`,
});

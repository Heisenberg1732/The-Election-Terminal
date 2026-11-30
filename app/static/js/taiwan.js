// Taiwan: the 28 November 2026 local elections -- the 22 mayor and county magistrate races, one per county/city (ingestion/build_taiwan_local_results.py: the Central Election Commission's
// polling-station sheets; build_taiwan_boundaries.py: the Interior Ministry's county boundaries). Laid out like the Spanish election: the map shades each county by who won it (Party
// Strength / Flat / Votes Left), a hover shows the three leading candidates and the count, a click puts every candidate in the left card, and the right sidebar reads like a parliamentary
// result -- each party's leader, the mayoralties it won and the change from 2022. Kinmen and Lienchiang (Matsu), off the Chinese coast, are drawn in inset boxes on the map.
// Loaded after map_app.js, whose layers, helpers and shared election panels it uses.

const TAIWAN_FLAG_HTML = `<img src="/static/images/flags/taiwan.svg" alt="" class="tooltip-flag-icon">`;
const TAIWAN_INSET_COUNTIES = [{ code: "09020", label: "Kinmen" }, { code: "09007", label: "Lienchiang (Matsu)" }];
let taiwanResults = null;
let taiwanGeojson = null;
let taiwanSelected = null;

function fetchTaiwanData() {
  if (taiwanResults && taiwanGeojson) return Promise.resolve(true);
  const read = (file) => fetch(staticDataUrl(file)).then((r) => { if (!r.ok) throw new Error(`${file} unavailable`); return r.json(); });
  return Promise.all([read("taiwan_local_results.json"), read("taiwan_counties.geojson")]).then(([results, geojson]) => {
    taiwanResults = results;
    taiwanGeojson = geojson;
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
function taiwanVotesLeftCap() {
  return Math.max(0, ...Object.values(taiwanResults?.counties || {}).map((c) => (c.votes || 0) + (c.votesLeft || 0)));
}
function taiwanCountyColor(code) {
  const county = taiwanCounty(code);
  if (!county) return NO_RESULT_COLOR;
  if (countyColorMode === "VOTES_LEFT") return county.votesLeft == null ? NO_RESULT_COLOR : votesLeftCountShade(county.votesLeft, taiwanVotesLeftCap());
  const [first, second] = county.candidates;
  if (!first || !first.votes) return NO_RESULT_COLOR;
  if (countyColorMode === "RAW") return first.color;
  return marginTintCss(hexToRgb(first.color), Math.max(0, first.votePct - (second?.votePct || 0)) / 100);
}

function taiwanWinnerBadge(color) {
  return ` <span class="badge badge-winner" style="background:${color};color:${contrastTextColor(hexToRgb(color))}">WINNER</span>`;
}
function taiwanCandidateTitle(candidate) {
  return `${candidate.name} (${candidate.party})`;
}
function taiwanTooltipHtml(code) {
  const county = taiwanCounty(code);
  if (!county) return "<strong>Taiwan</strong><br>Result unavailable";
  const rows = county.candidates.slice(0, 3).map((c) =>
    `<div class="tooltip-candidate">${partyColorPhotoHtml(null, c.color)}${escapeHtmlAttr(taiwanCandidateTitle(c))}${c.winner ? taiwanWinnerBadge(c.color) : ""}: ${c.votes.toLocaleString("en-US")} - ${c.votePct.toFixed(2)}%</div>`).join("");
  const rest = county.candidates.length - 3;
  const pct = county.pctCounted;
  return `<strong>${escapeHtmlAttr(county.name)}</strong><div class="tooltip-more">${taiwanOfficeName(county)}</div>${rows}${rest > 0 ? `<div class="tooltip-more">+${rest} more</div>` : ""}`
    + (county.votesLeft == null ? "" : `<div class="tooltip-votes-left">~${county.votesLeft.toLocaleString("en-US")} votes left</div>`)
    + `${reportingBarHtml(pct / 100, { tooltip: true })}<div class="tooltip-reporting">${pct}% Expected Vote In</div>`;
}

// Every candidate in one county. The winner's party shows the mayoralty it holds there and the change from 2022; the party that held it before and lost it shows the loss.
function showTaiwanCountyDetail(code) {
  const el = document.getElementById("taiwan-county-detail");
  const county = taiwanCounty(code);
  if (!el || !county) return false;
  taiwanSelected = code;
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
  el.innerHTML = `<h4>${escapeHtmlAttr(county.name)}</h4><div class="taiwan-office">${taiwanOfficeName(county)} · 2022: ${escapeHtmlAttr(previous ? previous.name : county.previousWinnerParty)}</div>`
    + `<div class="candidate-list-scroll">${rows}</div>${expectedVoteInHtml(county.pctCounted / 100, county.votesLeft)}`;
  return true;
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

function enterTaiwanCounty(code) {
  return selectParliamentaryLeaf("taiwan", code, () => code, (id) => showTaiwanCountyDetail(id));
}

function repaintTaiwan() {
  if (mode !== "country" || activeCountryMap !== "taiwan") return;
  renderTaiwanCounties();
  renderTaiwanSummary();
  if (taiwanSelected && appLayout.classList.contains("parliamentary-detail-selected")) showTaiwanCountyDetail(taiwanSelected);
  updateShadeKey();
}

function enterTaiwanFromWorld() {
  taiwanSelected = null;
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
  mapType = "GEOGRAPHIC";
  clearPopulationTileMap();
  populationTileLayer.style("display", "none");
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
  fetchTaiwanData().then(repaintTaiwan).catch(() => showBanner("Taiwan's results are unavailable."));
}

registerWorld2026Shell("TWN", {
  color: PERU_ACCENT_GREEN,
  enter: () => enterTaiwanFromWorld(),
  tooltipHtml: () => `<strong>${TAIWAN_FLAG_HTML}Taiwan</strong><br>Local Elections: Mayors and County Magistrates<br><br>Election Day: November 28, 2026<br><br>Click for details`,
});

// Nigeria: the elections of 16 January 2027 -- President, the 109-seat Senate and the 360-seat House of Representatives (nigeria_candidates.json: INEC's final lists;
// nigeria_election_results.json: the official declarations, ingestion/build_nigeria_results.py). Three buttons on one map.
// President is built like Brazil's map: the states and the Federal Capital Territory shaded by who leads (Candidate Strength / Flat / Votes Left), the whole ballot on the right,
// a clicked state's in the left card, single and multiple selection. Senate and House are built like New Zealand's: one map of single-member districts, the parties on the right
// as "Chairman (ABBR)", a clicked district's candidates in the left card. Five local government areas elect two House members each; their shape opens both seats.
// Loaded BEFORE map_app.js (it registers Nigeria for 2027 before that script reads the opening link); its functions run later and use map_app.js's layers and helpers.

const NIGERIA_FLAG_HTML = `<img src="/static/images/flags/nigeria.svg" alt="" class="tooltip-flag-icon">`;
// The capital and the ten largest cities; positions from each city's English Wikipedia article.
const NIGERIA_CITIES = [
  ["Abuja", 9.0667, 7.4833, true], ["Lagos", 6.455, 3.3841], ["Kano", 12.0, 8.5167], ["Ibadan", 7.3964, 3.9167], ["Benin City", 6.3333, 5.6222], ["Port Harcourt", 4.8156, 7.0498],
  ["Kaduna", 10.5231, 7.4403], ["Maiduguri", 11.8333, 13.15], ["Zaria", 11.0667, 7.7], ["Aba", 5.1167, 7.3667], ["Jos", 9.9333, 8.8833],
].map(([name, lat, lon, capital], i) => ({ fips: `NG-CITY-${i}`, name, lat, lon, is_capital: Boolean(capital), cluster_rep: true }));
const NIGERIA_OFFICES = { PRESIDENT: { shapes: "states" }, SENATE: { shapes: "senate", chamber: "senate" }, HOUSE: { shapes: "house", chamber: "house" } };

let nigeriaOffice = "PRESIDENT";
let nigeriaCandidates = null;
let nigeriaResults = null;
const nigeriaShapeCache = {};
let nigeriaSelected = null;                // the state or district shown in the left card
let nigeriaShown = "";                     // what the last repaint drew, so an unchanged refresh leaves the page alone

function fetchNigeriaCandidates() {
  if (nigeriaCandidates) return Promise.resolve(nigeriaCandidates);
  return fetch("/static/data/nigeria_candidates.json", { cache: "no-cache" })
    .then((r) => { if (!r.ok) throw new Error("Nigeria candidates unavailable"); return r.json(); })
    .then((data) => (nigeriaCandidates = data));
}
// no-store: this file is rewritten as results are declared
function fetchNigeriaResults(force = false) {
  if (nigeriaResults && !force) return Promise.resolve(nigeriaResults);
  return fetch("/static/data/nigeria_election_results.json", { cache: "no-store" })
    .then((r) => { if (!r.ok) throw new Error("Nigeria results unavailable"); return r.json(); })
    .then((data) => {
      nigeriaResults = data;
      if (typeof worldRecolor === "function" && typeof showingWorld !== "undefined" && showingWorld && worldYear === 2027) worldRecolor("NGA", nigeriaWorldColor());
      return data;
    });
}
function fetchNigeriaShapes(office = nigeriaOffice) {
  const layer = NIGERIA_OFFICES[office].shapes;
  if (nigeriaShapeCache[layer]) return Promise.resolve(nigeriaShapeCache[layer]);
  return fetchCountryGeometry(`nigeria_${layer}.geojson`).then((g) => (nigeriaShapeCache[layer] = g));
}

function nigeriaIsPresident() {
  return nigeriaOffice === "PRESIDENT";
}
function nigeriaChamber() {
  return NIGERIA_OFFICES[nigeriaOffice].chamber;
}
function nigeriaPollsClosed() {
  return Boolean(nigeriaResults) && Date.now() >= Date.parse(nigeriaResults.pollsClose);
}
function nigeriaParty(id) {
  return nigeriaCandidates?.parties.find((p) => p.id === id) || { id, abbr: id, name: id, leader: null, color: NO_RESULT_COLOR, photo: null };
}
function nigeriaPartyTitle(p) {
  return `${p.leader || p.name} (${p.abbr})`;
}
function nigeriaPerson(id) {
  return nigeriaCandidates?.president.find((c) => c.id === id) || null;
}
// A presidential candidate with their party's colour.
function nigeriaTicket(id) {
  const person = nigeriaPerson(id);
  return person ? { ...person, color: nigeriaParty(person.party).color } : null;
}
function nigeriaShapeFeature(id) {
  return nigeriaShapeCache[NIGERIA_OFFICES[nigeriaOffice].shapes]?.features.find((f) => f.id === id) || null;
}
function nigeriaStateName(stateId) {
  return nigeriaShapeCache.states?.features.find((f) => f.id === stateId)?.properties.name || "";
}

function nigeriaPresidentLive() {
  return Boolean(nigeriaResults?.president.national.statesIn);
}
function nigeriaWinner() {
  return nigeriaResults?.president.national.winner?.candidate || null;
}
function nigeriaWorldColor() {
  if (nigeriaResults?.meta.status === "FINAL" || nigeriaWinner()) return PERU_ACCENT_GREEN;
  return nigeriaResults?.meta.status === "COUNTING" || nigeriaPollsClosed() ? MIXED_STATUS_WORLD_MAP_COLOR : STATUS_COLORS.UPCOMING;
}

// ---------------- President: figures ----------------
// [{candidate, votes, pct}] for a state or the nation, most first; the whole ballot, those without votes included.
function nigeriaRanked(unit) {
  if (!unit?.votes || !unit.total) return [];
  return nigeriaCandidates.president.map((c) => ({ candidate: nigeriaTicket(c.id), votes: unit.votes[c.id] || 0 }))
    .sort((a, b) => b.votes - a.votes).map((e) => ({ ...e, pct: (100 * e.votes) / unit.total }));
}
function nigeriaStateResult(id) {
  return nigeriaResults?.president.states[id] || null;
}
function nigeriaRegistered(id) {
  return nigeriaResults?.registeredVoters.states[id] ?? null;
}
// Votes Left: with no count of the vote still to come, the registered voters of the states not yet declared (a declared state has none left).
function nigeriaVotesLeftCap() {
  return Math.max(0, ...Object.values(nigeriaResults?.registeredVoters.states || {}));
}

// ---------------- Senate and House: figures ----------------
function nigeriaSeat(id, chamber = nigeriaChamber()) {
  return nigeriaCandidates?.[chamber]?.[id] || null;
}
function nigeriaDeclared(id, chamber = nigeriaChamber()) {
  return nigeriaResults?.[chamber]?.seats[id] || null;
}
function nigeriaShapeSeats(shapeId) {
  return nigeriaShapeFeature(shapeId)?.properties.seats || [];
}
// The party a shape is coloured by: its seat's winner; a two-seat shape only when both went to the same party.
function nigeriaShapeWinner(shapeId) {
  const declared = nigeriaShapeSeats(shapeId).map((id) => nigeriaDeclared(id));
  if (!declared.length || declared.some((d) => !d)) return null;
  const party = declared[0].winner;
  if (declared.some((d) => d.winner !== party)) return { party: null, share: null };
  const only = declared.length === 1 && declared[0].total ? declared[0].votes[party] / declared[0].total : null;
  return { party, share: only };
}
function nigeriaChamberStarted() {
  return Boolean(nigeriaResults?.[nigeriaChamber()]?.national.declared);
}

// ---------------- the map's colours ----------------
function nigeriaUnitColor(id) {
  if (!nigeriaResults) return NO_RESULT_COLOR;
  if (nigeriaIsPresident()) {
    const state = nigeriaStateResult(id);
    if (countyColorMode === "VOTES_LEFT") {
      if (!nigeriaPollsClosed()) return STATUS_COLORS.UPCOMING;
      return votesLeftCountShade(state ? 0 : nigeriaRegistered(id), nigeriaVotesLeftCap());
    }
    const [first, second] = nigeriaRanked(state);
    if (!first) return nigeriaPresidentLive() ? NO_RESULT_COLOR : STATUS_COLORS.UPCOMING;
    if (second && second.votes === first.votes) return NO_RESULT_COLOR;
    return countyColorMode === "RAW" ? first.candidate.color : shareTintCss(hexToRgb(first.candidate.color), first.pct / 100);
  }
  const winner = nigeriaShapeWinner(id);
  if (!winner) return nigeriaChamberStarted() ? NO_RESULT_COLOR : STATUS_COLORS.UPCOMING;
  if (!winner.party) return "#9a9a9a";                                                  // two seats, two parties
  const color = nigeriaParty(winner.party).color;
  return countyColorMode === "RAW" || winner.share == null ? color : shareTintCss(hexToRgb(color), winner.share);
}
// The colours on screen, for the map key: who leads somewhere, or the whole ballot / every party before any figure.
function nigeriaKeyEntries() {
  if (!nigeriaCandidates || !nigeriaResults) return [];
  if (nigeriaIsPresident()) {
    const leading = new Set(Object.values(nigeriaResults.president.states).map((s) => nigeriaRanked(s)[0]?.candidate.id).filter(Boolean));
    return nigeriaCandidates.president.filter((c) => !leading.size || leading.has(c.id)).map((c) => ({ label: `${c.name} (${c.party})`, color: nigeriaParty(c.party).color }));
  }
  const winners = new Set(Object.values(nigeriaResults[nigeriaChamber()].seats).map((s) => s.winner));
  return nigeriaCandidates.parties.filter((p) => !winners.size || winners.has(p.id)).map((p) => ({ label: nigeriaPartyTitle(p), color: p.color }));
}

// ---------------- rows ----------------
function nigeriaBadge(color, label) {
  return `<span class="badge badge-winner" style="background:${color};color:${contrastTextColor(hexToRgb(color))}">${label}</span>`;
}
function nigeriaHighlight(color) {
  const rgb = hexToRgb(color).join(",");
  return ` style="--winner-bg: rgba(${rgb}, 0.15); --winner-border: rgba(${rgb}, 0.55);"`;
}
// One presidential row, the same markup as Brazil's: portrait, name (party), votes and share, the bar in the candidate's colour.
function nigeriaTicketRowHtml(c, votes, pct, { won = false, margin = "" } = {}) {
  const incumbent = c.incumbent ? '<span class="badge badge-incumbent">INC</span>' : "";
  const figures = votes == null ? "" : `${votes.toLocaleString("en-US")} — ${pct.toFixed(2)}%`;
  return `<div class="candidate-row${won ? " winner" : ""}"${won ? nigeriaHighlight(c.color) : ""} data-bar-color="${c.color}"><span>${partyColorPhotoHtml(c.photo, c.color)}${escapeHtmlAttr(`${c.name} (${c.party})`)}${incumbent}${won ? nigeriaBadge(c.color, "WINNER") : ""}</span><span>${figures}</span>${margin}</div>`;
}
function nigeriaResultRowsHtml(unit, { winner = null, national = false } = {}) {
  const ranked = nigeriaRanked(unit);
  const quarters = nigeriaResults.president.national.statesWithQuarter;
  return ranked.map((e, i) => {
    let margin = i === 0 ? leadMarginHtml(ranked.map((r) => r.votes)) : "";
    // the second test of a first-round win, beside the two who could meet it
    if (national && i < 2 && e.votes) margin += `<div class="candidate-row-votes hint">25% or more in ${quarters[e.candidate.id] || 0} of 37 (36 states + FCT)</div>`;
    return nigeriaTicketRowHtml(e.candidate, e.votes, e.pct, { won: winner === e.candidate.id, margin });
  }).join("");
}
// Before a figure: the ballot, no numbers.
function nigeriaBallotRowsHtml() {
  return nigeriaCandidates.president.map((c) => nigeriaTicketRowHtml(nigeriaTicket(c.id), null, null)).join("");
}
// One district's or constituency's candidates: in ballot order until figures are declared.
function nigeriaSeatRowsHtml(seatId) {
  const seat = nigeriaSeat(seatId), declared = nigeriaDeclared(seatId);
  const votes = declared?.votes || null;
  const rows = nigeriaSeatCandidates(seat);
  if (votes) rows.sort((a, b) => (votes[b.party] || 0) - (votes[a.party] || 0));
  else if (declared) rows.sort((a, b) => Number(b.party === declared.winner) - Number(a.party === declared.winner));
  const shares = votes ? voteShares(rows.map((r) => votes[r.party] || 0)) : null;
  return rows.map((row, i) => {
    const p = nigeriaParty(row.party), won = declared?.winner === row.party;
    const figures = votes ? `${(votes[row.party] || 0).toLocaleString("en-US")} — ${shares[i].toFixed(2)}%` : "";
    return `<div class="candidate-row${won ? " winner" : ""}"${won ? nigeriaHighlight(p.color) : ""} data-bar-color="${p.color}"><span>${partyColorPhotoHtml(null, p.color)}${escapeHtmlAttr(`${row.name} (${p.abbr})`)}${won ? nigeriaBadge(p.color, "WINNER") : ""}</span><span>${figures}</span></div>`;
  }).join("");
}
// The nation's parties in a chamber: seats declared, with votes only when every declared seat has them.
function nigeriaPartyRowsHtml() {
  const national = nigeriaResults[nigeriaChamber()].national;
  const fielding = new Set(Object.values(nigeriaCandidates[nigeriaChamber()]).flatMap((s) => s.candidates.map((c) => c.party)));
  const parties = nigeriaCandidates.parties.filter((p) => fielding.has(p.id));
  if (!national.declared) {
    return parties.map((p) => countryPartyRowHtml({ color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(nigeriaPartyTitle(p)) })).join("");
  }
  const seatsOf = (p) => national.seats[p.id] || 0;
  const rows = [...parties].sort((a, b) => seatsOf(b) - seatsOf(a) || (national.votes[b.id] || 0) - (national.votes[a.id] || 0));
  const shares = national.votesComplete ? voteShares(rows.map((p) => national.votes[p.id] || 0)) : null;
  return rows.map((p, i) => parliamentPartyRowHtml({
    color: p.color, photoHtml: partyColorPhotoHtml(p.photo, p.color), label: escapeHtmlAttr(nigeriaPartyTitle(p)),
    votes: shares ? national.votes[p.id] || 0 : null, pct: shares ? shares[i] : null, seatsText: parliamentSeatsPhrase(seatsOf(p)), share: seatsOf(p) / national.totalSeats,
  })).join("");
}

// ---------------- hover boxes ----------------
// A hover box's candidate list before a figure: three names and how many more.
function nigeriaTooltipNamesHtml(people) {
  const rows = people.slice(0, 3).map((p) => `<div class="tooltip-candidate">${partyColorPhotoHtml(p.photo, p.color)}${escapeHtmlAttr(p.label)}</div>`).join("");
  return `${rows}${people.length > 3 ? `<div class="tooltip-more">+${people.length - 3} more candidate(s)</div>` : ""}`;
}
// One seat's candidates in the order of the national party list (the file holds them alphabetically by party).
function nigeriaSeatCandidates(seat) {
  const order = nigeriaCandidates.parties.map((p) => p.id);
  const at = (row) => (order.indexOf(row.party) + 1) || order.length + 1;
  return [...seat.candidates].sort((a, b) => at(a) - at(b));
}
function nigeriaStateTooltipHtml(id) {
  const state = nigeriaStateResult(id), name = nigeriaStateName(id);
  const head = `<strong>${escapeHtmlAttr(name)}</strong>`;
  const ranked = nigeriaRanked(state);
  // Before a figure: the first three of the national list, no numbers (owner, 2026-12-31).
  if (!ranked.length) return `${head}${nigeriaTooltipNamesHtml(nigeriaCandidates.president.map((c) => nigeriaTicket(c.id)).map((t) => ({ photo: t.photo, color: t.color, label: `${t.name} (${t.party})` })))}`;
  const rows = ranked.slice(0, 3).map((e) =>
    `<div class="tooltip-candidate">${partyColorPhotoHtml(e.candidate.photo, e.candidate.color)}${escapeHtmlAttr(`${e.candidate.name} (${e.candidate.party})`)}: ${e.votes.toLocaleString("en-US")} - ${e.pct.toFixed(2)}%</div>`).join("");
  const rest = ranked.length - 3;
  const margin = `<div class="tooltip-margin">Margin: ${(ranked[0].pct - ranked[1].pct).toFixed(2)} pts</div><div class="tooltip-margin">Leads by ${(ranked[0].votes - ranked[1].votes).toLocaleString("en-US")} votes</div>`;
  return `${head}${rows}${rest > 0 ? `<div class="tooltip-more">+${rest} more candidate(s)</div>` : ""}${margin}`
    + `${reportingBarHtml(1, { tooltip: true })}<div class="tooltip-reporting">100% Expected Vote In</div>`;
}
function nigeriaSeatTooltipHtml(shapeId) {
  const feature = nigeriaShapeFeature(shapeId);
  if (!feature) return "<strong>Nigeria</strong><br>Result unavailable";
  const state = nigeriaStateName(feature.properties.state);
  const blocks = feature.properties.seats.map((seatId) => {
    const seat = nigeriaSeat(seatId), declared = nigeriaDeclared(seatId);
    const title = feature.properties.seats.length > 1 ? `<div class="tooltip-more">${escapeHtmlAttr(seat.name)}</div>` : "";
    if (!declared) return `${title}${nigeriaTooltipNamesHtml(nigeriaSeatCandidates(seat).map((row) => ({ photo: null, color: nigeriaParty(row.party).color, label: `${row.name} (${nigeriaParty(row.party).abbr})` })))}`;
    const p = nigeriaParty(declared.winner), winner = seat.candidates.find((c) => c.party === declared.winner);
    const figures = declared.votes ? `: ${declared.votes[declared.winner].toLocaleString("en-US")} - ${((100 * declared.votes[declared.winner]) / declared.total).toFixed(2)}%` : "";
    return `${title}<div class="tooltip-candidate">${partyColorPhotoHtml(null, p.color)}${escapeHtmlAttr(`${winner.name} (${p.abbr})`)}${nigeriaBadge(p.color, "WINNER")}${figures}</div>`;
  }).join("");
  return `<strong>${escapeHtmlAttr(feature.properties.name)}</strong><div class="tooltip-more">${escapeHtmlAttr(state)}</div>${blocks}<div class="tooltip-more">Click for more</div>`;
}
function nigeriaShowTooltip(event, id) {
  tooltip.style.display = "block";
  tooltip.style.left = `${event.pageX + 12}px`;
  tooltip.style.top = `${event.pageY + 12}px`;
  tooltip.innerHTML = nigeriaIsPresident() ? nigeriaStateTooltipHtml(id) : nigeriaSeatTooltipHtml(id);
}

// ---------------- the left card ----------------
function showNigeriaStateDetail(id) {
  const el = document.getElementById("nigeria-unit-detail");
  if (!el || !nigeriaResults) return;
  nigeriaSelected = id;
  const state = nigeriaStateResult(id);
  const body = state
    ? `<div class="candidate-list-scroll">${nigeriaResultRowsHtml(state)}</div>${expectedVoteInHtml(1, 0)}`
    : `<div class="candidate-list-scroll">${nigeriaBallotRowsHtml()}</div>`;
  el.innerHTML = `<h4>${escapeHtmlAttr(nigeriaStateName(id))}</h4>${body}`;
}
function renderNigeriaSeatDetail(shapeId) {
  const el = document.getElementById("nigeria-unit-detail");
  const feature = nigeriaShapeFeature(shapeId);
  if (!el || !feature || nigeriaIsPresident()) return false;
  nigeriaSelected = shapeId;
  const state = nigeriaStateName(feature.properties.state);
  const chamber = nigeriaOffice === "SENATE" ? "Senate district" : "House constituency";
  el.innerHTML = feature.properties.seats.map((seatId) =>
    `<h4>${escapeHtmlAttr(nigeriaSeat(seatId).name)}</h4><div class="nigeria-office">${escapeHtmlAttr(`${state} · ${chamber}`)}</div><div class="candidate-list-scroll">${nigeriaSeatRowsHtml(seatId)}</div>`).join("");
  return true;
}
function selectNigeriaUnit(id) {
  if (nigeriaIsPresident()) {
    if (countySelectMode === "multi") toggleCountySelection(id);
    else showNigeriaStateDetail(id);
    return;
  }
  selectParliamentaryLeaf("nigeria", id, () => nigeriaResults, () => renderNigeriaSeatDetail(id));
}

// A state in the shape the shared multiselect reads.
function nigeriaStateAsCountyFeature(feature) {
  const state = nigeriaStateResult(feature.id);
  return {
    properties: {
      fips: feature.id, name: feature.properties.name, has_results: Boolean(state), votes: state ? state.votes : null,
      candidates: nigeriaRanked(state).map((e) => ({ name: e.candidate.name, party: e.candidate.party, votes: e.votes, photo_url: e.candidate.photo })),
    },
  };
}
function nigeriaMultiselectHtml(selected) {
  const totals = {};
  selected.forEach((f) => Object.entries(f.properties.votes || {}).forEach(([id, votes]) => { totals[id] = (totals[id] || 0) + votes; }));
  const unit = { votes: totals, total: Object.values(totals).reduce((a, b) => a + b, 0) };
  const title = `Combined Results — ${selected.length} ${countyNoun(null, { plural: selected.length !== 1 })}`;
  const rows = unit.total ? nigeriaResultRowsHtml(unit) : nigeriaBallotRowsHtml();
  return `<div class="multiselect-results-card"><h4>${title}</h4><div class="candidate-list-scroll">${rows}</div></div>`;
}

// ---------------- the right sidebar ----------------
function renderNigeriaPresidentSummary() {
  const el = document.getElementById("nigeria-candidate-list");
  if (!el || !nigeriaResults) return;
  const nat = nigeriaResults.president.national;
  const live = nigeriaPresidentLive();
  const rows = live ? nigeriaResultRowsHtml(nat, { winner: nigeriaWinner(), national: true })
    : nigeriaWinner() ? nigeriaCandidates.president.map((c) => nigeriaTicketRowHtml(nigeriaTicket(c.id), null, null, { won: c.id === nigeriaWinner() })).join("")
      : nigeriaBallotRowsHtml();
  el.innerHTML = `<h3>Nationwide Results</h3>${live ? callStateBadgeHtml(nat.callCharacterization?.state) : ""}`
    + `<div class="candidate-list-scroll">${rows}</div>${live ? expectedVoteInHtml(nat.expectedFraction) : ""}`;
}
function renderNigeriaChamberSummary() {
  const el = document.getElementById("nigeria-chamber-candidate-list");
  if (!el || !nigeriaResults || nigeriaIsPresident()) return;
  const national = nigeriaResults[nigeriaChamber()].national;
  const declared = national.declared ? ` · ${national.declared} declared` : "";
  el.innerHTML = `<h3>Nationwide Results</h3><div class="nigeria-office">${national.totalSeats} seats · ${national.majority} for a majority${declared}</div>`
    + `<div class="candidate-list-scroll">${nigeriaPartyRowsHtml()}</div>`;
}

// ---------------- drawing ----------------
function renderNigeriaMap() {
  const shapes = nigeriaShapeCache[NIGERIA_OFFICES[nigeriaOffice].shapes];
  if (!shapes || !nigeriaResults || !nigeriaCandidates || !countryViewCurrent("nigeria")) return;
  const { width, height } = dims();
  svg.attr("width", width).attr("height", height).attr("viewBox", `0 0 ${width} ${height}`);
  updateZoomExtents(width, height);
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  nigeriaLayer.style("display", null);
  nigeriaLayer.interrupt().attr("transform", null);
  const pad = Math.min(width, height) * MAP_PADDING_RATIO;
  const projection = fitClearOfControls(d3.geoMercator(), [[pad, pad], [width - pad, height - pad]], shapes);
  const paths = nigeriaLayer.selectChildren("path").data(shapes.features, (d) => d.id);
  paths.enter().append("path").attr("class", "nigeria-unit-path").merge(paths)
    .interrupt()
    .attr("opacity", 1)
    .attr("d", d3.geoPath(projection))
    .attr("fill", (d) => nigeriaUnitColor(d.id))
    .classed("selected", (d) => nigeriaIsPresident() && selectedCountyFips.has(d.id))
    .on("mousemove", (event, d) => { hoveredCountyFips = d.id; nigeriaShowTooltip(event, d.id); })
    .on("mouseleave", () => { hoveredCountyFips = null; tooltip.style.display = "none"; })
    .on("click", (event, d) => selectNigeriaUnit(d.id));
  paths.exit().remove();
  if (nigeriaIsPresident()) {
    lastCountyFeatures = shapes.features.map(nigeriaStateAsCountyFeature);
    renderMultiselectSummary();
  }
  citiesLayer.style("display", null);
  renderCities(NIGERIA_CITIES, projection);
}

function repaintNigeria() {
  if (!nigeriaResults || !nigeriaCandidates || !countryViewCurrent("nigeria")) return;
  nigeriaShown = JSON.stringify(nigeriaResults) + nigeriaPollsClosed();
  renderNigeriaMap();
  if (nigeriaIsPresident()) {
    renderNigeriaPresidentSummary();
    if (nigeriaSelected && document.getElementById("nigeria-unit-detail")?.innerHTML.trim()) showNigeriaStateDetail(nigeriaSelected);
  } else {
    renderNigeriaChamberSummary();
    if (nigeriaSelected) refreshParliamentaryLeaf("nigeria");
  }
  updateShadeKey();
}

// President / Senate / House of Representatives.
function setNigeriaOffice(office) {
  nigeriaOffice = office;
  nigeriaSelected = null;
  clearParliamentaryLeafSelection();
  document.querySelectorAll("#nigeria-office-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.office === office));
  appLayout.classList.toggle("nigeria-president", office === "PRESIDENT");
  appLayout.classList.toggle("nigeria-chamber", office !== "PRESIDENT");
  ["nigeria-unit-detail", "nigeria-candidate-list", "nigeria-chamber-candidate-list"].forEach((id) => { const el = document.getElementById(id); if (el) el.innerHTML = ""; });
  // only the presidential map has a votes-left view and several-at-once selection
  if (office !== "PRESIDENT" && countyColorMode === "VOTES_LEFT") countyColorMode = "MARGIN";
  document.querySelectorAll("#color-mode-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.mode === countyColorMode));
  resetCountySelectMode();
  syncColorModeLabels();
  tooltip.style.display = "none";
  nigeriaLayer.selectAll("*").remove();
  return fetchNigeriaShapes(office).then(() => { if (nigeriaOffice === office) repaintNigeria(); })
    .catch(() => showBanner("Nigeria's map is unavailable."));
}

function enterNigeriaFromWorld() {
  if (!worldCountryEntryAllowed("NGA")) return;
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
  activeCountryMap = "nigeria";
  appLayout.classList.add("country-mode", "nigeria-mode", "nigeria-election-selected");
  setBackButtonLabel("World Map");
  setWorldNavVisible(false);
  setPollsNavVisible(false);                  // no voting-intention poll has been published
  if (navDropdownElectionEl) navDropdownElectionEl.classList.add("hidden");
  document.getElementById("nigeria-topbar-label")?.classList.remove("hidden");
  document.title = "2027 General Election — Nigeria";
  if (zoomControlEl) zoomControlEl.classList.remove("hidden");
  nigeriaOffice = "PRESIDENT";
  document.querySelectorAll("#nigeria-office-toggle button").forEach((b) => b.classList.toggle("active", b.dataset.office === nigeriaOffice));
  // the states name every district's state, whichever chamber is open
  Promise.all([fetchNigeriaCandidates(), fetchNigeriaResults(true), fetchNigeriaShapes("PRESIDENT")])
    .then(() => { if (countryViewCurrent("nigeria")) setNigeriaOffice(nigeriaOffice); })      // a chamber chosen while this was loading stays chosen
    .catch(() => showBanner("Nigeria's election data is unavailable."));
}

document.querySelectorAll("#nigeria-office-toggle button").forEach((button) => button.addEventListener("click", () => {
  if (button.dataset.office !== nigeriaOffice) setNigeriaOffice(button.dataset.office);
}));
// While results are being declared, re-read them every half minute and redraw only when something changed.
setInterval(() => {
  if (!nigeriaResults || typeof activeCountryMap === "undefined" || !countryViewCurrent("nigeria") || document.hidden) return;
  fetchNigeriaResults(true).then(() => {
    if (JSON.stringify(nigeriaResults) + nigeriaPollsClosed() !== nigeriaShown) repaintNigeria();
  }).catch(() => {});                                  // a failed refresh leaves the last figures on screen
}, 30000);

registerWorldYearCountry(2027, "NGA", {
  get color() { return nigeriaWorldColor(); },
  enter: () => enterNigeriaFromWorld(),
  tooltipHtml: () => {
    const winner = nigeriaTicket(nigeriaWinner());
    const state = winner ? `<br>President: ${escapeHtmlAttr(`${winner.name} (${winner.party})`)}` : nigeriaResults?.meta.status === "COUNTING" ? "<br>Counting" : "";
    return `<strong>${NIGERIA_FLAG_HTML}Nigeria</strong><div class="tooltip-more">General Election — January 16, 2027${state}</div>`;
  },
});
// The world map's colour: repaint it if the file arrives after the map was drawn (once map_app.js has run).
setTimeout(() => fetchNigeriaResults().catch(() => {}), 0);

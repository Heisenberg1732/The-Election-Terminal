// Standalone polling-detail page reached from a /polls card. Deliberately
// self-contained (not importing map_app.js) -- that file is wired tightly
// to the map's own DOM/global state, and duplicating the handful of small
// helpers it needs here is safer than risking the main map page while
// extracting shared code. Visual output (bar chart classes, trend chart
// shape) intentionally reuses the exact same CSS classes as the map
// sidebar's panel so it reads as "the same chart", just fuller.

// IND covers a genuinely "major" independent -- one with its own real,
// tracked polling numbers (the same bar/table/individual-line treatment
// DEM/REP nominees get), never a blanket fallback for every non-major
// third-party/write-in candidate, which still falls through to the
// PALETTE/neutral handling below.
// party_palette.js (the colours of the page's theme): IND here is a major independent, so it takes their purple; NPP (no party preference) is grey; the Green and Libertarian parties have their own.
const PARTY_PALETTE = window.PartyPalette;
const PARTY_HEX = { DEM: PARTY_PALETTE.colors.DEM, REP: PARTY_PALETTE.colors.REP, IND: PARTY_PALETTE.colors.MAJOR_IND, NPP: PARTY_PALETTE.colors.IND, LIB: PARTY_PALETTE.colors.LIB, GRN: PARTY_PALETTE.colors.GRN };
// Same bundled person placeholder map_app.js uses
// for a candidate with no real sourced photo (Candidate.photo_url stays
// null either way -- this only changes how the frontend renders that null,
// see map_app.js's NO_PHOTO_AVATAR_URL for the fuller rationale).
const NO_PHOTO_AVATAR_URL = "/static/images/portraits/placeholder.svg";

// Pollster names, candidate names and links on this page come from other people's pages (pollster tables, a prediction market, results feeds). They are
// written into the page as text, never as markup, and a link is used only when it is an ordinary web address (SECURITY_AUDIT.md).
function pollEsc(value) {
  return String(value == null ? "" : value).replace(/[&<>"']/g, (ch) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[ch]));
}
function pollSafeUrl(value) {
  const address = String(value == null ? "" : value).trim();
  return /^https?:\/\//i.test(address) || (address.startsWith("/") && !address.startsWith("//")) ? pollEsc(address) : "";
}

function candidatePhotoHtml(c, color) {
  if (!c.photo_url && ["yes", "no"].includes((c.party || "").trim().toLowerCase())) return ""; // Yes/No on a ballot measure: no person to show
  const src = pollSafeUrl(c.photo_url) || NO_PHOTO_AVATAR_URL;
  return `<img class="poll-bar-photo" src="${src}" alt="" loading="lazy" style="background:${pollEsc(color)}">`;
}
// A primary's candidates all share one party (or, in a blanket primary,
// several candidates share the SAME party even though multiple parties
// appear on one ballot) -- flat PARTY_HEX can't distinguish them, so each
// draws a distinct shade from their own party's family instead. Same
// literal hex values as map_app.js's REP_SHADES/DEM_SHADES, so a candidate
// reads as (close to) the same color here and on the map.
const REP_SHADES = [PARTY_PALETTE.colors.REP, "#ffb300", "#ff4500", PARTY_PALETTE.dark ? "#f06a6a" : "#7f1d1d", "#ffd700", "#d2691e"];
const DEM_SHADES = [PARTY_PALETTE.colors.DEM_FIRST_SHADE, "#17a398", PARTY_PALETTE.colors.DEM_PURPLE_SHADE, "#4fd8c4", PARTY_PALETTE.colors.DEM_DEEP_SHADE, "#5dade2"];
const PALETTE = [PARTY_PALETTE.colors.DEM, PARTY_PALETTE.colors.REP, "#7b52ab", "#c98a2b", "#2e8b57", "#a83279", "#4a7a96", "#9a5b1f"];
// Approve/Disapprove, Favorable/Unfavorable aren't party affiliations, but
// they do have a real, non-partisan "good/bad" sentiment worth coloring
// distinctly (green/red) rather than falling back to two arbitrary PALETTE
// colors that carry no meaning -- used for topic polls (see
// window.RACE_POLLING_CONFIG.topic) only, checked before the party check
// so it doesn't affect an actual candidate race.
const SENTIMENT_HEX = { Yes: "#1a9850", No: "#d73027", Approve: "#1a9850", Disapprove: "#d73027", Favorable: "#1a9850", Unfavorable: "#d73027", "Right Direction": "#1a9850", "Wrong Track": "#d73027" };
// A poll's genuine "no lean either way" bucket (only ever added to this
// app's data when the pollster itself reported one -- see
// ingestion/topic_polls.csv) gets a neutral gray rather than an arbitrary
// PALETTE color, same reasoning as SENTIMENT_HEX above.
const NEUTRAL_HEX = "#9a9a9a";
const NEUTRAL_LABELS = new Set(["Unsure", "Haven't heard enough", "Neither", "No opinion", "Don't know", "Not sure", "Other/Unsure", "Other/Undecided"]);

function partyColorFamily(party) {
  if (!party) return "OTHER";
  const lp = party.trim().toLowerCase();
  if (lp === "npp") return "NPP";
  if (lp.includes("dem")) return "DEM";
  if (lp.includes("rep")) return "REP";
  if (lp === "lib" || lp.startsWith("libertarian")) return "LIB";
  if (lp === "grn" || lp.includes("green")) return "GRN";
  if (lp === "ind" || lp.includes("independent") || lp === "no party preference" || lp === "unaffiliated") return "IND";
  return "OTHER";
}

function abbreviateParty(party) {
  if (!party) return "";
  const p = party.trim().toLowerCase();
  if (p === "yes" || p === "no") return ""; // a ballot measure's Yes/No options are not parties
  if (p === "npp") return "NPP";
  if (p === "dem" || p.startsWith("democrat")) return "DEM";
  if (p === "rep" || p.startsWith("republican")) return "REP";
  if (p === "ind" || p === "independent" || p === "no party preference" || p === "unaffiliated") return "IND";
  if (p === "lib" || p.startsWith("libertarian")) return "LIB";
  if (p === "grn" || p.startsWith("green")) return "GRN";
  if (p === "pf" || p.startsWith("peace and freedom")) return "PF";
  return party.toUpperCase();
}

// A ballot measure: its two "candidates" are Yes and No, not a Democrat and a Republican.
function isYesNoMeasure(data) {
  return data.candidates.length > 0 && data.candidates.every((c) => ["yes", "no"].includes((c.party || "").trim().toLowerCase()));
}

function fmtDate(iso) {
  if (!iso) return "";
  return new Date(`${iso}T00:00:00`).toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric" });
}

// Israel's polls are published as seats of 120 (the API says so with unit: "seats"); each party's share of the 120 seats is shown as a percentage, like every other poll.
let pollUnitSeats = false;
function fmtPct(pct) {
  return pct == null ? "—" : `${(pct * 100).toFixed(2)}%`;
}

const NAME_SUFFIXES = new Set(["jr", "jr.", "sr", "sr.", "ii", "iii", "iv", "v"]);

function lastName(fullName) {
  if (!fullName) return fullName;
  const parts = fullName.split(/\s+/).filter(Boolean);
  while (parts.length > 1 && NAME_SUFFIXES.has(parts[parts.length - 1].toLowerCase())) parts.pop();
  return parts[parts.length - 1] || fullName;
}

const config = window.RACE_POLLING_CONFIG;
// A country outside this app's US-specific Poll/Race model (Brazil,
// Israel -- see routes_map.py's polls_page own country branch) points
// straight at its own real, static-JSON-backed API endpoint instead of
// the state/race-keyed one below; countryApiUrl set is also this page's
// one signal to skip the Kalshi section/"View on Map" link further
// down, neither of which has any real equivalent for these.
const apiUrl = config.countryApiUrl
  || (config.isGenericBallot
    ? "/api/generic-ballot/polling"
    : config.topic
    ? `/api/topic-poll/${config.topic}/polling`
    : `/api/state/${config.stateFips}/race/${config.raceId}/polling`);

const statusEl = document.getElementById("race-polling-status");
const barsEl = document.getElementById("race-polling-bars");
const tableWrapEl = document.getElementById("race-polling-table-wrap");
const trendEl = document.getElementById("race-polling-trend");
const kalshiEl = document.getElementById("race-polling-kalshi");
const kalshiTrendEl = document.getElementById("race-polling-kalshi-trend");

// Fired in parallel with the polling fetch below (independent data source,
// no reason to wait on one before starting the other) -- only for a real
// candidate race, never the generic ballot or a topic poll, since neither
// of those has a matching Kalshi market. Joined with the polling
// response's colorByName once both resolve, so a candidate reads as the
// same color in both sections.
const kalshiPromise = kalshiEl
  ? fetch(config.kalshiUrl || `/api/state/${config.stateFips}/race/${config.raceId}/kalshi-odds`)
      .then((r) => r.json())
      .catch(() => ({ available: false }))
  : null;
const kalshiHistoryPromise = kalshiTrendEl
  ? fetch(config.kalshiHistoryUrl || `/api/state/${config.stateFips}/race/${config.raceId}/kalshi-odds-history`)
      .then((r) => r.json())
      .catch(() => ({ available: false }))
  : null;

let racePollingLoading = false;
function loadRacePolling(refresh) {
  if (racePollingLoading) return;                                         // one request in flight per view
  racePollingLoading = true;
  fetch(apiUrl, refresh ? { cache: "no-cache" } : undefined)
  .then((r) => r.json())
  .then((data) => {
    if (!data.available) {
      if (refresh) return;                                                // keep what is shown over a transient empty answer
      statusEl.textContent = "No public polling available for this race yet.";
      if (kalshiPromise) kalshiPromise.then((pm) => renderKalshi(pm, {}));
      if (kalshiHistoryPromise) kalshiHistoryPromise.then((pm) => renderKalshiTrend(pm, {}));
      return;
    }
    if (statusEl.isConnected) statusEl.remove();
    pollUnitSeats = data.unit === "seats";

    // Candidate -> color, shared across the bars/table/trend chart so the
    // same person is always the same color everywhere on this page.
    const isPartisanGeneral = !data.is_blanket_primary && data.election_type === "GENERAL" && !isYesNoMeasure(data);
    const isPrimary = data.election_type === "PRIMARY";
    const colorByName = {};
    // Per-family shade index, not the candidate's overall index -- data.
    // candidates already arrives sorted by descending avg_pct (see
    // average_polling in polling_service.py), so within each party the
    // front-runner claims that family's most distinct unused shade first,
    // same ordering rule as the map's own candidateColorMap.
    const familyShadeCounts = { DEM: 0, REP: 0 };
    data.candidates.concat(data.final_round || [], data.unpolled_candidates || []).forEach((c, i) => {
      if (colorByName[c.name]) return;                    // same person in the first-choice and final-round lists: one colour
      const family = partyColorFamily(c.party);
      const cityColor = config.countryApiUrl ? null : PARTY_PALETTE.cityHexFor(config.stateFips, c.name);
      if (c.color) {
        // a country's own list/party colour, when its API supplies one (Spain, Serbia)
        colorByName[c.name] = c.color;
      } else if (cityColor) {
        // a city election: the candidate's own colour, as on the map
        colorByName[c.name] = cityColor;
      } else if (isPartisanGeneral && PARTY_HEX[family]) {
        colorByName[c.name] = PARTY_HEX[family];
      } else if (isPrimary && (family === "DEM" || family === "REP")) {
        const shades = family === "DEM" ? DEM_SHADES : REP_SHADES;
        colorByName[c.name] = shades[familyShadeCounts[family]++ % shades.length];
      } else if (SENTIMENT_HEX[c.name]) {
        colorByName[c.name] = SENTIMENT_HEX[c.name];
      } else if (NEUTRAL_LABELS.has(c.name)) {
        colorByName[c.name] = NEUTRAL_HEX;
      } else {
        colorByName[c.name] = PALETTE[i % PALETTE.length];
      }
    });

    renderBars(data, colorByName);
    renderTable(data, colorByName);
    renderTrend(data, colorByName);
    if (kalshiPromise) kalshiPromise.then((pm) => renderKalshi(pm, colorByName));
    if (kalshiHistoryPromise) kalshiHistoryPromise.then((pm) => renderKalshiTrend(pm, colorByName));
  })
  .catch(() => {
    if (!refresh) statusEl.textContent = "Could not load polling data.";  // a failed refresh never blanks the page
  })
  .finally(() => { racePollingLoading = false; });
}
loadRacePolling(false);
window.addEventListener("polling:changed", (evt) => {
  const prefixes = (evt.detail && evt.detail.apiPrefixes) || [];
  if (prefixes.some((prefix) => apiUrl.startsWith(prefix))) loadRacePolling(true);
});

// ---------- Kalshi odds (live -- fetched fresh on every page load,
// never cached, so this always reflects Kalshi's current price) ----------

function renderKalshi(pm, colorByName) {
  if (!kalshiEl) return;
  if (!pm || !pm.available || !pm.odds || !pm.odds.length) {
    kalshiEl.textContent = "No Kalshi market found for this race.";
    return;
  }
  // A candidate no poll covers is coloured the way the polling bars colour them (party colour in a general election, the party's shades in a primary), never by list position.
  const shadeCounts = { DEM: 0, REP: 0 };
  const rows = pm.odds.map((o, i) => {
    const pct = o.probability * 100;
    const family = partyColorFamily(o.party);
    let color = colorByName[o.candidate_name];
    if (!color) {
      if (pm.election_type === "PRIMARY" && (family === "DEM" || family === "REP")) {
        const shades = family === "DEM" ? DEM_SHADES : REP_SHADES;
        color = shades[shadeCounts[family]++ % shades.length];
      } else if (pm.election_type === "GENERAL" && PARTY_HEX[family]) {
        color = PARTY_HEX[family];
      } else {
        color = PALETTE[i % PALETTE.length];
      }
    }
    const partyLabel = abbreviateParty(o.party);
    const photo = candidatePhotoHtml(o, color);
    return `
      <div class="poll-bar-row">
        <div class="poll-bar-label">${photo}<span>${pollEsc(o.candidate_name)}${partyLabel ? ` (${pollEsc(partyLabel)})` : ""}</span></div>
        <div class="poll-bar-track">
          <div class="poll-bar-track-bg"><div class="poll-bar-fill" style="width: ${pct.toFixed(2)}%; background: ${color}"></div></div>
          <div class="poll-bar-pct">${pct.toFixed(2)}%</div>
        </div>
      </div>
    `;
  }).join("");
  kalshiEl.classList.remove("hint");
  kalshiEl.innerHTML = `
    ${rows}
    <div class="reporting">Live odds from ${pollSafeUrl(pm.event_url) ? `<a href="${pollSafeUrl(pm.event_url)}" target="_blank" rel="noopener noreferrer">Kalshi</a>` : "Kalshi"} — refreshed on every page load.</div>
  `;
}

function renderKalshiTrend(pm, colorByName) {
  if (!kalshiTrendEl) return;
  if (!pm || !pm.available || !pm.points || pm.points.length < 2) {
    kalshiTrendEl.innerHTML = '<p class="hint">Not enough Kalshi price history yet for a trend line.</p>';
    return;
  }
  const series = pm.series.map((s, i) => ({
    key: s.name,
    label: s.name,
    color: colorByName[s.name] || PARTY_HEX[partyColorFamily(s.party)] || PALETTE[i % PALETTE.length],
  }));
  drawTrendChart(kalshiTrendEl, series, pm.points, {
    title: `${config.pageTitle} — Kalshi`,
    electionDateIso: pm.election_date,
    yAxisLabel: "Implied Win Probability",
    tooltipValueLabel: (v) => `${(v * 100).toFixed(2)}%`,
  });
}

// ---------- aggregate bar chart (same markup/classes as the map sidebar's
// pollBarRowHtml in map_app.js -- same look, just on its own page) ----------

// Hover text for a candidate's +/-: the whole margin and what it is made of (sampling error of the averaged polls, plus the error polls share and averaging cannot remove).
function moeTitle(c) {
  if (c.margin_detail) return c.margin_detail; // a country's own explanation (e.g. Brazil: sampling plus poll-to-poll disagreement)
  const pts = (v) => `${(v * 100).toFixed(2)}`;
  if (c.margin_systematic != null && c.margin_sampling != null) {
    return `95% margin of error: +/-${pts(c.margin_of_error)} points = sampling +/-${pts(c.margin_sampling)} combined with the historical miss of poll averages +/-${pts(c.margin_systematic)}`;
  }
  return `95% margin of error: +/-${pts(c.margin_of_error)} points (sampling only)`;
}

function barRowHtml(c, colorByName) {
  const pct = c.avg_pct * 100;
  const partyLabel = abbreviateParty(c.party);
  const photo = candidatePhotoHtml(c, colorByName[c.name]);
  return `
        <div class="poll-bar-row">
          <div class="poll-bar-label">${photo}<span>${pollEsc(c.name)}${partyLabel ? ` (${pollEsc(partyLabel)})` : ""}</span></div>
          <div class="poll-bar-track">
            <div class="poll-bar-track-bg"><div class="poll-bar-fill" style="width: ${pct.toFixed(2)}%; background: ${colorByName[c.name]}"></div></div>
            <div class="poll-bar-pct">${c.advanced ? '<span class="poll-advanced-badge">Advanced</span> ' : ""}${pct.toFixed(2)}%${c.margin_of_error != null ? ` <span class="poll-moe" title="${moeTitle(c)}">&plusmn;${(c.margin_of_error * 100).toFixed(2)}</span>` : ""}</div>
          </div>
        </div>
      `;
}

// A candidate on the ballot that no poll asked about (Alaska's top-four primary and general election): listed with no number, never a made-up one.
function unpolledRowHtml(c, colorByName) {
  const partyLabel = abbreviateParty(c.party);
  const photo = candidatePhotoHtml(c, colorByName[c.name]);
  return `
        <div class="poll-bar-row unpolled">
          <div class="poll-bar-label">${photo}<span>${pollEsc(c.name)}${partyLabel ? ` (${pollEsc(partyLabel)})` : ""}</span></div>
          <div class="poll-bar-track">
            <div class="poll-bar-track-bg"></div>
            <div class="poll-bar-pct">${c.withdrawn ? '<span class="poll-advanced-badge withdrew">Withdrew</span> ' : c.advanced ? '<span class="poll-advanced-badge">Advanced</span> ' : ""}not polled</div>
          </div>
        </div>
      `;
}

function renderBars(data, colorByName) {
  const latest = fmtDate(data.latest_field_end_date);
  // A ranked-choice race's bars are the head-to-head of its final round (Peltola vs Sullivan), each candidate once; the rounds and the whole first-choice field are in the tables below.
  if ((data.final_round || []).length) {
    barsEl.innerHTML = `
      <h3 class="poll-round-heading">Ranked-choice final round (head to head)</h3>${data.final_round.map((c) => barRowHtml(c, colorByName)).join("")}
      <div class="reporting">Average of ${data.n_polls} poll${data.n_polls === 1 ? "" : "s"} — latest field date ${latest}.</div>`;
    return;
  }
  barsEl.innerHTML = `
    ${data.candidates.map((c) => barRowHtml(c, colorByName)).join("")}
    ${(data.unpolled_candidates || []).map((c) => unpolledRowHtml(c, colorByName)).join("")}
    <div class="reporting">Average of ${data.n_polls} poll${data.n_polls === 1 ? "" : "s"} — latest field date ${latest}.${pollUnitSeats ? " Shares are each party's share of the 120 seats." : ""}</div>
  `;
}

// ---------- individual-polls table ----------

// Modeled on Wikipedia's "Aggregate polls" table style (sortable headers,
// party-tinted leader cell + margin), but built from the INDIVIDUAL polls
// that feed this app's own aggregate rather than other sites' aggregates --
// see average_polling in polling_service.py, the same computation already
// backing the bar chart above.
function isTie(margin) {
  return Math.round(Math.abs(margin) * 1000) === 0; // under 0.05 percentage points
}

// `partialRelease`: the pollster published only some candidates' figures, so what is missing is not "Other/Undecided" and no margin can be worked out.
function rowMetrics(responses, candidateNames, partialRelease) {
  const namedSum = candidateNames.reduce((s, n) => s + (responses[n] || 0), 0);
  const otherUndecided = Math.max(0, 1 - namedSum);
  const ranked = candidateNames.map((n) => [n, responses[n] || 0]).sort((a, b) => b[1] - a[1]);
  const margin = ranked.length >= 2 ? ranked[0][1] - ranked[1][1] : null;
  // A margin that rounds to 0.0 points is a tie: nobody leads, so nobody is highlighted and the margin reads "Tie" instead of "Name +0.0".
  const tie = margin != null && isTie(margin);
  const leader = ranked.length && !tie ? ranked[0][0] : null;
  if (partialRelease) return { leader, margin: null, tie: false, otherUndecided: null };
  return { leader, margin, tie, otherUndecided };
}

function leaderFamilyClass(name, partyByName) {
  const family = partyColorFamily(partyByName[name]);
  if (family === "DEM") return "leader-dem";
  if (family === "REP") return "leader-rep";
  if (family === "IND") return "leader-ind";
  if (SENTIMENT_HEX[name] === SENTIMENT_HEX.Approve) return "leader-positive";
  if (SENTIMENT_HEX[name] === SENTIMENT_HEX.Disapprove) return "leader-negative";
  if (NEUTRAL_LABELS.has(name)) return "leader-neutral";
  return "leader-other";
}

const SORT_STATE = { key: "date", dir: "desc" };

// The position of a ranked-choice poll's hypothetical round: ROUND_1 = 1, ROUND_2 = 2, FINAL_ROUND = 3 (the last round); 0 for an ordinary poll.
function rcvRoundIndex(stage) {
  if (stage === "FINAL_ROUND") return 3;
  const m = /^ROUND_(\d)$/.exec(stage || "");
  return m ? Number(m[1]) : 0;
}

// Pollster gets the lion's share (longest text, e.g. "Fox News (Beacon
// Research/Shaw & Co.)"); Date/Sample are short and fixed; everything else
// (candidate columns, Other/Undecided, Margin) splits what's left evenly --
// this is what table-layout:fixed actually needs to guarantee no
// horizontal overflow, regardless of how many candidates a given race has.
function colWidths(n, hasMoe, hasRound) {
  const pollster = 20, date = 10, sample = 10, moe = hasMoe ? 8 : 0, round = hasRound ? 9 : 0;
  const fixed = 3 + (hasMoe ? 1 : 0) + (hasRound ? 1 : 0);
  const restCount = Math.max(1, n - fixed);
  const restWidth = (100 - pollster - date - sample - moe - round) / restCount;
  return [pollster, date, sample, ...(hasMoe ? [moe] : []), ...(hasRound ? [round] : []), ...Array(restCount).fill(restWidth)];
}

// A table with many party columns (e.g. Spain's) gets pixel widths sized to its own
// content so every header and figure stays on one line: the pollster, date and sample
// columns take only what their text needs, and each party column fits its name plus the
// sort arrows. The table scrolls sideways if that is wider than the page.
const WIDE_TABLE_COLUMNS = 8;
const CHAR_PX = 7.7; // the table's monospace face at 0.8rem
function colWidthsPx(columns, rows) {
  const longestPollster = Math.max(...rows.map((r) => r.poll.pollster.length), "Pollster".length + 3);
  return columns.map((c, i) => {
    if (i === 0) return Math.min(longestPollster * CHAR_PX + 26, 280);
    if (i === 1) return "Oct 11, 2026".length * CHAR_PX + 20;
    if (i === 2) return 10.6 * CHAR_PX + 18; // e.g. "2,185 (LV)"
    if (c.key === "__round__") return "First choice".length * CHAR_PX + 18;
    if (c.key === "moe") return (c.label.length + 2.6) * CHAR_PX + 18; // header "MoE" and sort arrows on one line
    return Math.max(58, (c.label.length + 2.6) * CHAR_PX + 18);
  });
}

// `grouped` lays the table out like Wikipedia's ranked-choice polls: one block per poll (pollster, date, sample and margin of error stated once, spanning its rows) with a row for each
// "RCV round" -- first choice, round 1, round 2, final round. Sorting moves whole polls; a poll's rounds stay in order.
function renderTableInto(wrapEl, data, colorByName, grouped = false) {
  const sortState = { ...SORT_STATE };                                   // each table sorts on its own
  // Every candidate on the ballot gets a column: ones no poll asked about (Alaska's top-four primary and general) show dashes in every poll row.
  const tableCandidates = data.candidates.concat(data.unpolled_candidates || []);
  const candidateNames = tableCandidates.map((c) => c.name);
  const partyByName = {};
  tableCandidates.forEach((c) => { partyByName[c.name] = c.party; });
  // Skipped when one of the real candidate columns is itself already a
  // neutral/other bucket (e.g. the generic ballot's own explicit
  // "Other/Unsure" response) -- computing a synthetic residual on top of
  // that would just be the same concept shown twice.
  const showOtherUndecided = !data.is_blanket_primary && data.election_type === "GENERAL"
    && !candidateNames.some((n) => NEUTRAL_LABELS.has(n));

  const rows = data.polls.map((p) => {
    const m = rowMetrics(p.responses, candidateNames, p.partial_release);
    const round = p._rcvFirst ? 0 : rcvRoundIndex(p.rcv_stage);
    return { poll: p, round, ...m };
  });
  const roundLabel = (row) => (row.round === 0 ? "First choice" : row.round === 3 ? "Final round" : `Round ${row.round}`);
  const countedRows = grouped ? rows.filter((r) => r.round === 3) : rows;     // the average margin is of the final round

  // Each poll's own 95% margin of error (from its sample size), when the API supplies one (U.S. polls).
  const hasMoe = data.polls.some((p) => p.margin_of_error != null);
  const columns = [
    { key: "pollster", label: "Pollster" },
    { key: "date", label: "Date" },
    { key: "sample", label: "Sample" },
    ...(hasMoe ? [{ key: "moe", label: "MoE", title: "Margin of error (95%)" }] : []),
    ...(grouped ? [{ key: "__round__", label: "RCV round" }] : []),
    ...candidateNames.map((n) => ({ key: n, label: n })),
    ...(showOtherUndecided ? [{ key: "__other__", label: "Other/Undecided" }] : []),
    { key: "margin", label: "Margin" },
  ];

  function sortValue(row, key) {
    if (key === "pollster") return row.poll.pollster.toLowerCase();
    if (key === "date") return `${row.poll.field_end_date}|${3 - rcvRoundIndex(row.poll.rcv_stage)}`;       // a poll's rounds stay together, round 1 first when newest-first
    if (key === "sample") return row.poll.sample_size || 0;
    if (key === "moe") return row.poll.margin_of_error == null ? -1 : row.poll.margin_of_error;
    if (key === "__other__") return row.otherUndecided;
    if (key === "margin") return row.margin == null ? -1 : row.margin;
    return row.poll.responses[key] || 0;
  }

  function draw() {
    const compare = (a, b) => {
      const av = sortValue(a, sortState.key);
      const bv = sortValue(b, sortState.key);
      const cmp = av < bv ? -1 : av > bv ? 1 : 0;
      return sortState.dir === "asc" ? cmp : -cmp;
    };
    let sorted;
    const startsGroup = new Set();
    const groupSize = new Map();
    if (grouped) {
      const groups = new Map();
      rows.forEach((r) => {
        const k = `${r.poll.pollster}|${r.poll.field_end_date}`;
        if (!groups.has(k)) groups.set(k, []);
        groups.get(k).push(r);
      });
      const ordered = [...groups.values()].map((g) => g.sort((a, b) => a.round - b.round));
      ordered.sort((ga, gb) => compare(ga[ga.length - 1], gb[gb.length - 1]));   // by each poll's final round
      ordered.forEach((g) => { startsGroup.add(g[0]); groupSize.set(g[0], g.length); });
      sorted = ordered.flat();
    } else {
      sorted = rows.slice().sort(compare);
    }

    const bodyRows = sorted.map((row) => {
      const p = row.poll;
      const stageTag = p.not_averaged ? "<br>(not averaged)" : grouped ? "" : p.rcv_stage === "FINAL_ROUND" ? " (final round)" : p.rcv_stage === "FIRST_CHOICE" ? " (first choice)" : /^ROUND_\d$/.test(p.rcv_stage || "") ? ` (round ${p.rcv_stage.slice(-1)})` : "";
      const pollsterLink = pollSafeUrl(p.source_url);
      const pollsterCell = pollsterLink
        ? `<a href="${pollsterLink}" target="_blank" rel="noopener noreferrer">${pollEsc(p.pollster)}</a>${stageTag}`
        : `${pollEsc(p.pollster)}${stageTag}`;
      const sample = p.sample_size
        ? `${p.sample_size.toLocaleString()}${p.population ? ` (${pollEsc(p.population)})` : ""}`
        : "—";
      const moeCell = hasMoe ? `<td class="poll-moe-cell">${p.margin_of_error == null ? "—" : `&plusmn;${(p.margin_of_error * 100).toFixed(2)}`}</td>` : "";
      const candCells = candidateNames.map((name) => {
        const cls = row.leader === name ? leaderFamilyClass(name, partyByName) : "";
        return `<td class="${cls}">${fmtPct(p.responses[name])}</td>`;
      }).join("");
      const otherCell = showOtherUndecided ? `<td>${fmtPct(row.otherUndecided)}</td>` : "";
      const marginCell = row.margin == null
        ? `<td>—</td>`
        : row.tie
        ? `<td>Tie</td>`
        : `<td class="${leaderFamilyClass(row.leader, partyByName)}">${pollEsc(lastName(row.leader))}<br>+${(row.margin * 100).toFixed(2)}</td>`;
      if (grouped) {
        const span = ` rowspan="${groupSize.get(row)}"`;
        const lead = startsGroup.has(row)
          ? `<td${span}>${pollsterCell}</td><td${span}>${fmtDate(p.field_end_date)}</td><td${span}>${sample}</td>${hasMoe ? moeCell.replace("<td ", `<td${span} `) : ""}`
          : "";
        return `<tr class="${startsGroup.has(row) ? "poll-group-start" : ""}">${lead}<td class="poll-round-cell">${roundLabel(row)}</td>${candCells}${otherCell}${marginCell}</tr>`;
      }
      return `<tr><td>${pollsterCell}</td><td>${fmtDate(p.field_end_date)}</td><td>${sample}</td>${moeCell}${candCells}${otherCell}${marginCell}</tr>`;
    }).join("");

    // Average margin of victory across all polls -- the mean of each
    // individual poll's OWN top-two margin (not the difference of the
    // already-averaged toplines above), so it's a real function of "all
    // the polls" even on the rare race where different polls disagree on
    // who's even in 2nd place. Per-candidate averages reuse the same
    // aggregate already computed for the bar chart, for consistency.
    const margins = countedRows.map((r) => r.margin).filter((m) => m != null);
    const avgMargin = margins.length ? margins.reduce((s, m) => s + m, 0) / margins.length : null;
    const leaderCounts = {};
    countedRows.forEach((r) => { if (r.leader) leaderCounts[r.leader] = (leaderCounts[r.leader] || 0) + 1; });
    const avgTie = avgMargin != null && isTie(avgMargin);
    const topLeader = avgTie ? null : Object.keys(leaderCounts).sort((a, b) => leaderCounts[b] - leaderCounts[a])[0] || null;
    const avgCandCells = candidateNames.map((name) => {
      const cand = (data.averages || data.candidates).find((c) => c.name === name);
      const cls = name === topLeader ? leaderFamilyClass(name, partyByName) : "";
      return `<td class="${cls}"><strong>${fmtPct(cand ? cand.avg_pct : null)}</strong></td>`;
    }).join("");
    const residualRows = countedRows.filter((r) => r.otherUndecided != null && !r.poll.not_averaged);
    const avgOtherCell = showOtherUndecided
      ? `<td>${fmtPct(residualRows.length ? residualRows.reduce((s, r) => s + r.otherUndecided, 0) / residualRows.length : null)}</td>`
      : "";
    const avgMarginCell = avgMargin == null
      ? `<td>—</td>`
      : avgTie
      ? `<td><strong>Tie</strong></td>`
      : `<td class="${leaderFamilyClass(topLeader, partyByName)}"><strong>${pollEsc(lastName(topLeader))}<br>+${(avgMargin * 100).toFixed(2)}</strong></td>`;

    // The average of the polls' own margins (what each poll alone would carry); the bars above carry the margin of the AVERAGE, which also includes the error polls share.
    const moes = data.polls.map((p) => p.margin_of_error).filter((m) => m != null);
    const avgMoe = moes.length ? moes.reduce((t, m) => t + m, 0) / moes.length : null;
    const wide = columns.length > WIDE_TABLE_COLUMNS;
    const px = wide ? colWidthsPx(columns, rows) : null;
    wrapEl.innerHTML = `
      <table class="race-polling-table sortable${hasMoe ? " race-polling-table-moe" : ""}${wide ? " race-polling-table-wide" : ""}"${wide ? ` style="min-width:${px.reduce((a, b) => a + b, 0)}px"` : ""}>
        <colgroup>${wide ? px.map((w) => `<col style="width:${w}px">`).join("") : colWidths(columns.length, hasMoe, grouped).map((w) => `<col style="width:${w}%">`).join("")}</colgroup>
        <thead>
          <tr>
            ${columns.map((c) => c.key === "__round__" ? `<th>${pollEsc(c.label)}</th>` : `
              <th data-sort-key="${pollEsc(c.key)}"${c.title ? ` title="${pollEsc(c.title)}"` : ""} class="${c.key === "moe" ? "poll-moe-cell " : ""}${sortState.key === c.key ? `sorted-${sortState.dir}` : ""}">${pollEsc(c.label)}</th>
            `).join("")}
          </tr>
        </thead>
        <tbody>${bodyRows}</tbody>
        <tfoot>
          <tr class="race-polling-average-row">
            <td colspan="3"><strong>${data.averageLabel || "Average"}</strong></td>
            ${hasMoe ? `<td class="poll-moe-cell"><strong>${avgMoe == null ? "—" : `&plusmn;${(avgMoe * 100).toFixed(2)}`}</strong></td>` : ""}
            ${grouped ? "<td>Final round</td>" : ""}
            ${avgCandCells}
            ${avgOtherCell}
            ${avgMarginCell}
          </tr>
        </tfoot>
      </table>
    `;

    wrapEl.querySelectorAll("th[data-sort-key]").forEach((th) => {
      th.addEventListener("click", () => {
        const key = th.dataset.sortKey;
        sortState.dir = sortState.key === key && sortState.dir === "desc" ? "asc" : "desc";
        sortState.key = key;
        draw();
      });
    });
  }

  draw();
}


// Alaska's general election is ranked-choice: its polls are shown in two tables -- the first-past-the-post polls (each voter's first choice, the whole field) and the ranked-choice polls (the
// final round after the lowest candidates are eliminated and their ballots reallocated) -- never one mixed list. A race with no ranked-choice polls keeps its single table.
function renderTable(data, colorByName) {
  const isRcvRow = (p) => rcvRoundIndex(p.rcv_stage) > 0;
  const rcvPolls = data.polls.filter(isRcvRow);
  if (!rcvPolls.length || rcvPolls.length === data.polls.length || !(data.final_round || []).length) {
    renderTableInto(tableWrapEl, data, colorByName);
    return;
  }
  const firstPolls = data.polls.filter((p) => !isRcvRow(p));
  // Each ranked-choice poll's block opens with its first-choice row (Wikipedia's "BA" row), then its rounds.
  const rcvKeys = new Set(rcvPolls.map((p) => `${p.pollster}|${p.field_end_date}`));
  const firstChoiceRows = firstPolls.filter((p) => rcvKeys.has(`${p.pollster}|${p.field_end_date}`)).map((p) => ({ ...p, _rcvFirst: true }));
  tableWrapEl.innerHTML = `
    <h3 class="poll-round-heading">First-past-the-post polls <span class="hint">(first choices, whole field)</span></h3>
    <div id="race-polling-table-fptp"></div>
    <h3 class="poll-round-heading">Ranked-choice polls <span class="hint">(every hypothetical round of each poll, down to the final round)</span></h3>
    <div id="race-polling-table-rcv"></div>`;
  renderTableInto(document.getElementById("race-polling-table-fptp"), { ...data, polls: firstPolls }, colorByName);
  // Every candidate gets a column (the early rounds still carry the minor candidates); the footer averages the final round.
  renderTableInto(document.getElementById("race-polling-table-rcv"), { ...data, polls: firstChoiceRows.concat(rcvPolls), unpolled_candidates: [], averages: data.final_round, averageLabel: "Average" }, colorByName, true);
}

// ---------- trend-over-time chart (same shape/behavior as the map
// sidebar's renderPollingTrendChart in map_app.js, adapted to run without
// that file's map-specific globals) ----------

const POLLING_TREND_START = new Date(2026, 0, 1);
const OTHER_COLOR = "#7b52ab";

function buildTrendSeries(data, colorByName) {
  const polls = (data.polls || [])
    .filter((p) => p.field_end_date >= "2026-01-01" && rcvRoundIndex(p.rcv_stage) === 0 && !p.not_averaged)     // a poll of a different race is no part of this one's trend
    .sort((a, b) => a.field_end_date.localeCompare(b.field_end_date));

  // The Democrat / Republican / rest shape is for U.S. races that have one of the two: elsewhere it drew nothing but a flat "Other/Undecided" line.
  const twoParty = !config.countryApiUrl && data.candidates.some((c) => ["DEM", "REP"].includes(partyColorFamily(c.party)));
  if (twoParty && !data.is_blanket_primary && data.election_type === "GENERAL" && !isYesNoMeasure(data)) {
    const dem = data.candidates.find((c) => partyColorFamily(c.party) === "DEM");
    const rep = data.candidates.find((c) => partyColorFamily(c.party) === "REP");
    // Only a candidate who already has real, individually-tracked polling
    // (i.e. appears in data.candidates at all) gets their own line here --
    // a "major" independent by construction, never every minor/write-in
    // independent, which still folds into Other/Undecided below.
    const ind = data.candidates.find((c) => partyColorFamily(c.party) === "IND");
    const series = [];
    if (dem) series.push({ key: dem.name, label: dem.name, color: PARTY_HEX.DEM });
    if (rep) series.push({ key: rep.name, label: rep.name, color: PARTY_HEX.REP });
    if (ind) series.push({ key: ind.name, label: ind.name, color: PARTY_HEX.IND });
    series.push({ key: "__other__", label: "Other/Undecided", color: OTHER_COLOR });

    const points = polls.map((p) => {
      const demPct = dem ? (p.responses[dem.name] || 0) : 0;
      const repPct = rep ? (p.responses[rep.name] || 0) : 0;
      const indPct = ind ? (p.responses[ind.name] || 0) : 0;
      let namedOtherPct = 0;
      Object.keys(p.responses).forEach((name) => {
        if (name !== (dem && dem.name) && name !== (rep && rep.name) && name !== (ind && ind.name)) namedOtherPct += p.responses[name];
      });
      const undecidedPct = Math.max(0, 1 - demPct - repPct - indPct - namedOtherPct);
      return {
        date: p.field_end_date,
        values: {
          [dem ? dem.name : "__dem__"]: demPct,
          [rep ? rep.name : "__rep__"]: repPct,
          ...(ind ? { [ind.name]: indPct } : {}),
          __other__: namedOtherPct + undecidedPct,
        },
      };
    });
    return { series, points };
  }

  const series = data.candidates.map((c) => ({ key: c.name, label: c.name, color: colorByName[c.name] || OTHER_COLOR }));
  const points = polls.map((p) => ({ date: p.field_end_date, values: { ...p.responses } }));
  return { series, points };
}

function renderTrend(data, colorByName) {
  const { series, points } = buildTrendSeries(data, colorByName);
  if (points.length < 2) {
    trendEl.innerHTML = '<p class="hint">Not enough dated polls since Jan 1, 2026 yet for a trend line.</p>';
    return;
  }
  drawTrendChart(trendEl, series, points, {
    title: config.pageTitle,
    electionDateIso: data.election_date,
    yAxisLabel: "Percentage Support",
    tooltipValueLabel: (v) => `${(v * 100).toFixed(2)}%`,
    regression: true,
  });
}

// ---------- local linear regression for the polling trend ----------
// Every poll is plotted as its own dot, and the line is a locally weighted
// linear regression through all of them: at each day, a straight line is fit
// to the polls around that day (nearer polls weigh more, tricube kernel) and
// the line's value and slope there are what is drawn/reported. Where polls are
// sparse the window widens, so a gap with no polling is bridged by the fit
// through the polls on either side instead of a connect-the-dots segment.
const REGRESSION_MIN_BANDWIDTH_DAYS = 14;
const REGRESSION_NEIGHBOUR_FRACTION = 0.35;
const REGRESSION_RIDGE = 0.08;    // share of the squared window width added to the x-spread when fitting the slope (see localLinearFit)

// xs: days (numbers), ys: values (0..1). Returns {value, slope} at x0, slope per day.
function localLinearFit(xs, ys, x0) {
  const n = xs.length;
  if (n === 0) return null;
  if (n === 1) return { value: ys[0], slope: 0 };
  const k = Math.min(n, Math.max(6, Math.ceil(n * REGRESSION_NEIGHBOUR_FRACTION)));
  const dists = xs.map((x) => Math.abs(x - x0)).sort((a, b) => a - b);
  // 1.25x the k-th neighbour's distance (not 1.0x): at exactly 1.0x the k-th poll's tricube weight is zero, so with few polls the fit lost its farthest poll and the curve stepped
  // abruptly halfway across a gap; this way the k nearest polls always weigh in and the curve moves continuously.
  const h = Math.max(dists[k - 1] * 1.25, REGRESSION_MIN_BANDWIDTH_DAYS);
  let sw = 0, swx = 0, swy = 0, swxx = 0, swxy = 0, lo = Infinity, hi = -Infinity;
  for (let i = 0; i < n; i++) {
    const u = Math.abs(xs[i] - x0) / h;
    if (u >= 1) continue;
    const w = Math.pow(1 - Math.pow(u, 3), 3);
    const dx = xs[i] - x0;
    sw += w; swx += w * dx; swy += w * ys[i]; swxx += w * dx * dx; swxy += w * dx * ys[i];
    if (w > 1e-6) { lo = Math.min(lo, ys[i]); hi = Math.max(hi, ys[i]); }
  }
  if (sw <= 1e-9) {
    // no poll inside the window: fall back to the nearest poll, flat
    let best = 0;
    for (let i = 1; i < n; i++) if (Math.abs(xs[i] - x0) < Math.abs(xs[best] - x0)) best = i;
    return { value: ys[best], slope: 0 };
  }
  // The slope is ridge-regularised: a tiny-weight window whose polls sit almost on one date (two polls the same day, or a poll just inside the window's edge) has almost no
  // spread in x, and an unregularised fit would turn that into a huge slope and a spike far outside the polls themselves. Shrinking the spread term by a fraction of the window
  // keeps the slope bounded and the curve smooth; the value is then held inside the range of the polls that actually weigh in, so the line can never leave the data.
  const meanDx = swx / sw;
  const varDx = swxx / sw - meanDx * meanDx;
  const cov = swxy / sw - meanDx * (swy / sw);
  const slope = cov / (Math.max(0, varDx) + REGRESSION_RIDGE * h * h);
  const value = swy / sw - slope * meanDx;
  return { value: Math.min(hi, Math.max(lo, value)), slope };
}

// Generic date/value line chart -- built for the polling trend above, and
// reused as-is by renderKalshiTrend below (see race_polling.js's
// Kalshi section) so both charts share one hover/tooltip/axis
// implementation rather than two near-identical copies of the same D3 code.
// `series`: [{key, label, color}]. `points`: [{date: "YYYY-MM-DD", values: {key: 0..1}}].
function drawTrendChart(container, series, points, opts) {
  const { title, electionDateIso, yAxisLabel, tooltipValueLabel } = opts;

  const today = new Date();
  const electionDate = electionDateIso ? new Date(`${electionDateIso}T00:00:00`) : today;
  const end = electionDate < today ? electionDate : today;
  const parseDate = (s) => new Date(`${s}T00:00:00`);
  const start = parseDate(points[0].date) < POLLING_TREND_START ? POLLING_TREND_START : parseDate(points[0].date);

  const width = Math.max(container.clientWidth || 600, 300);
  const height = 340;
  const margin = { top: 20, right: 20, bottom: 34, left: 50 };

  const x = d3.scaleTime().domain([start, end]).range([margin.left, width - margin.right]);

  let allVals = [];
  points.forEach((pt) => series.forEach((s) => { if (pt.values[s.key] !== undefined) allVals.push(pt.values[s.key] * 100); }));
  if (!allVals.length) allVals = [0, 100];
  const yPad = 4;
  const yMin = Math.max(0, Math.min(...allVals) - yPad);
  const yMax = Math.min(100, Math.max(...allVals) + yPad);
  const y = d3.scaleLinear().domain([yMin, yMax]).nice().range([height - margin.bottom, margin.top]);

  d3.select(container).append("div").attr("class", "trend-title").text(title);

  const legend = d3.select(container).append("div").attr("class", "trend-legend");
  series.forEach((s) => {
    const item = legend.append("span").attr("class", "trend-legend-item");
    const icon = item.append("svg").attr("class", "trend-legend-icon").attr("width", 20).attr("height", 10);
    icon.append("line").attr("x1", 1).attr("x2", 19).attr("y1", 5).attr("y2", 5).attr("stroke", s.color).attr("stroke-width", 2);
    icon.append("circle").attr("cx", 10).attr("cy", 5).attr("r", 3.5).attr("fill", s.color);
    item.append("span").text(s.label);
  });

  const svg = d3.select(container).append("svg").attr("width", width).attr("height", height + 40);

  svg.append("g").attr("class", "trend-grid").selectAll("line")
    .data(y.ticks(5)).join("line")
    .attr("x1", margin.left).attr("x2", width - margin.right)
    .attr("y1", (d) => y(d)).attr("y2", (d) => y(d));

  svg.append("g").attr("class", "trend-axis")
    .attr("transform", `translate(0,${height - margin.bottom})`)
    .call(d3.axisBottom(x).ticks(Math.min(8, points.length)).tickFormat(d3.timeFormat("%b %-d")));

  svg.append("g").attr("class", "trend-axis")
    .attr("transform", `translate(${margin.left},0)`)
    .call(d3.axisLeft(y).ticks(5).tickFormat((d) => `${d}%`));

  svg.append("text")
    .attr("class", "trend-axis-label")
    .attr("transform", `translate(14,${margin.top + (height - margin.bottom - margin.top) / 2}) rotate(-90)`)
    .attr("text-anchor", "middle")
    .text(yAxisLabel);

  const line = d3.line()
    .defined((d) => d.value !== undefined)
    .x((d) => x(parseDate(d.date)))
    .y((d) => y(d.value * 100))
    .curve(d3.curveMonotoneX);

  const DAY_MS = 86400000;
  const toDay = (d) => d.getTime() / DAY_MS;
  // Per series (regression mode): poll days/values and a fitted-line evaluator.
  const regressionBySeries = {};

  series.forEach((s) => {
    const seriesPoints = points.map((pt) => ({ date: pt.date, value: pt.values[s.key] })).filter((d) => d.value !== undefined);
    if (opts.regression) {
      if (!seriesPoints.length) return;
      const xs = seriesPoints.map((d) => toDay(parseDate(d.date)));
      const ys = seriesPoints.map((d) => d.value);
      const firstDay = Math.min(...xs);
      const lastDay = Math.max(...xs);
      regressionBySeries[s.key] = { xs, ys, firstDay, lastDay };
      // every poll as its own dot
      svg.selectAll(null).data(seriesPoints).enter().append("circle")
        .attr("class", "trend-dot trend-dot-poll")
        .attr("cx", (d) => x(parseDate(d.date))).attr("cy", (d) => y(d.value * 100))
        .attr("r", 3).attr("fill", s.color);
      if (seriesPoints.length < 2) return;
      // fitted line, one value per day: solid across the polled period, dashed
      // where it runs on past the last poll (or back before the first)
      const fromDay = Math.floor(Math.max(toDay(start), firstDay));
      const toDayEnd = Math.floor(toDay(end));
      const fitted = [];
      for (let day = fromDay; day <= toDayEnd; day++) {
        const f = localLinearFit(xs, ys, day);
        if (f) fitted.push({ date: new Date(day * DAY_MS), value: f.value, projected: day > lastDay });
      }
      const fitLine = d3.line().x((d) => x(d.date)).y((d) => y(d.value * 100));
      const solid = fitted.filter((d) => !d.projected);
      const projected = fitted.filter((d, i) => d.projected || (i > 0 && fitted[i - 1] === solid[solid.length - 1]));
      if (solid.length > 1) svg.append("path").datum(solid).attr("class", "trend-line").attr("d", fitLine).attr("stroke", s.color);
      if (projected.length > 1) svg.append("path").datum(projected).attr("class", "trend-line trend-line-projected").attr("d", fitLine).attr("stroke", s.color);
      return;
    }
    if (seriesPoints.length < 2) return;
    svg.append("path").datum(seriesPoints).attr("class", "trend-line").attr("d", line).attr("stroke", s.color);
    svg.selectAll(null).data(seriesPoints).enter().append("circle")
      .attr("class", "trend-dot")
      .attr("cx", (d) => x(parseDate(d.date))).attr("cy", (d) => y(d.value * 100))
      .attr("r", 4).attr("fill", s.color);
  });

  if (opts.regression) {
    d3.select(container).append("div").attr("class", "hint trend-note").text(
      "Each dot is one poll. The line is a local regression (LOESS): at each date a straight line is fitted to the nearby polls, with closer polls weighted more, so the line bends with the data rather than being one straight line through all of them; it bridges gaps between polls and is dashed where it runs past the latest poll."
    );
  }

  const bisectDate = d3.bisector((d) => parseDate(d.date));
  function roundToDay(date) {
    const floor = new Date(date.getFullYear(), date.getMonth(), date.getDate());
    const next = new Date(floor);
    next.setDate(next.getDate() + 1);
    return (date - floor < next - date) ? floor : next;
  }
  function clampToDomain(date) {
    if (date < start) return start;
    if (date > end) return end;
    return date;
  }
  let markerDate = clampToDomain(roundToDay(end));

  const hoverLine = svg.append("line").attr("class", "trend-hover-line").attr("y1", margin.top).attr("y2", height - margin.bottom);

  function pointAsOf(date) {
    const i = bisectDate.right(points, date) - 1;
    return i >= 0 ? points[i] : null;
  }

  const tooltip = document.createElement("div");
  tooltip.className = "map-tooltip";
  document.body.appendChild(tooltip);

  function regressionTooltipHtml(asOfDate) {
    const fmt = d3.timeFormat("%b %-d, %Y");
    const day = Math.round(toDay(asOfDate));
    const rows = series
      .map((s) => {
        const reg = regressionBySeries[s.key];
        if (!reg) return "";
        const f = localLinearFit(reg.xs, reg.ys, day);
        if (!f) return "";
        const perWeek = f.slope * 7 * 100;
        const trend = Math.abs(perWeek) < 0.05 ? "flat" : `${perWeek > 0 ? "+" : "\u2212"}${Math.abs(perWeek).toFixed(2)} pts/week`;
        const swatch = `<span class="color-swatch" style="background:${s.color}"></span>`;
        const outside = day < reg.firstDay ? " (before first poll)" : "";          // past the last poll the line is dashed
        return `<div>${swatch}${pollEsc(s.label)}: ${tooltipValueLabel(f.value)}${outside} <span class="hint">trend ${trend}</span></div>`;
      })
      .join("");
    return `<strong>${fmt(asOfDate)}</strong><div class="tooltip-more">Regression fit</div>${rows}`;
  }

  function tooltipHtml(asOfDate, point) {
    if (opts.regression) return regressionTooltipHtml(asOfDate);
    const fmt = d3.timeFormat("%b %-d, %Y");
    if (!point) {
      return `<strong>${fmt(asOfDate)}</strong><div class="hint">No data yet as of this date.</div>`;
    }
    const pointDate = new Date(`${point.date}T00:00:00`);
    const rows = series
      .map((s) => {
        const v = point.values[s.key];
        if (v === undefined) return "";
        const swatch = `<span class="color-swatch" style="background:${s.color}"></span>`;
        return `<div>${swatch}${pollEsc(s.label)}: ${tooltipValueLabel(v)}</div>`;
      })
      .join("");
    const header = pointDate.getTime() === asOfDate.getTime()
      ? `<strong>${fmt(asOfDate)}</strong>`
      : `<strong>As of ${fmt(asOfDate)}</strong><div class="tooltip-more">Latest data: ${fmt(pointDate)}</div>`;
    return `${header}${rows}`;
  }

  function moveMarkerTo(mx) {
    markerDate = clampToDomain(roundToDay(x.invert(mx)));
    hoverLine.attr("x1", x(markerDate)).attr("x2", x(markerDate));
  }
  // Tooltip content is set BEFORE measuring its width, since the flip
  // decision below depends on how wide this particular date's content
  // happens to render.
  function positionTooltip(event) {
    tooltip.innerHTML = tooltipHtml(markerDate, pointAsOf(markerDate));
    const tooltipWidth = tooltip.offsetWidth;
    // Flips to the cursor's LEFT whenever placing it on the right would run
    // past the viewport edge, so the numbers are never clipped/hidden.
    const flipLeft = event.pageX + 12 + tooltipWidth > window.innerWidth;
    tooltip.style.left = flipLeft ? `${event.pageX - tooltipWidth - 12}px` : `${event.pageX + 12}px`;
    tooltip.style.top = `${event.pageY + 12}px`;
  }

  hoverLine.attr("x1", x(markerDate)).attr("x2", x(markerDate));

  function handleHover(event) {
    const [mx] = d3.pointer(event, this);
    moveMarkerTo(mx);
    tooltip.style.display = "block";
    positionTooltip(event);
  }

  svg.append("rect")
    .attr("class", "trend-hover-overlay")
    .attr("x", margin.left).attr("y", margin.top)
    .attr("width", Math.max(0, width - margin.left - margin.right))
    .attr("height", Math.max(0, height - margin.top - margin.bottom))
    .on("mouseenter", handleHover)
    .on("mousemove", handleHover)
    .on("mouseleave", () => { tooltip.style.display = "none"; });
}

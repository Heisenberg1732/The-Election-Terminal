// An election with CERTIFIED results, or whose posted U.S. figures are the authority's official final ones, has no count left to show: its maps lose the "Votes Left" shading and the count-progress blocks (the green bar, "X% Expected Vote In",
// "N Votes Left", and the same lines in hover boxes). Which elections are certified comes from the server (/api/certification, app/services/certification.py).
// U.S. certified races lose every such block, even where the figures held here stop short of the full count (owner, 2026-12-05). In other countries a block saying its own
// area is NOT fully counted is left on screen, so figures held only in part do not look complete.
// It works on whatever the page renders, so no map needs code of its own beyond naming its election in COUNTRY_ELECTIONS (a test fails when a country map has no entry).
// Loaded after map_app.js and relies on its globals.
(function () {
  "use strict";
  const HIDE = "certified-hide";
  const COMPLETE_AT = 99.5;
  const REFRESH_MS = 10 * 60 * 1000;
  const BARS = ".reporting-bar, .tooltip-reporting-bar";
  const LINES = ".reporting, .tooltip-reporting, .expected-votes-left, .tooltip-votes-left, .votes-left-detail, .tooltip-candidate, .tooltip-more";
  const SHARE_RE = /(\d+(?:\.\d+)?)\s*%\s*(?:(?:of [a-z ]{0,40}?)?(?:reporting|reported|counted)|(?:of (?:the )?)?expected|in\b)/gi;
  const UNITS_RE = /([\d,]+) of ([\d,]+) [a-z ]*?(?:reporting|reported|counted)/i;
  const LEFT_RE = /([\d,]+)\s+(?:expected |valid )?votes (?:estimated )?(?:remaining|left)/i;
  const TALLY_RE = /[\d,]+ reported votes\b/i;                    // "770,309 reported votes · 274 reporting municipalities"
  const DECLARED = "GBR:declared";            // a UK by-election's returning officer declares the certified result at the count itself

  const latest = (...keys) => {                // the last of an election's dates that has arrived (rounds), else the first
    const today = new Date().toISOString().slice(0, 10);
    return keys.filter((k) => k.slice(4) <= today).pop() || keys[0];
  };
  const classed = (name) => typeof appLayout !== "undefined" && appLayout.classList.contains(name);

  // activeCountryMap -> the election on screen, "ISO3:date". null: an election with no date yet (give it one here when it has results).
  const COUNTRY_ELECTIONS = {
    andorra: () => null,
    angola: () => (typeof angolaResults !== "undefined" && angolaResults?.electionDate ? `AGO:${angolaResults.electionDate}` : null),
    antigua: () => "ATG:2026-04-30",
    australia: () => (australiaYear === 2027 ? "AUS:2027-03-13" : australiaView !== "election" ? "AUS:2025-05-03" : australiaCode === "VIC" ? "AUS:2026-11-28" : "AUS:2026-03-21"),
    barbados: () => "BRB:2026-02-11",
    brazil: () => (brazilRound === "ROUND1" ? "BRA:2026-10-04" : "BRA:2026-10-25"),
    bulgaria: () => (bulgariaIsAssembly() ? "BGR:2026-04-19" : bulgariaRound === "ROUND1" ? "BGR:2026-10-25" : "BGR:2026-11-01"),
    canada: () => ({ british_columbia: "CAN:2026-10-24", quebec: "CAN:2026-10-05", alberta: "CAN:2026-10-19" }[currentCanadaProvinceId] || "CAN:2025-04-28"),
    colombia: () => (colombiaRound === "ROUND1" ? "COL:2026-05-31" : "COL:2026-06-21"),
    costarica: () => "CRI:2026-02-01",
    denmark: () => "DNK:2026-03-24",
    elsalvador: () => "SLV:2027-02-28",
    estonia: () => "EST:2027-03-07",
    faroe: () => "FRO:2026-03-26",
    france: () => latest("FRA:2027-04-11", "FRA:2027-04-25"),
    gambia: () => "GMB:2026-12-05",
    germany: () => (germanyView === "constituencies" && germanyDatesFor(germanyYear)[currentGermanyStateId] ? `DEU:${germanyDatesFor(germanyYear)[currentGermanyStateId]}` : germanyYear === 2027 ? "DEU:2027-09-26" : "DEU:2026-09-20"),
    hungary: () => "HUN:2026-04-12",
    iceland: () => "ISL:2026-08-29",
    israel: () => "ISR:2026-10-27",
    italy: () => null,
    japan: () => "JPN:2026-02-08",
    kazakhstan: () => "KAZ:2026-08-23",
    latvia: () => "LVA:2026-10-03",
    malta: () => "MLT:2026-05-30",
    mongolia: () => null,
    morocco: () => "MAR:2026-09-23",
    nepal: () => "NPL:2026-03-05",
    nigeria: () => "NGA:2027-01-16",
    nz: () => "NZL:2026-11-07",
    peru: () => (peruRound === "ROUND1" ? "PER:2026-04-12" : "PER:2026-06-07"),
    poland: () => null,
    portugal: () => (portugalRound === "ROUND1" ? "PRT:2026-01-18" : "PRT:2026-02-08"),
    russia: () => "RUS:2026-09-20",
    serbia: () => (serbiaOffice === "PRESIDENT" ? "SRB:2026-12-27" : "SRB:2026-10-25"),
    slovakia: () => "SVK:2027-09-25",
    slovenia: () => null,
    spain: () => "ESP:2026-11-29",
    sweden: () => "SWE:2026-09-13",
    switzerland: () => "CHE:2027-10-24",
    taiwan: () => "TWN:2026-11-28",
    thailand: () => "THA:2026-02-08",
    uk: () => (classed("uk-byelection-selected") ? DECLARED : classed("scotland-election-selected") || classed("senedd-election-selected") ? "GBR:2026-05-07" : "GBR:2024-07-04"),
  };

  let countries = new Set();
  const usNational = new Map();                // election year -> offices final nationwide (null while being read)
  let switchedAt = 0;
  const usStates = new Map();                  // "year:fips" -> {raceIds, offices, primaries} (null while being read)

  function countryKey() {
    if (!activeCountryMap || classed("national-shell-mode")) return null;
    // The upcoming-election maps (2027 on) carry their own dates.
    if (classed("legislative-mode")) { const ev = legislativeEventFor(activeCountryMap); return ev && ev.date ? `${ev.iso3}:${ev.date}` : null; }
    if (classed("presidential-mode") || classed("combined-mode")) {
      const ev = presidentialEventFor(activeCountryMap) || combinedEventFor(activeCountryMap);
      const dates = ev ? (ev.rounds || ev.offices || []).map((r) => r.date).filter(Boolean).sort() : [];
      return dates.length ? latest(...dates.map((d) => `${ev.iso3}:${d}`)) : null;
    }
    const own = COUNTRY_ELECTIONS[activeCountryMap];
    return own ? own() : null;
  }

  const usYear = () => (typeof usElectionYear === "undefined" ? 2026 : usElectionYear);      // every /api/ request then carries that year

  function usState(fips) {
    const key = `${usYear()}:${fips}`;
    if (!usStates.has(key)) {
      usStates.set(key, null);
      read(`/api/certification/states/${encodeURIComponent(fips)}`).then((data) => {
        if (!data) { usStates.delete(key); return; }
        usStates.set(key, { raceIds: new Set(data.raceIds), offices: new Set(data.offices), primaries: data.primaries });
        apply();
      });
    }
    return usStates.get(key);
  }

  function usViewCertified() {
    if (mode === "national") {
      if (!usNational.has(usYear())) refresh();
      return !!usNational.get(usYear())?.has(currentNationalOfficeType);
    }
    if (!currentStateFips) return false;
    const state = usState(String(currentStateFips));
    if (!state) return false;
    if (typeof sleg !== "undefined" && sleg.active && !sleg.districtId) return state.offices.has(sleg.chamber === "upper" ? "STATE_LEG_UPPER" : "STATE_LEG_LOWER");
    if (houseView === "districts") return currentHouseElectionType === "PRIMARY" ? state.primaries : state.offices.has(currentNationalOfficeType);
    if (stateHouseView === "districts") return state.offices.has("STATE_HOUSE");
    return selectedRaceId != null && state.raceIds.has(Number(selectedRaceId));
  }

  function viewCertified() {
    try {
      if (showingWorld || window.SwingMaps?.active) return false;
      if (mode !== "country") return usViewCertified();
      const key = countryKey();
      return key === DECLARED || countries.has(key);
    } catch (e) {
      return false;                            // a view this script cannot place keeps everything it shows
    }
  }

  const number = (text) => Number(text.replace(/,/g, ""));

  function isProgress(el) {
    if (el.matches(BARS)) return true;
    const text = el.textContent;
    SHARE_RE.lastIndex = 0;
    return SHARE_RE.test(text) || UNITS_RE.test(text) || LEFT_RE.test(text) || TALLY_RE.test(text);
  }

  // The progress blocks of one box, judged together: any share under COMPLETE_AT keeps them all; with no share at all, any vote still to be counted does.
  function incomplete(elements) {
    const shares = [];
    let left = 0;
    for (const el of elements) {
      if (el.matches(BARS)) continue;
      const text = el.textContent;
      for (const found of text.matchAll(SHARE_RE)) shares.push(Number(found[1]));
      const units = UNITS_RE.exec(text);
      if (units && number(units[2])) shares.push((100 * number(units[1])) / number(units[2]));
      const remaining = LEFT_RE.exec(text);
      if (remaining) left = Math.max(left, number(remaining[1]));
    }
    if (!shares.length) {
      for (const el of elements) {
        const fill = el.matches(BARS) && el.firstElementChild ? parseFloat(el.firstElementChild.style.width) : NaN;
        if (!Number.isNaN(fill)) shares.push(fill);
      }
    }
    return shares.length ? Math.min(...shares) < COMPLETE_AT : left > 0;
  }

  function apply() {
    const certified = viewCertified();
    const hide = new Set();
    let panelIncomplete = false;
    if (certified) {
      const boxes = new Map();
      document.querySelectorAll(`${BARS}, ${LINES}`).forEach((el) => {
        if (!isProgress(el)) return;
        const wrapper = el.closest(".nz-live-reporting, .aus-vote-progress");
        const box = (wrapper || el).parentElement;
        if (!boxes.has(box)) boxes.set(box, []);
        boxes.get(box).push(el);
      });
      const unitedStates = mode !== "country";
      boxes.forEach((elements, box) => {
        if (unitedStates || !incomplete(elements)) elements.forEach((el) => hide.add(el));
        else if (!box.closest(".map-tooltip") && box.getClientRects().length) panelIncomplete = true;
      });
    }
    const toggle = document.querySelector('#color-mode-toggle button[data-mode="VOTES_LEFT"]');
    if (toggle && certified && !panelIncomplete) hide.add(toggle);
    document.querySelectorAll(`.${HIDE}`).forEach((el) => { if (!hide.has(el)) el.classList.remove(HIDE); });
    hide.forEach((el) => el.classList.add(HIDE));
    if (toggle && hide.has(toggle) && countyColorMode === "VOTES_LEFT" && Date.now() - switchedAt > 2000) {      // never twice running: a click redraws, which calls this again
      switchedAt = Date.now();
      document.querySelector('#color-mode-toggle button[data-mode="MARGIN"]')?.click();
    }
  }

  function read(url) {
    return fetch(url).then((response) => (response.ok ? response.json() : null)).catch(() => null);
  }

  function refresh() {
    const year = usYear();
    if (!usNational.has(year)) usNational.set(year, null);
    return read("/api/certification").then((data) => {
      if (!data) return;
      countries = new Set(data.countries);
      usNational.clear();
      usNational.set(year, new Set(data.usNational));
      usStates.clear();
      apply();
    });
  }

  window.certifiedResults = { apply, refresh, isCertified: viewCertified, countryKey };
  new MutationObserver(apply).observe(document.documentElement, { childList: true, subtree: true });
  setInterval(refresh, REFRESH_MS);
  refresh();
})();

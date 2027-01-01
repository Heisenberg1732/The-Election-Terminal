// The note above an election's results, written as NBC News introduces a race: a headline and two or three plain sentences saying who is running, why the office is in play and what is
// at stake. It is behind a "Summary" line with an arrow, closed until the reader opens it (owner, 2026-12-05 and 2026-12-07), in a results sidebar and, where a map has none, over the map.
// The notes are app/static/data/election_backgrounds.json (ingestion/election_backgrounds/*.json, built by ingestion.build_election_backgrounds). They carry no links (owner, 2026-12-05);
// what each was written from stays in its ingestion file.
// Like certified_results.js, this works from what is on screen, so a map needs no code of its own beyond naming its election in COUNTRY_BACKGROUNDS (a test fails when a country map has
// no entry). A view with no note shows nothing. Loaded after map_app.js and relies on its globals.
(function () {
  "use strict";
  if (!document.getElementById("election-background")) return;

  const classed = (name) => typeof appLayout !== "undefined" && appLayout.classList.contains(name);
  const GERMAN_STATES = { DE1: "DEU-BW-2026", DEB: "DEU-RP-2026", DEE: "DEU-ST-2026", DE3: "DEU-BE-2026", DE8: "DEU-MV-2026",
    DEF: "DEU-SH-2027", DEC: "DEU-SL-2027", DEA: "DEU-NW-2027", DE5: "DEU-HB-2027", DE9: "DEU-NI-2027" };
  const CANADA_PROVINCES = { british_columbia: "CAN-BC-2026", quebec: "CAN-QC-2026", alberta: "CAN-AB-2026" };

  // activeCountryMap -> the note of the election on screen. null: no election to describe.
  const COUNTRY_BACKGROUNDS = {
    andorra: () => "AND-next",
    angola: () => "AGO-2027",
    antigua: () => "ATG-2026",
    australia: () => (australiaView !== "election" ? `AUS-${australiaYear}` : `AUS-${australiaCode}-${australiaYear}`),
    barbados: () => "BRB-2026",
    brazil: () => "BRA-2026",
    bulgaria: () => (bulgariaIsAssembly() ? "BGR-2026-assembly" : "BGR-2026-president"),
    canada: () => CANADA_PROVINCES[currentCanadaProvinceId] || (canadaMapType === "REFERENDUM" ? "CAN-AB-2026" : "CAN-2026"),
    colombia: () => "COL-2026",
    costarica: () => "CRI-2026",
    denmark: () => "DNK-2026",
    elsalvador: () => "SLV-2027",
    estonia: () => "EST-next",
    faroe: () => "FRO-2026",
    france: () => "FRA-2027",
    germany: () => (germanyView === "constituencies" && GERMAN_STATES[currentGermanyStateId]) || `DEU-${germanyYear}`,
    hungary: () => "HUN-2026",
    iceland: () => "ISL-2026",
    israel: () => "ISR-2026",
    italy: () => "ITA-next",
    japan: () => "JPN-2026",
    kazakhstan: () => "KAZ-2026",
    latvia: () => "LVA-2026",
    malta: () => "MLT-2026",
    mongolia: () => "MNG-next",
    morocco: () => "MAR-2026",
    nepal: () => "NPL-2026",
    nigeria: () => (nigeriaOffice === "PRESIDENT" ? "NGA-2027-president" : nigeriaOffice === "SENATE" ? "NGA-2027-senate" : "NGA-2027-house"),
    nz: () => "NZL-2026",
    peru: () => "PER-2026",
    poland: () => "POL-next",
    portugal: () => "PRT-2026",
    russia: () => "RUS-2026",
    serbia: () => (serbiaOffice === "PRESIDENT" ? "SRB-2026-president" : "SRB-2026-assembly"),
    slovakia: () => "SVK-next",
    slovenia: () => "SVN-next",
    spain: () => "ESP-2026",
    sweden: () => "SWE-2026",
    switzerland: () => "CHE-next",
    gambia: () => "GMB-2026",
    taiwan: () => "TWN-2026",
    thailand: () => "THA-2026",
    uk: () => (classed("uk-byelection-selected") ? "GBR-byelections" : classed("scotland-election-selected") ? "GBR-SCT-2026" : classed("senedd-election-selected") ? "GBR-WLS-2026" : "GBR-2024"),
  };

  // Maps that are tools rather than an election.
  const US_TOOL_MAPS = new Set(["SWING_MAP", "MARGIN_MAP", "VOTER_REGISTRATION", "EARLY_VOTE", "DEMOGRAPHIC_MAP", "LOCAL_ELECTIONS"]);
  const US_OFFICES = { STATE_HOUSE: "STATE_LEGISLATURE", STATE_LEGISLATIVE: "STATE_LEGISLATURE", LIEUTENANT_GOVERNOR: "STATEWIDE", ATTORNEY_GENERAL: "STATEWIDE", SECRETARY_OF_STATE: "STATEWIDE", OTHER_STATEWIDE: "STATEWIDE" };

  const inLegislature = () => typeof sleg !== "undefined" && sleg.active;

  // Is the list of contests on screen a primary one? A state has three General / Primary switches: the statewide list's, and the one a House district or a legislative district opens.
  function onPrimary() {
    if (mode !== "state") return false;
    if (inLegislature()) return !!sleg.districtId && currentHouseElectionType === "PRIMARY";
    if (houseView || stateHouseView) return (houseView === "district-counties" || stateHouseView === "district-detail") && currentHouseElectionType === "PRIMARY";
    // A nonpartisan city's first round is listed under General: the contest picked says which note applies.
    if (typeof nonpartisanCity === "function" && nonpartisanCity(currentStateFips)) return selectedRaceElectionType === "PRIMARY";
    return currentElectionType === "PRIMARY";
  }

  // The notes that fit a U.S. view, the closest first: this state's contest, else the same contest nationally. A primary has notes of its own and never reads the general election's.
  function usKeys() {
    if (US_TOOL_MAPS.has(currentNationalOfficeType)) return [];
    const year = typeof usElectionYear !== "undefined" ? usElectionYear : 2026;
    let office = currentNationalOfficeType;
    if (mode === "state") office = inLegislature() ? "STATE_LEGISLATURE" : houseView ? "HOUSE" : stateHouseView ? "STATE_HOUSE" : currentOfficeType;
    const primary = onPrimary();
    // A special election without a note of its own reads as the regular one, and an office without one reads as its group (statewide offices, the legislature).
    const offices = [...new Set([office, office.replace("_SPECIAL", ""), US_OFFICES[office.replace("_SPECIAL", "")] || office.replace("_SPECIAL", "")])];
    const named = offices.map((o) => (primary ? `${o}_PRIMARY` : o));
    const local = mode === "state" && currentStateFips ? named.map((o) => `US-${year}-${o}-${currentStateFips}`) : [];
    return local.concat(named.map((o) => `US-${year}-${o}`));
  }

  function viewKeys() {
    try {
      if (showingWorld || window.SwingMaps?.active || classed("national-shell-mode")) return [];
      if (mode !== "country") return usKeys();
      if (!activeCountryMap) return [];
      // The upcoming-election maps (2027 on) are named by their own manifest entry.
      if (classed("legislative-mode") || classed("presidential-mode") || classed("combined-mode")) {
        const event = classed("legislative-mode") ? legislativeEventFor(activeCountryMap) : presidentialEventFor(activeCountryMap) || combinedEventFor(activeCountryMap);
        if (!event) return [];
        // A chamber of a combined country has a note of its own; the President's is the country's.
        const chamber = classed("combined-chamber") ? `-${combinedOfficeOf(event).id}` : "";
        return [`EV-${event.key}${chamber}`];
      }
      const own = COUNTRY_BACKGROUNDS[activeCountryMap];
      return own ? [own()].filter(Boolean) : [];
    } catch (e) {
      return [];                               // a view this script cannot place shows no note
    }
  }

  let entries = null;
  let asked = false;

  function load() {
    if (asked) return;
    asked = true;
    fetch(staticDataUrl("election_backgrounds.json"))
      .then((response) => (response.ok ? response.json() : null))
      .then((data) => { if (data) { entries = data.entries; schedule(); } else asked = false; })
      .catch(() => { asked = false; });
  }

  function element(tag, className, text) {
    const node = document.createElement(tag);
    if (className) node.className = className;
    if (text) node.textContent = text;
    return node;
  }

  // Built node by node from text: nothing in the file is ever read as markup.
  function fill(box, entry) {
    box.querySelector(".election-background-body").replaceChildren(element("h4", "election-background-title", entry.title), element("p", "", entry.summary));
  }

  function show() {
    // A broadcast display shows the controller's copy of these boxes, open or closed as they are there.
    if (window.remoteSyncIsDisplay?.()) return;
    const inPanel = document.getElementById("election-background");
    const onMap = document.getElementById("election-background-map");
    const panel = document.getElementById("county-panel");
    if (!inPanel || !onMap || !panel) return;
    const keys = viewKeys();
    if (keys.length && !entries) load();
    const key = entries && keys.find((k) => entries[k]);
    // A view with no results sidebar of its own carries the note on the map instead; a sidebar the reader folded away stays folded away.
    const sidebar = getComputedStyle(panel).display !== "none" || classed("sidebar-right-collapsed");
    const used = key ? (sidebar ? inPanel : onMap) : null;
    [inPanel, onMap].forEach((box) => { if (box.hidden !== (box !== used)) box.hidden = box !== used; });
    if (!keys.length) [inPanel, onMap].forEach((box) => { delete box.dataset.key; });      // left the election: coming back finds it closed
    if (!used || used.dataset.key === key) return;
    used.dataset.key = key;
    used.open = false;                         // another election starts closed
    fill(used, entries[key]);
  }

  let waiting = false;
  function schedule() {
    if (waiting) return;
    waiting = true;
    requestAnimationFrame(() => { waiting = false; show(); });
  }

  window.electionBackground = { refresh: schedule, keys: viewKeys };
  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  new MutationObserver(schedule).observe(document.getElementById("app-layout"), { attributes: true, attributeFilter: ["class"] });
  schedule();
})();

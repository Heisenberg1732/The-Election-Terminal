// Narrow bridge into the existing map. No evaluation, new map implementation or
// synthesized result data; these are the same entry points the buttons use.
(function () {
  "use strict";
  const countryEntries = {
    USA: enterUnitedStatesFromWorld, GBR: enterUkFromWorld, PER: enterPeruFromWorld,
    COL: enterColombiaFromWorld, BRA: enterBrazilFromWorld, HUN: enterHungaryFromWorld,
    THA: enterThailandFromWorld, MLT: enterMaltaFromWorld, DNK: enterDenmarkFromWorld,
    FRO: enterFaroeFromWorld, JPN: enterJapanFromWorld, ISL: enterIcelandFromWorld,
    PRT: enterPortugalFromWorld, BRB: enterBarbadosFromWorld, CRI: enterCostaRicaFromWorld,
    NPL: enterNepalFromWorld, DEU: enterGermanyFromWorld,
    SWE: enterSwedenFromWorld, RUS: enterRussiaFromWorld, MAR: enterMoroccoFromWorld,
    ATG: enterAntiguaFromWorld, KAZ: enterKazakhstanFromWorld,
    ISR: enterIsraelFromWorld, NZL: enterNzFromWorld, ESP: enterSpainFromWorld,
    CAN: enterCanadaFromWorld, SRB: enterSerbiaFromWorld, GMB: enterGambiaFromWorld, AGO: enterAngolaFromWorld, NGA: enterNigeriaFromWorld, AUS: enterAustraliaFromWorld,
    FRA: enterFranceFromWorld, ITA: enterItalyFromWorld, POL: enterPolandFromWorld,
    SVK: enterSlovakiaFromWorld, AND: enterAndorraFromWorld, CHE: enterSwitzerlandFromWorld,
    SVN: enterSloveniaFromWorld, EST: enterEstoniaFromWorld, MNG: enterMongoliaFromWorld,
    SLV: enterElsalvadorFromWorld, LVA: enterLatviaFromWorld, BGR: enterBulgariaFromWorld,
  };
  const supportedOffices = new Set(["SENATE", "HOUSE", "HOUSE_SPECIAL", "GOVERNOR", "ATTORNEY_GENERAL", "LIEUTENANT_GOVERNOR", "SECRETARY_OF_STATE", "BALLOT_MEASURE", "STATE_LEGISLATIVE", "EARLY_VOTE", "VOTER_REGISTRATION", "DEMOGRAPHIC_MAP", "MARGIN_MAP", "SWING_MAP"]);
  function context() {
    if (showingWorld) return {year:worldYear,country_iso3:null,state_fips:null,office_type:null,race_id:null};
    if (mode === "country") {
      const match=Object.entries(countryEntries).find(([,fn]) => fn.name.replace(/^enter|FromWorld$/g,"").toLowerCase() === activeCountryMap);
      const event=[...LEGISLATIVE_EVENTS,...PRESIDENTIAL_EVENTS,...COMBINED_EVENTS].find(e => e.key === activeCountryMap);
      const shell=Object.entries(NATIONAL_SHELLS).find(([,entry]) => entry.key === activeCountryMap);
      return {year:worldYear,country_iso3:match?.[0] || event?.iso3 || shell?.[0] || null,state_fips:null,office_type:null,race_id:null};
    }
    return { year: usElectionYear, country_iso3:"USA", state_fips: sleg.active ? sleg.fips : currentStateFips || null,
      office_type: sleg.active ? (sleg.chamber === "upper" ? "STATE_LEG_UPPER" : "STATE_LEG_LOWER")
        : (mode === "state" ? currentOfficeType || currentNationalOfficeType : currentNationalOfficeType),
      race_id: sleg.active ? sleg.raceId || null : selectedRaceId || null };
  }
  function office(kind) {
    currentNationalOfficeType = kind;
    document.querySelectorAll("#national-office-toggle [data-office]").forEach(b => b.classList.toggle("active", b.dataset.office === kind));
    syncNavDropdownActive();
  }
  function returnToWorld(year) {
    if (sleg.active) slegLeave();
    // Germany has one nested back step. Use the ordinary cleanup rather than
    // stacking another country's layers over a state or constituency map.
    for (let i=0; i<2 && !showingWorld; i++) backToWorldMap();
    if (!showingWorld) throw new Error("Could not leave the current map. Please try again.");
    setWorldYear(year);
  }
  async function waitForRace(fips, id) {
    const started = Date.now();
    while (currentStateFips !== fips || selectedRaceId !== id) {
      if (Date.now()-started > 15000) throw new Error("The race is taking longer to open. Please try again.");
      await new Promise(resolve => setTimeout(resolve, 50));
    }
  }
  async function navigate(path) {
    const url = new URL(path, location.origin);
    if (url.origin !== location.origin) throw new Error("Only Election Terminal views can be opened.");
    const q = url.searchParams;
    const year = Number(q.get("year") || worldYear);
    if (url.pathname !== "/" && !/^\/state\/(?:\d{2}|[A-Z]\d)$/.test(url.pathname)) return false;
    if (!WORLD_YEARS[year]) throw new Error("That election year is not available in this program.");
    if (window.SwingMaps?.active) window.SwingMaps.leaveForOfficeSwitch();
    if (q.has("country") && q.get("country") !== "USA") {
      const code = q.get("country");
      // The registered entry selects the correct year's shell or election;
      // e.g. Canada's 2027 shell must never call its 2026 entry point.
      const registered = WORLD_YEAR_COUNTRIES[year]?.[code];
      const home = worldYearCountryHome(code);
      const entry = registered?.enter || (year === BASE_WORLD_YEAR && home === null ? countryEntries[code] : null);
      if (!entry) throw new Error(`That country's map is not available for ${year}.`);
      returnToWorld(year);
      await worldMapData();
      entry();
      if (showingWorld || mode !== "country") throw new Error("Could not open that country's map.");
      window.history.pushState({}, "", url.pathname + url.search);
      return true;
    }
    if (url.pathname === "/" && !q.has("office") && !q.has("country")) {
      returnToWorld(year); return true;
    }
    const fips = /^\/state\/(\d{2}|[A-Z]\d)$/.exec(url.pathname)?.[1] || q.get("state");
    const changingView = showingWorld || mode === "country" || year !== usElectionYear || !fips;
    if (changingView) returnToWorld(year);
    else if (sleg.active) slegLeave();
    setUsElectionYear(year); // resets year-scoped U.S. caches and API header
    let kind = q.get("office") || US_CYCLE_OFFICE[year] || US_2026_OFFICE;
    const raceId = q.get("race") ? Number(q.get("race")) : null;
    if (fips && raceId && kind !== "STATE_LEGISLATIVE") {
      const races = await fetchAndCacheRaces(fips);
      const race = races.find(r => r.id === raceId);
      if (!race) throw new Error(`That race is not available in ${year}.`);
      kind = race.office_type;
    }
    if (!supportedOffices.has(kind)) throw new Error("That election map is not available here.");
    office(kind);
    if (showingWorld) {
      if (year === 2027) enterUnitedStates2027({push:false});
      else if (year === 2028) enterUnitedStates2028({push:false});
      else enterUnitedStatesFromWorld();
      office(kind);
    }
    await fetchNationalGeojson(kind);
    const feature = fips && nationalGeojson?.features.find(f => f.properties.fips === fips);
    if (fips && !feature) throw new Error("That state is not available on this map.");
    if (fips && kind === "STATE_LEGISLATIVE") {
      enterStateLegislative(fips, feature.properties.name, {chamber:q.get("chamber"), districtId:q.get("district"),
        raceId:q.get("race") ? Number(q.get("race")) : null, election:q.get("election") || "GENERAL"});
    } else if (fips && q.has("race")) {
      enterStateWithRaceSelected(fips, feature.properties.name, raceId);
      await waitForRace(fips, raceId);
    } else if (fips && kind === "EARLY_VOTE") enterEarlyVoteView(fips, feature.properties.name);
    else if (fips && kind === "VOTER_REGISTRATION") enterVoterRegistrationView(fips, feature.properties.name);
    else if (fips && kind === "DEMOGRAPHIC_MAP") enterDemographicMapView(fips, feature.properties.name);
    else if (fips && kind === "MARGIN_MAP") enterMarginMapView(fips, feature.properties.name);
    else if (fips && kind === "SWING_MAP") {
      await enterSwingMapView(fips, feature.properties.name, {params:q});
      return true;
    }
    else if (fips && kind === "HOUSE") await enterHouseView(fips, feature.properties.name);
    else if (fips) await enterStateView(fips, feature.properties.name, kind);
    else renderNational();
    window.history.pushState({}, "", year > 2026 && !fips && US_DATA_MAPS.includes(kind) ? usCyclePath(year, kind) : url.pathname + url.search);
    return true;
  }
  function click(selector) {
    const el = document.querySelector(selector);
    if (!el || el.disabled || !el.getClientRects().length || el.closest(".hidden")) throw new Error("That control is not available in the current view.");
    el.click(); return true;
  }
  async function control(action) {
    switch (action.control) {
      case "back": return click(window.SwingMaps?.active ? "#swing-back" : "#back-button");
      case "zoom":
        if (action.value === "reset") { resetZoom(); return true; }
        return click(action.value === "in" ? "#zoom-in-btn" : "#zoom-out-btn");
      case "shade":
        if (!["RAW","MARGIN","VOTES_LEFT"].includes(action.value)) return false;
        return click(`#color-mode-toggle button[data-mode="${action.value}"]`);
      case "map_type":
        if (!["GEOGRAPHIC","POPULATION3D"].includes(action.value)) return false;
        // asked of the 3D map itself: its buttons sit in the right sidebar on some maps and in the Tools box on others
        if (!document.querySelector(".app-layout.has-population3d")) throw new Error("That control is not available in the current view.");
        window.Population3D.choose(action.value === "POPULATION3D"); return true;
      default: return false;
    }
  }
  window.MetternichNavigation = {context, navigate, control};
})();

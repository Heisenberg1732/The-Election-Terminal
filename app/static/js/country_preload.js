// A country's map files are fetched while the pointer rests on it (on a tablet, as the finger comes down), so the camera lands without waiting for the
// download (owner, 2027-01-01: one continuous motion, no breaks). The browser keeps a versioned file for good, so the click finds it already there.
// The table is recorded from the running site by scripts/record_country_preload.py; a country missing from it simply loads on the click.
(function () {
  const FILES = /* recorded */ {"2026":{"ATG":["antigua_country.geojson"],"AUS":["australia_states.geojson"],"BGR":["bulgaria_mmcs.geojson"],"BRA":["brazil_states.geojson","timezone_lines_brazil.geojson"],"BRB":["world_countries_detailed.geojson"],"CAN":["canada_provinces.geojson","quebec_election_results.json"],"COL":["colombia_departments.geojson"],"CRI":["costarica_provinces.geojson","costarica_isladelcoco.geojson"],"DEU":["germany_states.geojson","germany_baden_wurttemberg_constituencies.geojson","germany_sachsen_anhalt_constituencies.geojson","germany_rheinland_pfalz_constituencies.geojson","germany_mecklenburg_vorpommern_constituencies.geojson","germany_berlin_constituencies.geojson"],"DNK":["denmark_districts.geojson","denmark_results.json","denmark_faroe_folketing.json","denmark_greenland_folketing.json","world_countries_detailed.geojson"],"ESP":["spain_provinces.geojson"],"FRO":["world_countries_detailed.geojson"],"GBR":["world_countries_detailed.geojson"],"GMB":["gambia_areas.geojson","gambia_constituencies.geojson"],"HUN":["world_countries_detailed.geojson"],"ISL":["world_countries_detailed.geojson"],"ISR":["israel_country.geojson","israel_regions.geojson","israel_cities.json"],"JPN":["japan_national_results.json","japan_pr_blocks_overview.geojson","japan_pr_block_results.json"],"KAZ":["kazakhstan_country.geojson"],"LVA":["latvia_constituencies.geojson"],"MAR":["morocco_country.geojson"],"MLT":["world_countries_detailed.geojson"],"NPL":["world_countries_detailed.geojson"],"NZL":["nz_electorates.geojson"],"PER":["peru_regions.geojson"],"PRT":["portugal_regions.geojson"],"RUS":["russia_districts.geojson","russia_annexed_regions.geojson","russia_country.geojson","timezone_lines_russia.geojson"],"SRB":["serbia_municipalities.geojson"],"SWE":["sweden_country.geojson"],"THA":["world_countries_detailed.geojson"],"TWN":["taiwan_local_results.json","taiwan_counties.geojson","taiwan_township_results.json","taiwan_townships.geojson"]},"2027":{"AGO":["angola_provinces.geojson"],"AND":["andorra_parishes.geojson","andorra_parties.json"],"ARE":["leg_uae_units.geojson"],"ARG":["com_argentina_president_candidates.json","com_argentina_units.geojson"],"AUS":["australia_states.geojson","australia_nsw_election_results.json"],"BDI":["pres_burundi_units.geojson","pres_burundi_candidates.json","pres_burundi_cities.json"],"CAN":["canada_provinces.geojson"],"CHE":["switzerland_cantons.geojson","switzerland_parties.json"],"DEU":["germany_states.geojson"],"EST":["estonia_constituencies.geojson","estonia_parties.json","estonia_polls.json"],"FIN":["leg_finland_units.geojson","leg_finland_parties.json"],"FJI":["leg_fiji_units.geojson","leg_fiji_parties.json"],"GBR":["world_countries_detailed.geojson"],"GRC":["leg_greece_units.geojson","leg_greece_parties.json"],"GTM":["com_guatemala_president_candidates.json","com_guatemala_units.geojson"],"ITA":["italy_constituencies.geojson","italy_parties.json","italy_polls.json"],"KEN":["com_kenya_president_candidates.json","com_kenya_units.geojson"],"KGZ":["pres_kyrgyzstan_units.geojson","pres_kyrgyzstan_candidates.json","pres_kyrgyzstan_cities.json"],"LBY":["com_libya_president_candidates.json","com_libya_units.geojson"],"LSO":["leg_lesotho_units.geojson","leg_lesotho_parties.json"],"MEX":["leg_mexico_units.geojson","leg_mexico_parties.json"],"MNE":["leg_montenegro_units.geojson","leg_montenegro_parties.json"],"MNG":["mongolia_aimags.geojson","mongolia_candidates.json","mongolia_cities.json"],"NGA":["nigeria_states.geojson"],"PNG":["leg_png_units.geojson","leg_png_parties.json"],"POL":["poland_constituencies.geojson","poland_parties.json","poland_polls.json"],"PSE":["com_palestine_president_candidates.json","com_palestine_units.geojson"],"SLV":["elsalvador_departments.geojson","elsalvador_parties.json","elsalvador_candidates.json","elsalvador_polls.json","elsalvador_cities.json"],"SSD":["pres_southsudan_units.geojson","pres_southsudan_candidates.json","pres_southsudan_cities.json"],"SVK":["slovakia_regions.geojson","slovakia_parties.json","slovakia_polls.json"],"SVN":["slovenia_municipalities.geojson","slovenia_candidates.json","slovenia_cities.json"],"TLS":["pres_timor_units.geojson","pres_timor_candidates.json","pres_timor_cities.json"]},"2028":{"KOR":["leg_south_korea_units.geojson","leg_south_korea_parties.json"],"USA":["us_senate_balance_2028.json","us_house_balance_2028.json"]}} /* end recorded */;
  const REST_MS = 90;                 // crossing a country on the way to another one asks for nothing
  const asked = new Set();
  let timer = null;

  function countryAt(target) {
    if (typeof showingWorld === "undefined" || !showingWorld || !target.closest?.("g.world-layer")) return null;
    return target.__data__?.id || null;
  }

  function preload(iso) {
    if (navigator.connection?.saveData || typeof worldYear === "undefined") return;
    for (const name of FILES[worldYear]?.[iso] || []) {
      if (asked.has(name) || !window.STATIC_DATA_VERSIONS?.[name]) continue;
      asked.add(name);
      fetch(staticDataUrl(name)).then((response) => response.arrayBuffer()).catch(() => asked.delete(name));
    }
  }

  document.addEventListener("pointerover", (event) => {
    clearTimeout(timer);
    const iso = countryAt(event.target);
    if (iso) timer = setTimeout(() => preload(iso), REST_MS);
  }, { capture: true, passive: true });
  document.addEventListener("pointerdown", (event) => {
    const iso = countryAt(event.target);
    if (iso) preload(iso);
  }, { capture: true, passive: true });
})();

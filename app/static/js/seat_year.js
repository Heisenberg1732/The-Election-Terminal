// The top bar's Year menu ("Year: 2028 ▾", beside the state / district title, the same dropdown as the world map's): for the elections of a seat that is up in more than one year, switch to that seat's election of another year.
//   Senate  -- only a seat whose 2026 election was a special election and which is up again in 2028 (Ohio and Florida): "2026 Special" / "2028".
//   House   -- every district: "2026" / "2028"; a district that also held a special election in 2026 reads "2026 Regular" / "2026 Special" / "2028".
// The data (which seats, which districts held a special) comes from /api/state/{fips}/seat-years; the choice re-enters the same state, office and district for the other cycle
// through the map's own entry points (setUsElectionYear, enterStateView, enterHouseView), exactly as a click through the national map would.
(function () {
  "use strict";
  const toggle = document.getElementById("nav-dropdown-seat-year");
  const holder = document.getElementById("seat-year-buttons");
  const label = document.getElementById("seat-year-label");
  if (!toggle || !holder || !label) return;
  const answers = new Map();                        // state FIPS -> Promise of its seat-years answer
  let token = 0;

  function seatYears(fips) {
    if (!answers.has(fips)) {
      answers.set(fips, fetch(`/api/state/${fips}/seat-years`).then((response) => {
        if (!response.ok) throw new Error(`seat years ${response.status}`);
        return response.json();
      }).catch((error) => { answers.delete(fips); throw error; }));
    }
    return answers.get(fips);
  }

  // What is on screen that has years to switch between, or null.
  function context() {
    if (typeof mode === "undefined" || mode !== "state" || showingWorld || activeCountryMap || !currentStateFips) return null;
    if (typeof sleg !== "undefined" && sleg.active) return null;
    if (usElectionYear !== 2026 && usElectionYear !== 2028) return null;
    if (["margin-map-mode", "voter-registration-mode", "early-vote-mode", "demographic-map-mode"].some((c) => appLayout.classList.contains(c))) return null;
    if (isHouseType(currentNationalOfficeType)) {
      const district = houseView === "district-counties" && currentDistrictFips ? currentDistrictFips : null;
      if (currentNationalOfficeType === "HOUSE_SPECIAL" && !district) return null;          // the list of specials has no seat of its own yet
      return { kind: "HOUSE", fips: currentStateFips, district };
    }
    if (currentNationalOfficeType === "SENATE" && currentOfficeType === "SENATE") return { kind: "SENATE", fips: currentStateFips, district: null };
    return null;
  }

  function optionsFor(ctx, data) {
    if (ctx.kind === "SENATE") return (data.senate || []).map((o) => ({ ...o, active: o.year === usElectionYear }));
    const special = !!ctx.district && (data.house?.specials || []).includes(ctx.district);
    const list = [{ year: 2026, special: false, label: special ? "2026 Regular" : "2026" }];
    if (special) list.push({ year: 2026, special: true, label: "2026 Special" });
    list.push({ year: 2028, special: false, label: "2028" });
    const onSpecial = currentNationalOfficeType === "HOUSE_SPECIAL";
    return list.map((o) => ({ ...o, active: o.year === usElectionYear && o.special === onSpecial }));
  }

  function hide() {
    if (!toggle.classList.contains("hidden")) toggle.classList.add("hidden");
    if (holder.childElementCount) holder.replaceChildren();
    toggle.classList.remove("open");
  }

  async function sync() {
    const mine = ++token;
    const ctx = context();
    if (!ctx) { hide(); return; }
    let data;
    try { data = await seatYears(ctx.fips); } catch (error) { if (mine === token) hide(); return; }
    if (mine !== token) return;
    const options = optionsFor(ctx, data);
    if (options.length < 2) { hide(); return; }
    holder.replaceChildren(...options.map((option) => {
      const item = document.createElement("a");
      item.href = "#";
      item.textContent = option.label;
      item.dataset.year = String(option.year);
      item.dataset.special = option.special ? "1" : "0";
      item.classList.toggle("active", option.active);
      item.addEventListener("click", (event) => {
        event.preventDefault();
        toggle.classList.remove("open");
        if (!option.active) switchSeat(ctx, option);
      });
      return item;
    }));
    label.textContent = `Year: ${(options.find((o) => o.active) || options[0]).label}`;
    toggle.classList.remove("hidden");
  }

  // The same state, office and district, in the chosen election.
  async function switchSeat(ctx, option) {
    const fips = ctx.fips;
    const name = currentStateName();               // read before the cycle changes (the national geometry is reloaded for it)
    tooltip.style.display = "none";
    const office = ctx.kind === "SENATE" ? "SENATE" : option.special ? "HOUSE_SPECIAL" : "HOUSE";
    if (option.year !== usElectionYear) setUsElectionYear(option.year);
    currentNationalOfficeType = office;
    await fetchNationalGeojson(office).catch(() => {});
    if (mode !== "state" || currentStateFips !== fips || currentNationalOfficeType !== office) return;      // the viewer went elsewhere meanwhile
    if (ctx.kind === "SENATE") { enterStateView(fips, name, "SENATE"); return; }
    await enterHouseView(fips, name);
    if (ctx.district) await openDistrict(fips, ctx.district, office);
  }

  // The district list is up (a state with one at-large district opens it by itself): open the district exactly as a click on its entry does.
  async function openDistrict(fips, district, office) {
    const deadline = Date.now() + 25000;
    while (Date.now() < deadline) {
      if (mode !== "state" || currentStateFips !== fips || currentNationalOfficeType !== office) return;
      if (houseView === "district-counties") return;
      const entry = houseView === "districts" ? document.querySelector(`#district-list li[data-district-fips="${district}"]`) : null;
      if (entry) { entry.click(); return; }
      await new Promise((resolve) => setTimeout(resolve, 80));
    }
  }

  window.syncSeatYearToggle = sync;
  new MutationObserver(sync).observe(appLayout, { attributes: true, attributeFilter: ["class"] });
  sync();
})();

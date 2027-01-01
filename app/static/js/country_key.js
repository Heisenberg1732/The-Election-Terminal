// Map key for country (parliamentary) maps, plus one hide/show control for
// every inset map.
//
// The key is built from what is actually painted on the map: it scans the fills
// of the visible shapes and labels each one with the party whose colour it
// matches (exactly, or as a lighter margin-shade of that party's colour), so a
// colour that can't occur on the current map is never listed. Each country
// only has to say which parties/colours it uses (COUNTRY_KEY_PROVIDERS).
// Loaded after map_app.js and relies on its globals.

(function () {
  "use strict";

  const TINT = [245, 245, 245]; // MARGIN_TINT_RGB in map_app.js: the colour a zero margin fades to
  const TIED_GREY = "#9aa0a6";

  // ---- providers: each returns [{label, color}] for the active country map ----

  const partiesOf = (x) => (Array.isArray(x) ? x : (x && x.parties) || []);
  const fromList = (list, labelKey, colorKey = "color") =>
    list.filter((p) => p && p[colorKey]).map((p) => ({ label: p[labelKey], color: p[colorKey] }));
  const fromColorMap = (colors, labelFor = (k) => k) =>
    Object.entries(colors).filter(([, c]) => typeof c === "string").map(([k, c]) => ({ label: labelFor(k), color: c }));

  // Presidential maps: one entry per candidate.
  const fromCandidates = (table) =>
    Object.values(table).filter((c) => c && c.color).map((c) => ({ label: `${c.fullName} (${c.abbrev || c.party})`, color: c.color }));

  const COUNTRY_KEY_PROVIDERS = {
    uk: () => [
      ...fromColorMap(UK_PARTY_COLORS),
      ...fromColorMap(SCOTLAND_PARTY_COLORS, (k) => SCOTLAND_PARTY_NAMES[k] || k),
      ...fromColorMap(SENEDD_PARTY_COLORS, (k) => SENEDD_PARTY_NAMES[k] || k),
    ],
    canada: () => (typeof albertaSelectedQuestion !== "undefined" && currentCanadaProvinceId === "alberta" && countyColorMode === "VOTES_LEFT"
      // Votes Left: the share of a division's voting areas that have not reported yet.
      ? [{ label: "Share of each division's voting areas still to report", color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left" }]
      : typeof albertaSelectedQuestion !== "undefined" && albertaSelectedQuestion != null && currentCanadaProvinceId === "alberta"
      // Alberta's referendum map: a division takes the colour of the side that carried it (question 10 is Remain vs Referendum, not Yes/No).
      ? [{ label: albertaSelectedQuestion === 10 ? "Remain" : "Yes", color: REFERENDUM_YES_COLOR }, { label: albertaSelectedQuestion === 10 ? "Referendum" : "No", color: REFERENDUM_NO_COLOR }]
      : [
      ...fromColorMap(BC_PARTY_COLORS),
      ...fromColorMap(QUEBEC_PARTY_COLORS, (k) => {
        const p = ((quebecResults && quebecResults.nationalParties) || []).find((x) => x.key === k || x.abbrev === k || x.code === k);
        return (p && p.name) || k;
      }),
    ]),
    hungary: () => fromColorMap(HUNGARY_PARTY_COLORS, (k) => (HUNGARY_PARTIES[k] && HUNGARY_PARTIES[k].fullName) || k),
    thailand: () => fromList(partiesOf(thailandNationalResults), "name"),
    nepal: () => fromList(partiesOf(nepalNationalResults), "name"),
    malta: () => fromList(partiesOf(maltaNationalResults), "party"),
    denmark: () => fromList(partiesOf(denmarkNationalResults), "party").map((e) => ({ ...e, label: DENMARK_PARTY_ENGLISH_NAME[e.label] || e.label })),
    faroe: () => fromList(partiesOf(faroeNationalResults), "party"),
    japan: () => fromList(partiesOf(japanNationalResults), "name"),
    barbados: () => fromColorMap(BARBADOS_PARTY_COLORS, (k) => (BARBADOS_PARTIES[k] && BARBADOS_PARTIES[k].fullName) || k),
    sweden: () => partiesOf(swedenResults && swedenResults.national).filter((p) => p.color).map((p) => ({
      label: `${typeof swedenPartyDisplayName === "function" ? swedenPartyDisplayName(p) : p.name} (${p.shortName})`,
      color: swedenPartyColor(p),
    })),
    russia: () => [...fromList(partiesOf(russiaResults && russiaResults.federalDistrict), "party"), ...fromList(russiaResults ? russiaResults.nationalSummary || [] : [], "party")],
    morocco: () => fromList(partiesOf(moroccoResults), "name"),
    antigua: () => fromList(partiesOf(antiguaResults), "name"),
    kazakhstan: () => fromList(partiesOf(kazakhstanResults), "name"),
    latvia: () => fromList(partiesOf(latviaResults), "name"),
    // Bulgaria: the parliamentary map uses party colours; the presidential map (no votes yet) uses none, so only parties are listed.
    bulgaria: () => {
      if (typeof bulgariaIsAssembly === "function" && !bulgariaIsAssembly()) {
        // Presidential: the candidates' colours (Votes Left: yellow shades by the share of protocols still to process).
        if (countyColorMode === "VOTES_LEFT") return [{ label: "Votes still to count in each constituency (approx.)", cap: bulgariaVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }];
        // Only the candidates the map can show: those who lead somewhere (or advance), as listed in the round's own results.
        const round = typeof bulgariaPresidentRound === "function" ? bulgariaPresidentRound() : null;
        const shown = new Set(round ? [...Object.values(round.constituencies || {}), round.abroad].filter(Boolean).map((e) => e.leadingNumber).concat(round.advancing || []) : []);
        return Object.values(bulgariaRoster || {}).filter((c) => !round || shown.has(c.number)).map((c) => ({ label: c.name, color: c.color }));
      }
      return fromList(partiesOf(bulgariaResults), "name");
    },
    nz: () => (countyColorMode === "VOTES_LEFT" && nzResults && nzResults.isFinal ? [{ label: "All votes counted", color: votesLeftShade(0) }] : countyColorMode === "VOTES_LEFT"
      // Votes Left: shades of yellow by the share of each electorate's voting places still to report (see nzElectorateColor).
      ? [{ label: "Estimated votes still to count in each electorate (mostly special votes)", cap: nzVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : fromList(partiesOf(nzResults && nzResults.partyVote), "name")),
    australia: () => {
      const cur = typeof australiaCurrent === "function" ? australiaCurrent() : null;
      if (!cur) return australiaYear === 2027 ? [{ label: "Election to come", color: STATUS_COLORS.UPCOMING }] : [{ label: "Results available", color: PERU_ACCENT_GREEN }];
      if (australiaCode === "VIC" && countyColorMode === "VOTES_LEFT") return [{
        label: "Estimated votes still to count in each district", cap: ausVotesLeftCap(),
        color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count",
      }];
      const active = new Set((cur.results.firstPrefs || []).filter(p => p.votes > 0).map(p => p.partyId));
      return fromList(Object.entries(cur.results.parties).filter(([id, p]) =>
        p.color !== "#9AA0A6" && (!active.size || active.has(id))).map(([, p]) => p), "name");
    },
    serbia: () => (countyColorMode === "VOTES_LEFT"
      // Votes Left: shades of yellow by the share of each municipality's polling stations not yet processed (see serbiaMunicipalityColor).
      ? [{ label: "Polling stations still to report", color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left" }]
      : fromList((typeof serbiaResults !== "undefined" && serbiaResults && serbiaResults.lists) || [], "short")),
    israel: () => (countyColorMode === "VOTES_LEFT"
      // Votes Left: shades of yellow by the estimated share of each district's vote still to count (see israelDistrictColor).
      ? [{ label: "Estimated votes still to count in each district", cap: israelVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : (typeof israelCoalitionViewOn === "function" && israelCoalitionViewOn())
      ? israelCoalitionRows().map((r) => ({ label: r.leader ? `${r.leader} (${r.name})` : r.name, color: r.color }))
      : (israelResults && (israelResults.districts || []).some((d) => d.votesByParty)
        // Shaded by the list leading each district: each list is named as its sidebar row is, "Leader (List)" (the key shows only the lists actually painted).
        // Only the lists that lead a district are listed (a list that leads none is on no shape, and its colour could be mistaken for a lighter shade of another).
        ? partiesOf(israelResults).filter((p) => p.color && israelResults.districts.some((d) => d.leadingParty === p.name)).map((p) => ({ label: p.leader ? `${p.leader} (${p.name})` : p.name, color: p.color }))
        // Shaded by the bloc leading each district (the older bloc-level table): the blocs, named as the table names them.
        : Object.entries((israelResults && israelResults.blocColors) || {}).map(([k, c]) => ({ label: israelResults.blocLabels[k] || k, color: c })))),
    peru: () => fromCandidates(PERU_CANDIDATES),
    colombia: () => fromCandidates(COLOMBIA_CANDIDATES),
    portugal: () => fromCandidates(PORTUGAL_CANDIDATES),
    costarica: () => fromCandidates(COSTARICA_CANDIDATES),
    brazil: () => (countyColorMode === "VOTES_LEFT"
      // Votes Left: shades of yellow by the estimated vote still to come from the sections TSE has not totalised (see brazilStateColor).
      ? [{ label: "Votes still to count in each state (approx.)", cap: brazilVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : fromColorMap(BRAZIL_PARTY_COLORS)),
    angola: () => countyColorMode === "VOTES_LEFT"
      ? [{ label: "Votes still to count in each province (estimated)", cap: angolaVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : angolaKeyParties().map((p) => ({ label: p.leader ? `${p.leader} (${p.abbr})` : `${p.name} (${p.abbr})`, color: p.color })),
    nigeria: () => countyColorMode === "VOTES_LEFT" && nigeriaPollsClosed()
      ? [{ label: "Registered voters in states not yet declared", cap: nigeriaVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : nigeriaKeyEntries(),
    gambia: () => countyColorMode === "VOTES_LEFT"
      ? [{ label: `Votes still to count in each ${gambiaView === "area" ? "constituency" : "area"} (estimated)`, cap: gambiaVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : gambiaKeyCandidates().map((c) => ({ label: `${c.name} (${c.partyShort})`, color: c.color })),
    taiwan: () => countyColorMode === "VOTES_LEFT"
      ? [{ label: `Votes still to count in each ${taiwanView === "county" ? taiwanSubdivisionNoun().singular : "county or city"} (approx.)`, cap: taiwanVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : taiwanKeyParties().map((p) => ({ label: p.code === "IND" ? "Independent" : p.code, color: p.color })),
    spain: () => countyColorMode === "VOTES_LEFT"
      ? [{ label: "Votes still to count in each constituency (approx.)", cap: spainVotesLeftCap(), color: "rgb(" + VOTES_LEFT_DEEP_RGB.join(",") + ")", always: true, scale: "votes_left_count" }]
      : partiesOf(spainResults && spainResults[spainOffice === "SENATE" ? "senate" : "congress"]).map(p => ({label: p.abbrev, color: spainPartyPresentation(p).color || NO_RESULT_COLOR})),
    iceland: () => [{ label: "Yes", color: PARTY_COLORS.YES }, { label: "No", color: PARTY_COLORS.NO }],
    // Upcoming elections (no votes yet, every shape "election not held yet"): the colours listed are the ones results will
    // use, so the key is already right when they start to arrive.
    france: () => fromList(typeof franceCandidatesData !== "undefined" && franceCandidatesData ? franceCandidatesData : [], "name"),
    italy: () => fromList(partiesOf(italyPartiesCache.value), "name"),
    poland: () => fromList(partiesOf(polandPartiesCache.value), "name"),
    slovakia: () => fromList(partiesOf(slovakiaPartiesCache.value), "name"),
    // The combined presidential + parliamentary countries of the 2027 plan: no votes yet, so nothing is painted (the "election upcoming" key applies). A chamber
    // lists the colours its results will use, and the grey of the provinces that elect nobody to it this time.
    ...Object.fromEntries((window.COMBINED_MANIFEST ? window.COMBINED_MANIFEST.events : []).map((ev) => [ev.key, () => {
      const office = typeof combinedOfficeOf === "function" ? combinedOfficeOf(ev) : null;
      if (!office || office.kind !== "legislative") return [];
      const parties = (combCache(`parties:${ev.key}:${office.id}`).value || {}).parties || [];
      const notUp = Object.keys(office.unitSeats).length < 24;
      return [...fromList(parties, "name"), ...(notUp ? [{ label: `No ${office.label} seats up`, color: NO_RESULT_COLOR, always: true, owns: true }] : [])];
    }])),
    // The upcoming presidential elections of the 2027 plan: no votes yet, so no candidate colours are painted (the "election upcoming" key applies).
    ...Object.fromEntries((window.PRESIDENTIAL_MANIFEST ? window.PRESIDENTIAL_MANIFEST.events : []).map((ev) => [ev.key, () => []])),
    // The upcoming legislative elections of the 2027 plan: the parties of their outgoing parliament (a country with no parties lists none).
    ...Object.fromEntries((window.LEGISLATIVE_MANIFEST ? window.LEGISLATIVE_MANIFEST.events : []).map((ev) => [ev.key,
      () => fromList(((typeof legCache === "function" && legCache(`parties:${ev.key}`).value) || {}).parties || [], "name")])),
    mongolia: () => fromList((typeof mongoliaCandidatesCache !== "undefined" && mongoliaCandidatesCache.value && mongoliaCandidatesCache.value.candidates) || [], "party"),
    estonia: () => fromList(partiesOf(estoniaPartiesCache.value), "name"),
    slovenia: () => fromList((typeof sloveniaCandidatesCache !== "undefined" && sloveniaCandidatesCache.value && sloveniaCandidatesCache.value.candidates) || [], "name"),
    andorra: () => fromList(partiesOf(andorraPartiesCache.value), "name"),
    switzerland: () => fromList(partiesOf(switzerlandPartiesCache.value), "name"),
    elsalvador: () => [
      ...fromList(partiesOf(elsalvadorPartiesCache.value), "name"),
      ...fromList((elsalvadorCandidatesCache.value && elsalvadorCandidatesCache.value.candidates) || [], "party"),
    ],
    germany: () => {
      // Germany's constituency shapes carry their own winner (colour + party).
      const seen = new Map();
      svg.node().querySelectorAll("path").forEach((p) => {
        const props = p.__data__ && p.__data__.properties;
        const c = props && (props.candidates?.[0] || (props.party_list?.[0]?.votes ? props.party_list[0] : null));
        if (c && c.color && !seen.has(c.color)) seen.set(c.color, c.party_abbrev || c.party || c.color);
      });
      return [...seen].map(([color, label]) => ({ label, color }));
    },
  };

  // ---- colour matching ----

  function parseColor(str) {
    if (!str) return null;
    str = str.trim();
    let m = /^#([0-9a-f]{6})$/i.exec(str);
    if (m) {
      const n = parseInt(m[1], 16);
      return [(n >> 16) & 255, (n >> 8) & 255, n & 255];
    }
    m = /^rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i.exec(str);
    return m ? [Number(m[1]), Number(m[2]), Number(m[3])] : null;
  }

  const dist = (a, b) => Math.hypot(a[0] - b[0], a[1] - b[1], a[2] - b[2]);

  // Best party for a painted colour: exact match, else the party whose colour
  // faded toward TINT lands on it (a margin shade). Returns {index, t}.
  function matchColor(rgb, entries) {
    let best = null;
    entries.forEach((e, i) => {
      if (dist(rgb, e.rgb) < 2) {
        if (!best || best.d > 0) best = { index: i, t: 1, d: 0 };
        return;
      }
      const v = [e.rgb[0] - TINT[0], e.rgb[1] - TINT[1], e.rgb[2] - TINT[2]];
      const w = [rgb[0] - TINT[0], rgb[1] - TINT[1], rgb[2] - TINT[2]];
      const vv = v[0] * v[0] + v[1] * v[1] + v[2] * v[2];
      if (!vv) return;
      const t = (v[0] * w[0] + v[1] * w[1] + v[2] * w[2]) / vv;
      if (t < 0.08 || t > 1.02) return;
      const d = dist(rgb, [TINT[0] + v[0] * t, TINT[1] + v[1] * t, TINT[2] + v[2] * t]);
      if (d < 5 && (!best || d < best.d)) best = { index: i, t, d };
    });
    return best;
  }

  // Distinct fills painted on visible shapes. A colour only counts once a
  // shape that is actually on screen (not in a hidden layer) has it.
  function paintedFills() {
    const seen = new Set();
    svg.node().querySelectorAll("path").forEach((p) => {
      const f = p.getAttribute("fill") || p.style.fill;
      if (!f || f === "none" || f.startsWith("url") || seen.has(f)) return;
      if (p.getClientRects().length) seen.add(f);
    });
    return [...seen];
  }

  // ---- key panel ----

  const mapHost = document.getElementById("map");
  const layout = document.getElementById("app-layout");
  const panel = document.createElement("div");
  panel.id = "country-key-panel";
  panel.className = "national-legend-panel hidden";
  panel.innerHTML = `
    <div class="national-legend-panel-header">
      <span>Map Key</span>
      <button type="button" class="national-legend-toggle-btn" id="country-key-toggle-btn">Hide &#9652;</button>
    </div>
    <div class="national-legend-body" id="country-key-body"></div>`;
  mapHost.appendChild(panel);
  const body = panel.querySelector("#country-key-body");
  const toggleBtn = panel.querySelector("#country-key-toggle-btn");
  toggleBtn.addEventListener("click", () => {
    panel.classList.toggle("collapsed");
    toggleBtn.innerHTML = panel.classList.contains("collapsed") ? "Show &#9662;" : "Hide &#9652;";
    replaceWidgets(typeof mode !== "undefined" && mode === "country" ? activeCountryMap : null);
  });

  // Widgets that are placed clear of the map and of this key (see placeWidgetClearOfCountry in map_app.js) are placed again once the
  // key has appeared or changed size, so they never sit under it.
  function replaceWidgets(country) {
    const place = { russia: "placeRussiaSeatsPanel", denmark: "placeDenmarkOverseasPanel" }[country];
    if (place && typeof window[place] === "function") window[place]();
  }

  function rowHtml(color, label) {
    return `<div class="national-legend-row"><span class="national-legend-swatch" style="background:${color};"></span>${label}</div>`;
  }

  function updateKey() {
    const country = typeof mode !== "undefined" && mode === "country" ? activeCountryMap : null;
    const provider = country && COUNTRY_KEY_PROVIDERS[country];
    if (!provider) return panel.classList.add("hidden");
    // Germany's 16-state map has its own key (updateNationalLegend); a second one here only repeated it.
    if (country === "germany" && germanyView === "states") return panel.classList.add("hidden");
    let candidates;
    try {
      candidates = provider();
    } catch (e) {
      return panel.classList.add("hidden");
    }
    // Merge parties that share a colour into one swatch.
    const entries = [];
    candidates.forEach((c) => {
      const rgb = parseColor(c.color);
      if (!rgb || !c.label) return;
      const same = entries.find((e) => dist(e.rgb, rgb) < 2);
      if (same) {
        if (!same.labels.includes(c.label) && same.labels.length < (country === "uk" ? 1 : 2)) same.labels.push(c.label);
      } else {
        entries.push({ rgb, color: c.color, labels: [c.label], always: Boolean(c.always), owns: Boolean(c.owns), scale: c.scale || null, cap: c.cap || 0 });
      }
    });

    const used = new Map(); // entry index -> true
    // A shading scale (Votes Left) is listed whatever shades happen to be on screen: most of the map may already be near white.
    entries.forEach((e, i) => { if (e.always) used.set(i, true); });
    const shadedEntries = new Set(); // entry indexes painted in a lighter shade somewhere on screen
    const bandsByEntry = new Map();  // entry index -> the vote-share bands (see SHARE_BANDS in map_app.js) its shapes are painted in
    const byShare = typeof countyColorMode !== "undefined" && countyColorMode === "MARGIN";
    let hasTied = false;
    let hasNone = false;
    let hasUpcoming = false;
    const upcomingColors = [STATUS_COLORS.UPCOMING, "#f4831f"].map(parseColor);
    const noResult = parseColor(NO_RESULT_COLOR);
    paintedFills().forEach((f) => {
      const rgb = parseColor(f);
      if (!rgb) return;
      if (dist(rgb, noResult) < 2) { hasNone = !entries.some((e) => e.owns); return; }          // a map that names its own grey lists it once
      if (upcomingColors.some((u) => u && dist(rgb, u) < 2)) { hasUpcoming = true; return; }
      if (dist(rgb, parseColor(TIED_GREY)) < 2) { hasTied = true; return; }
      if (byShare && shareShadesPainted.has(`rgb(${rgb.join(",")})`)) {
        // The closest shade of any party, not the first near one: in the pale bands two similar party colours lie within a step of each other.
        let found = null;
        entries.forEach((e, i) => SHARE_BANDS.forEach((_, band) => {
          const d = dist(rgb, parseColor(shareBandCss(e.rgb, band)));
          if (d < 2 && (!found || d < found.d)) found = { i, band, d };
        }));
        if (found) {
          used.set(found.i, true);
          bandsByEntry.set(found.i, (bandsByEntry.get(found.i) || new Set()).add(found.band));
          return;
        }
      }
      const m = matchColor(rgb, entries);
      if (!m) return;
      used.set(m.index, true);
      if (m.t < 0.97) shadedEntries.add(m.index);
    });

    // As on the US map's key: a party is listed with the vote-share bands its shapes are painted in (only those), and the Votes Left scale with the shade of each
    // share-left band. A party painted in one flat colour is a single swatch.
    const bandRow = (color, label) => `<div class="national-legend-row" style="padding-left:1.35rem;"><span class="national-legend-swatch" style="background:${color};"></span>${label}</div>`;
    let bandsShown = false;
    const rows = [...used.keys()].sort((a, b) => a - b).map((i) => {
      const e = entries[i];
      if (e.scale === "votes_left_count") {
        bandsShown = true;
        return `<div class="national-legend-row"><strong>${e.labels[0]}</strong></div>${votesLeftCountKeyRowsHtml("national-legend-row", "national-legend-swatch", e.cap).replace(/class="national-legend-row"/g, 'class="national-legend-row" style="padding-left:1.35rem;"')}`;
      }
      if (e.scale === "votes_left") {
        bandsShown = true;
        return `<div class="national-legend-row"><strong>${e.labels[0]}</strong></div>${votesLeftKeyRowsHtml("national-legend-row", "national-legend-swatch").replace(/class="national-legend-row"/g, 'class="national-legend-row" style="padding-left:1.35rem;"')}`;
      }
      if (bandsByEntry.has(i)) {
        bandsShown = true;
        const header = `<div class="national-legend-row"><span class="national-legend-swatch" style="background:${e.color};"></span><strong>${e.labels.join(" / ")}</strong></div>`;
        return header + [...bandsByEntry.get(i)].sort((a, b) => a - b).map((b) => bandRow(shareBandCss(e.rgb, b), SHARE_BANDS[b].label)).join("");
      }
      return rowHtml(e.color, e.labels.join(" / "));
    });
    if (hasUpcoming) rows.push(rowHtml(STATUS_COLORS.UPCOMING, "Election not held yet / no results"));
    if (hasTied) rows.push(rowHtml(TIED_GREY, "Tied for most seats"));
    if (hasNone) rows.push(rowHtml(NO_RESULT_COLOR, activeCountryMap === "nepal" ? "Party vote totals unavailable" : "No result available"));
    if (!rows.length) return panel.classList.add("hidden");
    // Russia: the annexed Ukrainian regions are drawn with a dashed border (disputed territory).
    if (country === "russia" && [...document.querySelectorAll(".russia-annexed-path")].some((p) => p.getClientRects().length)) {
      rows.push(`<div class="national-legend-row"><span class="national-legend-swatch" style="background:transparent;border:2px dashed #1a1a2e;box-sizing:border-box;"></span>Disputed territory (claimed by Russia, not internationally recognised)</div>`);
    }
    const note = shadedEntries.size && !bandsShown ? `<div class="national-legend-note">Each shape takes the colour of the party that won it; a lighter shade means a smaller share of the vote.</div>` : "";
    body.innerHTML = rows.join("") + note;
    panel.classList.remove("hidden");
    replaceWidgets(country);
  }

  // ---- refresh whenever the map or the layout changes ----

  let timer = null;
  function schedule() {
    clearTimeout(timer);
    timer = setTimeout(() => {
      updateKey();
    }, 200);
  }
  new MutationObserver(schedule).observe(svg.node(), { subtree: true, childList: true, attributes: true, attributeFilter: ["fill", "style"] });
  new MutationObserver(schedule).observe(layout, { attributes: true, attributeFilter: ["class"] });
  window.refreshCountryKey = updateKey;
  schedule();
})();

// Shared presentation for election result panels and parliamentary outcomes.
(() => {
  "use strict";
  const roots = "#county-panel [id$='-candidate-list'], #canada-province-summary, #nz-party-vote-summary, #race-summary, #race-selector [id$='-detail'], #sweden-seats-panel";
  const parliamentaryCountries = new Set([
    "hungary", "thailand", "nepal", "malta", "denmark", "faroe", "japan", "barbados", "sweden",
    "russia", "morocco", "antigua", "kazakhstan", "latvia", "israel", "nz", "bulgaria", "serbia",
    "uk", "spain", "angola", "nigeria", "elsalvador", "italy", "poland", "estonia", "slovakia", "andorra", "switzerland", "germany", "canada", "australia",
  ]);
  const pending = new Set();
  let scheduled = false;

  function nationalHeading(panel) {
    if (mode !== "country" || !panel.closest("#county-panel")) return;
    const summary = typeof constituencySummaries === "object" ? constituencySummaries[activeCountryMap] : null;
    if (summary) return; // Preserve the selected constituency's name.
    let heading = panel.querySelector(":scope > h3");
    if (!heading && primaryRows(panel).length) {
      heading = document.createElement("h3");
      panel.prepend(heading);
    }
    // A state's own page is headed for the state, never "Nationwide" (owner, 2026-12-08).
    const stateView = (activeCountryMap === "germany" && germanyView === "constituencies") || (activeCountryMap === "australia" && australiaView === "election");
    const text = stateView ? "Statewide Results" : "Nationwide Results";
    if (heading && heading.textContent !== text) heading.textContent = text;
  }

  function orderBySeats(panel) {
    const info = context(panel);
    const parliamentary = mode === "country" && (legislativeEventFor(activeCountryMap) || parliamentaryCountries.has(activeCountryMap));
    if ((!info && !parliamentary) || info?.byElections) return;
    const groups = new Map();
    for (const row of primaryRows(panel)) {
      const text = row.cloneNode(true);
      text.querySelectorAll(".seat-change, .badge, .lead-margin").forEach(el => el.remove());
      const match = text.textContent.match(/(?:~\s*)?(\d[\d,]*)\s+seats?\b/i);
      const seats = row.dataset.resultSeats != null ? Number(row.dataset.resultSeats) : match ? Number(match[1].replace(/,/g, "")) : null;
      const group = groups.get(row.parentElement) || [];
      group.push({row, seats: seats != null && Number.isFinite(seats) ? seats : null}); groups.set(row.parentElement, group);
    }
    for (const group of groups.values()) {
      const sorted = group.slice().sort((a,b) => (b.seats ?? -1)-(a.seats ?? -1));
      if (sorted.every((entry,i) => entry === group[i])) continue;
      // Keep headings, progress bars and sibling sections in their own slots.
      const slots = group.map(({row}) => { const slot=document.createComment("result-row"); row.before(slot); return slot; });
      sorted.forEach(({row},i) => slots[i].replaceWith(row));
    }
  }

  function primaryRows(panel) {
    return [...panel.querySelectorAll(".candidate-row")].filter(row =>
      row.parentElement === panel || (row.parentElement.classList.contains("candidate-list-scroll") && row.parentElement.parentElement === panel));
  }

  function ensurePortraits(root) {
    for (const swatch of root.querySelectorAll("span.candidate-photo:not(.referendum-icon)")) {
      if (swatch.children.length || swatch.textContent.trim()) continue;
      const image = document.createElement("img");
      for (const attribute of swatch.attributes) image.setAttribute(attribute.name, attribute.value);
      image.src = NO_PHOTO_AVATAR_URL;
      image.alt = "";
      image.loading = "lazy";
      swatch.replaceWith(image);
    }
    for (const row of root.querySelectorAll(".candidate-row")) {
      const identity = row.firstElementChild;
      if (!identity || identity.tagName !== "SPAN" || identity.querySelector(".candidate-photo, .referendum-icon")) continue;
      const image = document.createElement("img");
      image.className = "candidate-photo";
      image.src = NO_PHOTO_AVATAR_URL;
      image.alt = "";
      image.loading = "lazy";
      image.style.background = row.dataset.barColor || row.querySelector(".candidate-row-bar-fill")?.style.background || NO_RESULT_COLOR;
      identity.prepend(image);
    }
    for (const image of root.querySelectorAll("img.candidate-photo")) {
      const old = (image.getAttribute("src") || "").split("?")[0];
      const identity = image.closest(".candidate-row")?.firstElementChild;
      const name = identity ? [...identity.childNodes].filter(n => n.nodeType === Node.TEXT_NODE).map(n => n.textContent).join(" ").split("(")[0].trim() : "";
      const approved = window.PORTRAIT_DISPLAY?.names?.[name] || window.PORTRAIT_DISPLAY?.upgrades?.[old];
      if (approved && approved !== old) image.src = approved;
      // Legacy renderers used per-image dimensions/crops. All portraits now use
      // the same circle and centered crop; party backgrounds remain source-led.
      for (const prop of ["width","height","minWidth","maxWidth","objectFit","objectPosition","border","borderRadius"]) image.style[prop] = "";
      if (!image.getAttribute("src") || (image.complete && !image.naturalWidth)) usePlaceholder(image);
    }
  }

  function usePlaceholder(image) {
    if (image.getAttribute("src") !== NO_PHOTO_AVATAR_URL) image.src = NO_PHOTO_AVATAR_URL;
  }
  document.addEventListener("error", event => {
    if (event.target instanceof HTMLImageElement && event.target.matches(".candidate-photo")) usePlaceholder(event.target);
  }, true);

  function compactMetadata(root) {
    if (appLayout.matches(".early-vote-mode, .voter-registration-mode, .demographic-map-mode")) return;
    for (const hint of root.querySelectorAll(".hint, .candidate-row-subtitle")) {
      if (hint.matches("summary") || hint.querySelector("button, input, select")) continue;
      if (hint.matches(".parl-seats, .parl-votes") || hint.closest(".parl-seats, .parl-votes")) continue;
      if (hint.matches(".leader-note")) continue;          // e.g. "interim leader" under the leader's name
      const text = hint.textContent.trim();
      if (!text) continue;
      if (hint.querySelector(".candidate-row, .reporting-bar")) continue;
      const seatCount = text.match(/^(?:[^—]+—\s*)?(\d[\d,]*\s+seats?)(?=\b|New)/i);
      if (seatCount) {
        const changes = [...hint.querySelectorAll(".seat-change")];
        const counts = hint.cloneNode(true);
        counts.querySelectorAll(".seat-change").forEach(change => change.remove());
        if (counts.textContent.trim() !== seatCount[1]) {
          hint.replaceChildren(document.createTextNode(seatCount[1]), ...changes.flatMap(change => [document.createTextNode(" "), change]));
        }
        continue;
      }
      const changes = [...hint.querySelectorAll(".seat-change")];
      if (/fixed\s*\+|leveling|gender.corrective|\blocal:|\bregional:|constituency\s*\+|party.list|single.mandate|D['’]Hondt|compensat/i.test(text)) {
        if (changes.length) hint.replaceChildren(...changes);
        else hint.remove();
        continue;
      }
      if (/turnout|registered voters|registered electors|\bnominated\b|\binvalid ballots\b|\breal parties\b|\breal candidate lists\b/i.test(text)
          || /^(?:click|hover|each wilaya is shaded|this region.s own real total|administrative province boundary)/i.test(text)) {
        hint.remove();
        continue;
      }
      if (/elected members only|candidate vote totals are not provided/i.test(text)) {
        if (text !== "Vote totals unavailable") hint.textContent = "Vote totals unavailable";
        continue;
      }
      if (hint.classList.contains("candidate-row-subtitle") && !/\d|unavailable|pending/i.test(text)) hint.remove();
      else if (hint.matches(".candidate-row-votes.hint") && !hint.querySelector(".seat-change")
          && !/\d[\d,]*(?:\.\d+)?\s*(?:%|votes?\b|seats?\b)|unavailable|pending|unknown/i.test(text)) hint.remove();
      else if (hint.matches("p.hint") && !hint.querySelector(".seat-change")
          && !/^(?:loading|awaiting|official ballot|no (?:votes|results|official|confirmed)|.*unavailable)/i.test(text)
          && !hint.querySelector("a[href^='#']")) hint.remove();
    }
    for (const change of root.querySelectorAll(".seat-change")) {
      if (/^New/i.test(change.textContent.trim()) && !/\d/.test(change.textContent)) change.remove();
    }
  }

  function context(panel) {
    if (mode !== "country" || !panel.closest("#county-panel") || !panel.getClientRects().length) return null;
    const country = activeCountryMap;
    const event = legislativeEventFor(country);
    // A chamber of a country shown with its president (Argentina): an upcoming list. Only part of each chamber is elected, so no majority is ever worked out from it here.
    const combined = typeof combinedEventFor === "function" ? combinedEventFor(country) : null;
    const chamber = !!combined && combinedIsChamber(combined);
    if (!event && !chamber && !parliamentaryCountries.has(country)) return null;
    if (country === "serbia" && serbiaOffice !== "ASSEMBLY") return null;
    if (country === "bulgaria" && !bulgariaIsAssembly()) return null;
    if (country === "elsalvador" && elsalvadorOffice !== "LEGISLATIVE") return null;
    let id = `${country}-candidate-list`;
    if (event) id = "legislative-candidate-list";
    if (chamber) id = "combined-candidate-list";
    if (country === "nz") id = "nz-party-vote-summary";
    if (country === "canada") id = "canada-province-summary";
    if (country === "nigeria") id = "nigeria-chamber-candidate-list";      // the president's list is not a legislature
    if (country === "uk") {
      id = appLayout.classList.contains("scotland-election-selected") ? "scotland-candidate-list"
        : appLayout.classList.contains("senedd-election-selected") ? "senedd-candidate-list" : "uk-candidate-list";
    }
    if (panel.id !== id) return null;
    // A constituency's own results (shown on the right while its smaller map is open) are not the legislature: no projection status or government label is drawn for it.
    const summary = typeof constituencySummaries === "object" ? constituencySummaries[country] : null;
    if (summary && panel.querySelector(":scope > h3")?.textContent.trim() === summary.heading) return null;
    const sources = {
      thailand: () => thailandNationalResults, nepal: () => nepalNationalResults,
      malta: () => maltaNationalResults, denmark: () => denmarkNationalResults, faroe: () => faroeNationalResults,
      japan: () => japanNationalResults, russia: () => russiaResults, morocco: () => moroccoResults,
      antigua: () => antiguaResults, kazakhstan: () => kazakhstanResults, nz: () => nzResults,
      israel: () => israelResults, serbia: () => serbiaResults, bulgaria: () => bulgariaResults,
      sweden: () => swedenResults, canada: () => currentCanadaProvinceId === "british_columbia" ? bcResults : quebecResults,
      australia: () => australiaCurrent()?.results?.election,
      angola: () => ({ status: angolaResults?.meta.status, totalSeats: angolaResults?.seats.total }),
      nigeria: () => {
        const national = nigeriaResults?.[nigeriaChamber()]?.national;
        return { status: national && national.declared === national.totalSeats ? "FINAL" : "", totalSeats: national?.totalSeats };
      },
      // A German state's own page: decided once its seats are final (never while a count is going on).
      germany: () => {
        const summary = germanyConstituencyGeojsonCache[currentGermanyStateId]?.properties?.statewide_results;
        return germanyStatewideResultsDecided(summary) ? { status: "FINAL", totalSeats: summary.total_seats } : {};
      },
    };
    const data = sources[country]?.() || {};
    const reporting = [...panel.querySelectorAll(":scope > .reporting, :scope > .nz-live-reporting, :scope > .nz-live-reporting .reporting")].map(el => el.textContent).join(" ");
    let final = data.status === "FINAL" || data.isFinal === true || data.final === true || data.national?.seats?.final === true || /\bFINAL\b|all counted/i.test(reporting);
    let totalSeats = data.totalSeats || data.national?.totalMandat || null;
    if (["morocco", "antigua", "kazakhstan"].includes(country)) {
      final = totalSeats > 0 && data.parties?.length > 0
        && data.parties.reduce((sum, party) => sum + (party.totalSeats ?? party.seats ?? 0), 0) === totalSeats;
    }
    if (country === "russia") {
      final = data.federalDistrictIsFinal === true;
      totalSeats = 450;
    }
    if (country === "sweden") final = swedenIsCertified();
    if (country === "canada" && currentCanadaProvinceId === "quebec") final = !!quebecResults?.nationalParties?.length;
    if (country === "denmark" && totalSeats) {
      totalSeats += (denmarkFaroeFolketingResults?.totalSeats || 0) + (denmarkGreenlandFolketingResults?.totalSeats || 0);
    }
    return { country, final, totalSeats, upcoming: !!event || chamber, byElections: id === "uk-candidate-list", coalition: country === "israel" && israelCoalitionViewOn(),
      victoriaProjection: country === "australia" && australiaCode === "VIC" ? (australiaCurrent()?.results?.nationalProjection || {state:"TOO_EARLY"}) : null };
  }

  function setStatus(panel, label, state) {
    panel.dataset.parliamentProjection = state;
    let status = panel.querySelector(":scope > .parliament-projection-status");
    const sourceStatus = panel.querySelector(":scope > .call-state-badge");
    if (sourceStatus && state === "PENDING") {
      if (status) status.remove();
      sourceStatus.dataset.parliamentProjection = state;
      return;
    }
    if (!label) {
      if (status) status.remove();
      return;
    }
    if (!status) {
      status = document.createElement("span");
      status.className = "badge parliament-projection-status";
      panel.querySelector("h3,h4")?.insertAdjacentElement("afterend", status);
    }
    if (status.textContent !== label) status.textContent = label;
  }

  function badge(row, label, government = false) {
    const selector = government ? ".govt-type-badge" : ".parliament-outcome-badge";
    let element = row.querySelector(selector);
    if (!element && !government) element = [...row.querySelectorAll(".badge-winner")].find(el => !el.classList.contains("govt-type-badge"));
    if (!element) {
      element = document.createElement("span");
      row.firstElementChild.appendChild(element);
    }
    element.classList.add("badge", "badge-winner", government ? "govt-type-badge" : "parliament-outcome-badge");
    if (government) element.classList.add("parliament-government-badge");
    if (element.textContent !== label) element.textContent = label;
    const color = row.querySelector(".candidate-photo")?.style.backgroundColor || row.dataset.barColor || "#555";
    element.style.backgroundColor = color;
    element.style.color = contrastTextColor(hexToRgb(d3.color(color)?.formatHex() || "#555555"));
  }

  function clearOutcome(row, keepOutcome = false, keepGovernment = false, generatedOnly = false) {
    for (const element of row.querySelectorAll(".parliament-outcome-badge, .govt-type-badge")) {
      if (element.closest(".candidate-row") !== row) continue;
      if (generatedOnly && !element.matches(".parliament-outcome-badge, .parliament-government-badge")) continue;
      if (element.classList.contains("govt-type-badge") ? !keepGovernment : !keepOutcome) element.remove();
    }
  }

  // Once a government has formed, an election's parties read GOVERNMENT or OPPOSITION instead of LARGEST PARTY / MAJORITY / MINORITY (owner, 2026-12-10).
  // Which parties, per election, comes from /api/governments (app/services/government_formation.py).
  let governments = {};
  const GOVERNMENTS_REFRESH_MS = 10 * 60 * 1000;

  // The key of the election on screen, as ingestion/government_formations.json writes it. Elections that share a date in one country carry a third part.
  function governmentKey(country) {
    if (country === "germany") {
      if (germanyView !== "constituencies") return null;
      const date = germanyDatesFor(germanyYear)[currentGermanyStateId];
      return date ? `DEU:${date}:${currentGermanyStateId}` : null;
    }
    const key = window.certifiedResults?.countryKey() || null;
    if (country !== "uk") return key;
    if (appLayout.classList.contains("scotland-election-selected")) return `${key}:scotland`;
    if (appLayout.classList.contains("senedd-election-selected")) return `${key}:senedd`;
    return null;
  }

  // What the row calls its party: "Leader (ABBR)" gives ABBR (and the text around it); a row with no leader is the party's own name.
  function rowPartyNames(row) {
    const identity = row.firstElementChild?.cloneNode(true);
    if (!identity) return [];
    identity.querySelectorAll(".badge").forEach(el => el.remove());
    const text = identity.textContent.replace(/\s+/g, " ").trim();
    const abbr = text.match(/\(([^()]*)\)$/);
    return (abbr ? [abbr[1], text, text.slice(0, abbr.index)] : [text]).map(name => name.trim().toLowerCase());
  }

  // True when the panel now shows the government. If any governing party cannot be found among the rows, nothing is changed: a half-matched list would call
  // a governing party the opposition.
  function showGovernment(panel, formed) {
    const rows = primaryRows(panel).map(row => ({ row, names: rowPartyNames(row) }));
    const find = party => rows.filter(entry => entry.names.includes(party.toLowerCase()));
    if (!formed.government.length || !formed.government.every(party => find(party).length)) return false;
    const governing = new Set(formed.government.flatMap(find));
    const named = new Set((formed.opposition || []).flatMap(find));
    for (const entry of rows) {
      const independent = entry.names.some(name => /^(independents?|ind)$/.test(name));
      // A party with no seats is not in parliament, so it is neither; independents are not a party.
      const label = governing.has(entry) ? "GOVERNMENT" : !independent && (named.has(entry) || rowSettledSeats(entry.row) > 0) ? "OPPOSITION" : "";
      for (const element of entry.row.querySelectorAll(".badge-winner, .govt-type-badge")) {
        if (element.closest(".candidate-row") === entry.row && !element.classList.contains("government-status-badge")) element.remove();
      }
      let tag = entry.row.querySelector(".government-status-badge");
      if (!label) { tag?.remove(); continue; }
      if (!tag) {
        tag = document.createElement("span");
        tag.className = "badge badge-winner government-status-badge";
        entry.row.firstElementChild.appendChild(tag);
      }
      if (tag.textContent !== label) tag.textContent = label;
      const color = entry.row.querySelector(".candidate-photo")?.style.backgroundColor || entry.row.dataset.barColor || "#555";
      tag.style.backgroundColor = color;
      tag.style.color = contrastTextColor(hexToRgb(d3.color(color)?.formatHex() || "#555555"));
    }
    // The count is long over once a government sits: no "Too Early to Call" or "Awaiting results" above it.
    panel.querySelectorAll(":scope > .call-state-badge, :scope > .parliament-projection-status").forEach(el => el.remove());
    panel.dataset.parliamentProjection = "GOVERNMENT";
    return true;
  }

  function loadGovernments() {
    fetch("/api/governments")
      .then(response => (response.ok ? response.json() : null))
      .then(data => {
        if (!data) return;
        governments = data.elections || {};
        updateParliamentaryPanels();
      })
      .catch(() => {});                      // the lists keep their election labels until it answers
  }

  function updatePanel(panel) {
    const info = context(panel);
    if (!info) return;
    const formed = info.byElections ? null : governments[governmentKey(info.country)];
    if (formed && showGovernment(panel, formed)) return;
    // The panel may have shown another election's government before being redrawn for this one.
    panel.querySelectorAll(".government-status-badge").forEach(el => el.remove());
    if (info.victoriaProjection) {
      // Victoria renders its own mathematical seat/government assessment. Never
      // replace it with a generic pending status or infer finality from green.
      panel.dataset.parliamentProjection = info.victoriaProjection.state;
      if (info.victoriaProjection.state !== "PROJECTED") panel.querySelector(":scope > .parliament-projection-status")?.remove();
      return;
    }
    if (info.byElections) {
      const races = Object.values(UK_BYELECTIONS);
      const called = races.filter(race => race.declared || !race.pending).length;
      setStatus(panel, `${called}/${races.length} called`, "BY_ELECTIONS");
      return;
    }
    const rows = primaryRows(panel);
    const seats = rows.map(row => rowSettledSeats(row));
    if (!rows.length) return;
    if (!info.final) {
      rows.forEach(row => clearOutcome(row, false, false, true));
      const called = rows.some(row => [...row.querySelectorAll(".badge-winner")].some(el => /LARGEST|PROJECTED/i.test(el.textContent)));
      const votes = rows.some(row => row.querySelector("[data-lrm-votes]") || /\d.*%/.test(row.textContent));
      // No "Projected", "Projection pending" or "Awaiting results" label (owner's requests): the state is recorded on the panel and nothing is written.
      if (called && !info.upcoming) setStatus(panel, "", "PROJECTED");
      else if (info.upcoming || !votes) setStatus(panel, "", "UPCOMING");
      else setStatus(panel, "", "PENDING");
      return;
    }
    const known = seats.reduce((sum, count) => sum + (count || 0), 0);
    const total = info.totalSeats || (seats.every(count => count != null) ? known : null);
    if (!total || known > total) {
      rows.forEach(row => clearOutcome(row));
      setStatus(panel, "", "PENDING");
      return;
    }
    const ranked = rows.map((row, index) => ({ row, seats: seats[index] ?? 0 })).sort((a, b) => b.seats - a.seats);
    const remaining = total - known;
    const first = ranked[0];
    const second = ranked[1]?.seats || 0;
    if (first.seats <= second + remaining) {
      if (!remaining && first.seats === second) {
        for (const party of ranked) clearOutcome(party.row, party.seats === first.seats);
        for (const party of ranked.filter(party => party.seats === first.seats)) badge(party.row, "TIED LARGEST");
        setStatus(panel, "", "TIED");
      } else {
        rows.forEach(row => clearOutcome(row));
        setStatus(panel, "", "PENDING");
      }
      return;
    }
    for (const party of ranked.slice(1)) {
      clearOutcome(party.row);
    }
    badge(first.row, info.coalition ? "LARGEST BLOC" : "LARGEST PARTY");
    if (first.seats * 2 > total) badge(first.row, "MAJORITY", true);
    else if ((first.seats + remaining) * 2 <= total) badge(first.row, "MINORITY", true);
    else clearOutcome(first.row, true);
    setStatus(panel, "", "FINAL");
  }

  function updateParliamentaryPanels() {
    document.querySelectorAll(roots).forEach(updatePanel);
  }
  window.ResultPresentation = { updateParliamentaryPanels };

  function queue(root) {
    if (!root) return;
    pending.add(root);
    if (scheduled) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      const work = [...pending];
      pending.clear();
      for (const panel of work) {
        if (!panel.isConnected) continue;
        compactMetadata(panel);
        ensurePortraits(panel);
        orderBySeats(panel);
        nationalHeading(panel);
        updatePanel(panel);
      }
    });
  }
  new MutationObserver(records => {
    for (const record of records) {
      const target = record.target instanceof Element ? record.target : record.target.parentElement;
      queue(target?.closest(roots));
      for (const node of record.addedNodes) {
        if (!(node instanceof HTMLElement)) continue;
        if (node.matches(roots)) queue(node);
        node.querySelectorAll(roots).forEach(queue);
      }
    }
  }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["src"] });
  document.addEventListener("lrm:update", event => queue(event.target.closest(roots)));
  document.querySelectorAll(roots).forEach(queue);
  loadGovernments();
  setInterval(loadGovernments, GOVERNMENTS_REFRESH_MS);
})();

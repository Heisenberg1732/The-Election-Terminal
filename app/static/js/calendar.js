// Elections calendar: a top-bar button that opens a month grid with a day-details sidebar (see improvements.txt, "ELECTIONS CALENDAR").
// Read-only: it only calls /api/election-calendar and never changes the map, year, zoom, pen or broadcast state underneath.
// Election dates are CIVIL dates ("YYYY-MM-DD" strings, never parsed with new Date(string)); poll-closing times arrive as UTC instants and are formatted in THIS device's own time zone.
(function () {
  "use strict";
  const button = document.getElementById("calendar-btn");
  if (!button) return;

  const MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
  const WEEKDAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
  const MAX_CHIPS = 3;
  const pad = (n) => String(n).padStart(2, "0");
  const key = (y, m, d) => `${y}-${pad(m)}-${pad(d)}`;                                     // m is 1-12
  const zone = () => { try { return Intl.DateTimeFormat().resolvedOptions().timeZone || "UTC"; } catch (e) { return "UTC"; } };
  const todayParts = () => { const n = new Date(); return { y: n.getFullYear(), m: n.getMonth() + 1, d: n.getDate() }; };
  const daysIn = (y, m) => new Date(Date.UTC(y, m, 0)).getUTCDate();
  const weekdayOf = (y, m, d) => new Date(Date.UTC(y, m - 1, d)).getUTCDay();
  const esc = (s) => String(s == null ? "" : s).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
  const longDate = (iso) => {
    const [y, m, d] = iso.split("-").map(Number);
    return new Intl.DateTimeFormat("en-US", { dateStyle: "full", timeZone: "UTC" }).format(new Date(Date.UTC(y, m - 1, d)));
  };

  let overlay = null, grid = null, side = null, live = null, monthSel = null, yearSel = null;
  let view = null, selected = null, generation = 0, midnightTimer = null;
  const cache = new Map();                                                                  // "YYYY-M" -> last good response (revalidated on every view)
  const pending = new Map();                                                                // "YYYY-M" -> the request on its way, so a month is never asked for twice at once
  let lastError = null, refocus = false;

  function build() {
    overlay = document.createElement("div");
    overlay.id = "calendar-overlay";
    overlay.className = "cal-overlay";
    overlay.setAttribute("role", "dialog");
    overlay.setAttribute("aria-label", "Election calendar");
    overlay.hidden = true;
    overlay.innerHTML = `
      <div class="cal-main">
        <div class="cal-head">
          <button type="button" class="cal-nav" data-nav="-1" aria-label="Previous month">&#9664;</button>
          <select class="cal-month" aria-label="Month">${MONTHS.map((n, i) => `<option value="${i + 1}">${n}</option>`).join("")}</select>
          <select class="cal-year" aria-label="Year"></select>
          <button type="button" class="cal-nav" data-nav="1" aria-label="Next month">&#9654;</button>
          <button type="button" class="cal-today-btn">Today</button>
          <button type="button" class="cal-close" aria-label="Close calendar">&times;</button>
        </div>
        <div class="cal-weekdays" aria-hidden="true">${WEEKDAYS.map((d) => `<span>${d}</span>`).join("")}</div>
        <div class="cal-grid" role="grid" aria-label="Month"></div>
        <div class="cal-note hint"></div>
      </div>
      <aside class="cal-side" aria-label="Day details"></aside>
      <div class="cal-live" aria-live="polite" role="status"></div>`;
    document.body.appendChild(overlay);
    grid = overlay.querySelector(".cal-grid");
    side = overlay.querySelector(".cal-side");
    live = overlay.querySelector(".cal-live");
    monthSel = overlay.querySelector(".cal-month");
    yearSel = overlay.querySelector(".cal-year");
    const nowYear = todayParts().y;
    for (let y = Math.min(2020, nowYear - 1); y <= nowYear + 8; y++) yearSel.insertAdjacentHTML("beforeend", `<option value="${y}">${y}</option>`);
    overlay.querySelectorAll(".cal-nav").forEach((b) => b.addEventListener("click", () => shift(Number(b.dataset.nav))));
    overlay.querySelector(".cal-today-btn").addEventListener("click", () => goToday());
    overlay.querySelector(".cal-close").addEventListener("click", () => close());
    monthSel.addEventListener("change", () => setView(view.y, Number(monthSel.value)));
    yearSel.addEventListener("change", () => setView(Number(yearSel.value), view.m));
    grid.addEventListener("click", (e) => { const cell = e.target.closest("[data-date]"); if (cell) select(cell.dataset.date); });
    grid.addEventListener("keydown", onGridKey);
    document.addEventListener("keydown", (e) => { if (e.key === "Escape" && !overlay.hidden) { e.stopPropagation(); close(); } });
  }

  function ensureYearOption(y) {
    if (!yearSel.querySelector(`option[value="${y}"]`)) yearSel.insertAdjacentHTML("beforeend", `<option value="${y}">${y}</option>`);
  }

  function setView(y, m, announce = true) {
    if (m < 1) { y -= 1; m = 12; } else if (m > 12) { y += 1; m = 1; }
    if (y < 2000 || y > 2100) return;
    view = { y, m };
    ensureYearOption(y);
    monthSel.value = String(m);
    yearSel.value = String(y);
    if (!selected || selected.slice(0, 7) !== `${y}-${pad(m)}`) {
      const t = todayParts();
      selected = t.y === y && t.m === m ? key(t.y, t.m, t.d) : key(y, m, 1);               // a month other than this one selects its 1st; this month selects Today
    }
    if (announce) live.textContent = `${MONTHS[m - 1]} ${y}`;
    load();
  }
  function shift(delta) { refocus = true; setView(view.y, view.m + delta); }
  function goToday() {
    const t = todayParts();
    selected = key(t.y, t.m, t.d);
    setView(t.y, t.m);
  }

  function request(y, m) {
    const ck = `${y}-${m}`;
    if (!pending.has(ck)) {
      pending.set(ck, fetch(`/api/election-calendar?year=${y}&month=${m}`)
        .then((r) => { if (!r.ok) throw new Error(String(r.status)); return r.json(); })
        .then((data) => { cache.set(ck, data); return data; })
        .finally(() => pending.delete(ck)));
    }
    return pending.get(ck);
  }

  // Months are fetched before they are asked for, so opening the calendar or turning a page shows its entries at once.
  function prefetch(y, m) {
    if (m < 1) { y -= 1; m = 12; } else if (m > 12) { y += 1; m = 1; }
    if (y >= 2000 && y <= 2100 && !cache.has(`${y}-${m}`)) request(y, m).catch(() => {});       // a failure is reported when the month is opened
  }
  const prefetchAround = (y, m) => { prefetch(y, m); prefetch(y, m + 1); prefetch(y, m - 1); };
  const prefetchThisMonth = () => { const t = todayParts(); prefetchAround(t.y, t.m); };

  function load() {
    const my = view.y, mm = view.m, token = ++generation;                                   // a later month selection invalidates an earlier response
    const ck = `${my}-${mm}`;
    render(cache.get(ck) || null);
    request(my, mm)
      .then((data) => {
        lastError = null;
        if (token === generation) render(data);
      })
      .catch(() => {
        if (token !== generation) return;
        lastError = "Could not refresh the calendar" + (cache.get(ck) ? "; showing the last data received." : ".");
        render(cache.get(ck) || null);
      });
    prefetchAround(my, mm);                                                                 // the arrows' months, asked for while this one is on screen
  }

  const titleOf = (e) => (e.iso3 === "USA" ? String(e.title).replace(/\s*\([^)]*\)$/, "") : e.title);    // "U.S. Runoff Elections (LA)" -> "U.S. Runoff Elections"

  // "GMT-5 (Eastern Standard Time)" for this device on the selected day (summer time changes it): the offset and the name in full, no abbreviation.
  function zoneLabel(iso) {
    const [y, m, d] = iso.split("-").map(Number);
    const noon = new Date(Date.UTC(y, m - 1, d, 12));
    const part = (style) => {
      try {
        return (new Intl.DateTimeFormat("en-US", { timeZone: zone(), timeZoneName: style }).formatToParts(noon).find((p) => p.type === "timeZoneName") || {}).value || "";
      } catch (e) { return ""; }
    };
    const offset = part("shortOffset") || part("short") || "GMT";
    const name = part("long");
    return name && !/^(GMT|UTC)[+-]/.test(name) && name !== offset ? `${offset} (${name})` : offset;
  }

  function eventsByDay(data) {
    const map = new Map();
    ((data && data.events) || []).forEach((e) => { if (!map.has(e.date)) map.set(e.date, []); map.get(e.date).push(e); });
    return map;
  }

  function render(data) {
    const { y, m } = view;
    const byDay = eventsByDay(data);
    const t = todayParts(), todayKey = key(t.y, t.m, t.d);
    const lead = weekdayOf(y, m, 1);
    const total = Math.ceil((lead + daysIn(y, m)) / 7) * 7;
    const cells = [];
    for (let i = 0; i < total; i++) {
      const dt = new Date(Date.UTC(y, m - 1, 1 - lead + i));
      const cy = dt.getUTCFullYear(), cm = dt.getUTCMonth() + 1, cd = dt.getUTCDate();
      const k = key(cy, cm, cd), evs = byDay.get(k) || [];
      const inMonth = cm === m;
      const chips = evs.slice(0, MAX_CHIPS).map((e) => `<span class="cal-chip" title="${esc(e.country)} — ${esc(titleOf(e))}">${e.flag ? `<img loading="lazy" decoding="async" src="/static/images/flags/${esc(e.flag)}" alt="">` : ""}<span>${esc(e.country)}: ${esc(titleOf(e))}</span></span>`).join("");
      const more = evs.length > MAX_CHIPS ? `<span class="cal-more">+${evs.length - MAX_CHIPS} more</span>` : "";
      const label = `${longDate(k)}${k === todayKey ? ", today" : ""}${evs.length ? `, ${evs.length} election${evs.length === 1 ? "" : "s"}` : ", no elections recorded"}`;
      cells.push(`<button type="button" role="gridcell" class="cal-cell${inMonth ? "" : " cal-out"}${k === todayKey ? " cal-today" : ""}${k === selected ? " cal-selected" : ""}" data-date="${k}" tabindex="${k === selected ? 0 : -1}" aria-label="${esc(label)}" aria-selected="${k === selected}"><span class="cal-num">${cd}${k === todayKey ? '<i class="cal-today-mark">Today</i>' : ""}</span>${chips}${more}</button>`);
    }
    const hadFocus = overlay.contains(document.activeElement) || document.activeElement === document.body;
    const onDay = grid.contains(document.activeElement);                                    // the refreshed month replaces the cells: keep the keyboard on its day
    grid.innerHTML = cells.join("");
    if ((hadFocus && refocus) || onDay) { const sel = grid.querySelector('.cal-selected'); if (sel) sel.focus(); }
    refocus = false;
    overlay.querySelector(".cal-note").textContent = (lastError ? lastError + " " : "") + ((data && data.coverage) || "");
    renderSide(data, byDay);
  }

  function formatClose(iso, civilDate) {
    const when = new Date(iso);
    const z = zone();
    const time = new Intl.DateTimeFormat("en-US", { hour: "numeric", minute: "2-digit", timeZone: z, timeZoneName: "short" }).format(when);
    const parts = new Intl.DateTimeFormat("en-CA", { year: "numeric", month: "2-digit", day: "2-digit", timeZone: z }).format(when);   // YYYY-MM-DD in the viewer's zone
    return parts === civilDate ? time : `${time} on ${new Intl.DateTimeFormat("en-US", { month: "short", day: "numeric", timeZone: z }).format(when)}`;
  }

  function renderSide(data, byDay) {
    const evs = byDay.get(selected) || [];
    const parts = [`<h3 class="cal-side-date">${esc(longDate(selected))}</h3>`, `<div class="hint cal-zone">Times shown in your time zone: ${esc(zoneLabel(selected))}</div>`];
    if (!evs.length) parts.push('<p class="hint">No elections recorded for this day.</p>');
    evs.forEach((e) => {
      const closes = (e.closes || []).filter((c) => c.utc).sort((a, b) => a.utc.localeCompare(b.utc));
      let closeHtml;
      if (!closes.length) closeHtml = '<div class="hint">Poll-closing time not confirmed.</div>';
      else {
        const instants = new Set(closes.map((c) => c.utc));
        const split = instants.size > 1;
        closeHtml = `<div class="cal-closes-head">${split ? "Polls close at different times by region:" : "Polls close:"}</div><ul class="cal-closes">${closes.map((c) => {
          const end = c.utcEnd ? ` &ndash; ${esc(formatClose(c.utcEnd, e.date))}` : "";
          const qualifier = c.basis === "statutory-range" ? "local hours vary" : c.basis === "local-examples" ? "local examples" : c.basis === "assumed" ? "assumed" : c.basis === "unconfirmed" ? "unconfirmed" : "";
          return `<li><span>${esc(c.region)}</span><span>${esc(formatClose(c.utc, e.date))}${end}${qualifier ? ` <em>(${esc(qualifier)})</em>` : ""}</span></li>`;
        }).join("")}</ul>`;
      }
      // A settled date needs no label; only one still open (expected, deadline, if required...) says so.
      const statusNote = e.status && e.status !== "scheduled" && e.status !== "confirmed" ? `<span class="cal-status">${esc(e.status)}</span>` : "";
      parts.push(`<section class="cal-event"><div class="cal-event-title">${e.flag ? `<img loading="lazy" decoding="async" src="/static/images/flags/${esc(e.flag)}" alt="">` : ""}<strong>${esc(e.country)}</strong> ${statusNote}</div><div>${esc(titleOf(e))}</div>${e.link ? `<a class="cal-view" href="${esc(e.link)}">${e.iso3 === "USA" ? "View the U.S. map" : "View this election"} &rarr;</a>` : ""}${closeHtml}</section>`);
    });
    // Undated planning entries do not belong to the selected calendar day.
    // Keep them in the catalogue/API, without repeating a global list here.
    side.innerHTML = parts.join("");
  }

  function select(iso, announce = true) {
    selected = iso;
    const [y, m] = iso.split("-").map(Number);
    if (y !== view.y || m !== view.m) { setView(y, m, false); return; }
    render(cache.get(`${view.y}-${view.m}`) || null);
    const cell = grid.querySelector(`[data-date="${iso}"]`);
    if (cell) cell.focus();
    const n = ((cache.get(`${view.y}-${view.m}`) || {}).events || []).filter((e) => e.date === iso).length;
    if (announce !== false) live.textContent = `${longDate(iso)}: ${n} election${n === 1 ? "" : "s"}`;
  }

  function onGridKey(e) {
    refocus = true;
    const steps = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };
    if (steps[e.key]) {
      e.preventDefault();
      const [y, m, d] = selected.split("-").map(Number);
      const next = new Date(Date.UTC(y, m - 1, d + steps[e.key]));
      select(key(next.getUTCFullYear(), next.getUTCMonth() + 1, next.getUTCDate()));
    } else if (e.key === "PageUp" || e.key === "PageDown") {
      e.preventDefault();
      shift(e.key === "PageUp" ? -1 : 1);
    }
  }

  function scheduleMidnight() {
    clearTimeout(midnightTimer);
    const n = new Date(), next = new Date(n.getFullYear(), n.getMonth(), n.getDate() + 1, 0, 0, 1);
    midnightTimer = setTimeout(() => { if (!overlay.hidden) render(cache.get(`${view.y}-${view.m}`) || null); scheduleMidnight(); }, next - n);   // moves only the Today marker; the browsed month stays
  }

  function placeOverlay() {
    const bar = document.getElementById("ticker-bar") || document.querySelector("header");
    overlay.style.top = `${Math.max(0, Math.round(bar ? bar.getBoundingClientRect().bottom : 0))}px`;
  }
  window.addEventListener("resize", () => { if (overlay && !overlay.hidden) placeOverlay(); });

  function open() {
    if (!overlay) build();
    const settings = document.getElementById("settings-dropdown");
    if (settings) settings.classList.remove("open");
    overlay.hidden = false;
    placeOverlay();
    button.setAttribute("aria-expanded", "true");
    const t = todayParts();
    selected = key(t.y, t.m, t.d);                                                           // a fresh opening starts on this device's current month, Today selected
    setView(t.y, t.m);
    scheduleMidnight();
    overlay.querySelector(`[data-date="${selected}"]`)?.focus();
  }
  function close() {
    if (!overlay || overlay.hidden) return;
    overlay.hidden = true;
    button.setAttribute("aria-expanded", "false");
    clearTimeout(midnightTimer);
    generation++;                                                                            // an in-flight response must not repaint a closed calendar
    button.focus();
  }

  button.addEventListener("click", () => (overlay && !overlay.hidden ? close() : open()));
  document.addEventListener("visibilitychange", () => { if (!document.hidden && overlay && !overlay.hidden) render(cache.get(`${view.y}-${view.m}`) || null); });   // recheck the clock and zone on return
  button.addEventListener("pointerenter", prefetchThisMonth);
  button.addEventListener("focus", prefetchThisMonth);
  prefetchThisMonth();                                                                      // in the background from the start, so it is here before the first click
  window.CalendarUi = { open, close };
})();

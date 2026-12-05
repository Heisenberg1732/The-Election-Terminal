// Site-wide news ticker: fetches /api/ticker, renders a seamless
// right-to-left scrolling marquee, and listens on /ws/live for a
// "ticker_interrupt" push (a marquee/key race just got called) to refresh
// immediately and flash that item rather than waiting for the next poll.
(function () {
  const FETCH_INTERVAL_MS = 25000;
  const PX_PER_SECOND = 70;
  const INTERRUPT_FLASH_MS = 6000;

  const track = document.getElementById("ticker-track");
  if (!track) return;

  // US time zones, each named for the largest city in it rather than the
  // zone's own name, read live via Intl (not hand-computed UTC offsets) so DST
  // is always correct. Phoenix is the largest city in the Mountain zone but
  // does not observe daylight saving, so Denver stands for the part of the
  // zone that does; the two share one entry whenever they read the same time.
  const US_CLOCKS = [
    ["New York", "America/New_York"],
    ["Chicago", "America/Chicago"],
    ["Denver", "America/Denver"],
    ["Phoenix", "America/Phoenix"],
    ["Los Angeles", "America/Los_Angeles"],
    ["Anchorage", "America/Anchorage"],
    ["Honolulu", "Pacific/Honolulu"],
  ];
  const CLOCK_ITEM_ID_1 = "__live_clock_1__";
  const CLOCK_ITEM_ID_2 = "__live_clock_2__";

  // The world ticker (window.tickerScope === "world": the world map and every
  // non-US country map) shows major world cities instead of the US zones,
  // labelled by city since an abbreviation like "GMT+9" says little. Each is
  // read live via Intl so daylight saving is always right.
  const WORLD_CLOCK_CITIES = [
    ["New York", "America/New_York"],
    ["London", "Europe/London"],
    ["Tokyo", "Asia/Tokyo"],
    ["Los Angeles", "America/Los_Angeles"],
    ["Sydney", "Australia/Sydney"],
    ["Moscow", "Europe/Moscow"],
    ["Shanghai", "Asia/Shanghai"],
    ["Paris", "Europe/Paris"],
  ];

  // Local time(s) for a country's own map: one entry per time zone in the
  // country (and its overseas territories shown on the map), [label, IANA
  // zone]. Read live via Intl so daylight saving is always right.
  const COUNTRY_CLOCKS = {
    uk: [["United Kingdom", "Europe/London"]],
    hungary: [["Hungary", "Europe/Budapest"]],
    thailand: [["Thailand", "Asia/Bangkok"]],
    nepal: [["Nepal", "Asia/Kathmandu"]],
    malta: [["Malta", "Europe/Malta"]],
    denmark: [["Copenhagen", "Europe/Copenhagen"], ["Faroe Islands", "Atlantic/Faroe"], ["Nuuk", "America/Nuuk"], ["Pituffik", "America/Thule"], ["Ittoqqortoormiit", "America/Scoresbysund"], ["Danmarkshavn", "America/Danmarkshavn"]],
    faroe: [["Faroe Islands", "Atlantic/Faroe"]],
    japan: [["Japan", "Asia/Tokyo"]],
    barbados: [["Barbados", "America/Barbados"]],
    sweden: [["Sweden", "Europe/Stockholm"]],
    russia: [["Kaliningrad", "Europe/Kaliningrad"], ["Moscow", "Europe/Moscow"], ["Samara", "Europe/Samara"], ["Yekaterinburg", "Asia/Yekaterinburg"], ["Omsk", "Asia/Omsk"], ["Krasnoyarsk", "Asia/Krasnoyarsk"], ["Irkutsk", "Asia/Irkutsk"], ["Yakutsk", "Asia/Yakutsk"], ["Vladivostok", "Asia/Vladivostok"], ["Magadan", "Asia/Magadan"], ["Kamchatka", "Asia/Kamchatka"]],
    morocco: [["Morocco", "Africa/Casablanca"]],
    algeria: [["Algeria", "Africa/Algiers"]],
    antigua: [["Antigua and Barbuda", "America/Antigua"]],
    kazakhstan: [["Kazakhstan", "Asia/Almaty"]],
    israel: [["Israel", "Asia/Jerusalem"]],
    serbia: [["Serbia", "Europe/Belgrade"]],
    latvia: [["Latvia", "Europe/Riga"]],
    bulgaria: [["Bulgaria", "Europe/Sofia"]],
    australia: [["Sydney", "Australia/Sydney"], ["Adelaide", "Australia/Adelaide"], ["Brisbane", "Australia/Brisbane"], ["Darwin", "Australia/Darwin"], ["Perth", "Australia/Perth"]],
    nz: [["Auckland", "Pacific/Auckland"], ["Chatham Islands", "Pacific/Chatham"]],
    germany: [["Germany", "Europe/Berlin"]],
    spain: [["Madrid", "Europe/Madrid"], ["Canary Islands", "Atlantic/Canary"]],
    taiwan: [["Taipei", "Asia/Taipei"]],
    gambia: [["Banjul", "Africa/Banjul"]],
    portugal: [["Lisbon", "Europe/Lisbon"], ["Azores", "Atlantic/Azores"]],
    iceland: [["Iceland", "Atlantic/Reykjavik"]],
    peru: [["Peru", "America/Lima"]],
    colombia: [["Colombia", "America/Bogota"]],
    costarica: [["Costa Rica", "America/Costa_Rica"]],
    italy: [["Rome", "Europe/Rome"]],
    poland: [["Warsaw", "Europe/Warsaw"]],
    slovakia: [["Bratislava", "Europe/Bratislava"]],
    andorra: [["Andorra la Vella", "Europe/Andorra"]],
    slovenia: [["Ljubljana", "Europe/Ljubljana"]],
    estonia: [["Tallinn", "Europe/Tallinn"]],
    mongolia: [["Ulaanbaatar", "Asia/Ulaanbaatar"]],
    ...Object.fromEntries((window.COMBINED_MANIFEST ? window.COMBINED_MANIFEST.events : []).map((ev) => [ev.key, [[ev.clock, ev.timezone]]])),
    ...Object.fromEntries((window.PRESIDENTIAL_MANIFEST ? window.PRESIDENTIAL_MANIFEST.events : []).map((ev) => [ev.key, [[ev.clock, ev.timezone]]])),
    ...Object.fromEntries((window.LEGISLATIVE_MANIFEST ? window.LEGISLATIVE_MANIFEST.events : []).map((ev) => [ev.key, [[ev.clock, ev.timezone]]])),
    switzerland: [["Bern", "Europe/Zurich"]],
    elsalvador: [["San Salvador", "America/El_Salvador"]],
    france: [["Paris", "Europe/Paris"], ["Guadeloupe/Martinique", "America/Martinique"], ["Cayenne", "America/Cayenne"], ["Réunion", "Indian/Reunion"], ["Mayotte", "Indian/Mayotte"]],
    brazil: [["Fernando de Noronha", "America/Noronha"], ["Brasília", "America/Sao_Paulo"], ["Manaus", "America/Manaus"], ["Rio Branco", "America/Rio_Branco"]],
    canada: [["St. John's", "America/St_Johns"], ["Halifax", "America/Halifax"], ["Toronto", "America/Toronto"], ["Winnipeg", "America/Winnipeg"], ["Regina", "America/Regina"], ["Edmonton", "America/Edmonton"], ["Whitehorse", "America/Whitehorse"], ["Vancouver", "America/Vancouver"]],
  };

  function formatCityTime(city, tz, now, withOffset) {
    const parts = new Intl.DateTimeFormat("en-US", {
      timeZone: tz, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true, timeZoneName: "shortOffset",
    }).formatToParts(now);
    const get = (type) => parts.find((p) => p.type === type)?.value || "";
    const offset = get("timeZoneName").replace("GMT", "UTC") || "UTC";
    const time = `${get("hour")}:${get("minute")}:${get("second")} ${get("dayPeriod")}`;
    return withOffset ? `${city} ${time} (${offset})` : `${city} ${time}`;
  }

  // One entry per distinct local time: zones that read the same right now
  // (e.g. Edmonton and Regina outside summer time) share an entry.
  function zonesText(zones, now) {
    const entries = [];
    zones.forEach(([city, tz]) => {
      const parts = new Intl.DateTimeFormat("en-US", {
        timeZone: tz, hour: "numeric", minute: "2-digit", second: "2-digit", hour12: true, timeZoneName: "shortOffset",
      }).formatToParts(now);
      const get = (type) => parts.find((p) => p.type === type)?.value || "";
      const offset = (get("timeZoneName") || "GMT").replace("GMT", "UTC");
      const time = `${get("hour")}:${get("minute")}:${get("second")} ${get("dayPeriod")}`;
      const same = entries.find((e) => e.offset === offset);
      if (same) same.cities.push(city);
      else entries.push({ cities: [city], time, offset });
    });
    return entries
      .map((e) => (entries.length > 1 ? `${e.cities.join(" / ")} ${e.time} (${e.offset})` : `${e.cities[0]} ${e.time}`))
      .join("   ·   ");
  }

  function clockText() {
    const now = new Date();
    if (window.tickerScope === "country" && COUNTRY_CLOCKS[window.tickerCountry]) {
      return zonesText(COUNTRY_CLOCKS[window.tickerCountry], now);
    }
    if (window.tickerScope === "world" || window.tickerScope === "world-empty") {
      return WORLD_CLOCK_CITIES.map(([city, tz]) => formatCityTime(city, tz, now, false)).join("   ·   ");
    }
    return zonesText(US_CLOCKS, now);
  }

  // One lap of the marquee. The track holds two laps so it loops seamlessly; each lap is at least as wide as the bar, so a
  // short lap (e.g. just the clock) is never shown twice side by side on screen.
  function copyHtml(inner) {
    const minWidth = (track.parentElement && track.parentElement.clientWidth) || 0;
    return `<span class="ticker-copy" style="min-width:${minWidth}px">${inner}</span>`;
  }

  let lastIds = null;

  function renderItems(items) {
    if (!items.length) {
      // No news for this scope (e.g. a country with no recent headlines):
      // still show the live clock, never a blank bar.
      const clockOnly = `<span class="ticker-item" data-item-id="${CLOCK_ITEM_ID_1}" data-clock="true">${escapeHtml(clockText())}</span>`;
      track.innerHTML = copyHtml(clockOnly) + copyHtml(clockOnly);
      track.style.animation = "none";
      void track.offsetWidth;
      track.style.animation = `ticker-scroll ${Math.max(track.scrollWidth / 2 / PX_PER_SECOND, 8)}s linear infinite`;
      lastIds = [];
      return;
    }
    // The live clock isn't one of the server's rotating items — spliced in
    // twice per lap here, right at the poll/headline seam both ways
    // (after the last poll & before headlines, and after the last
    // headline & before polls come back around), so it reads as a
    // transition marker between those two groups rather than an
    // interruption mid-group. Its own text is kept current by the
    // setInterval below, independent of this (infrequent) full re-render,
    // so it never looks stale between ticker fetches.
    const pollItems = [];                                               // the ticker carries no polling items any more (results and headlines only)
    const headlineItems = items.filter((i) => i.kind === "headline");
    const otherItems = items.filter((i) => i.kind !== "headline");
    const clockItem = (id) => ({ id, text: clockText(), is_key: false, isClock: true });
    // A clock closes each group of items (polls, then headlines) -- at most one clock between any two groups, and never two
    // in a row, even where one lap ends and the next begins (the track repeats the lap for a seamless loop).
    const groups = [[...otherItems, ...pollItems], headlineItems].filter((g) => g.length);
    const allItems = [];
    groups.forEach((g, i) => allItems.push(...g, clockItem(i === 0 ? CLOCK_ITEM_ID_1 : CLOCK_ITEM_ID_2)));
    // Rendered twice back-to-back so translateX(-50%) loops seamlessly —
    // one visible copy scrolls off exactly as the next begins.
    const html = allItems
      .map((item) => `<span class="ticker-item${item.is_key ? " key" : ""}" data-item-id="${item.id}"${item.isClock ? ' data-clock="true"' : ""}>${escapeHtml(item.text)}</span>`)
      .join("");
    track.innerHTML = copyHtml(html) + copyHtml(html);

    // Restart the animation from position zero, then set its duration from
    // the freshly-rendered width so scroll speed (px/sec) stays constant
    // regardless of how much content is in the loop. -50% only travels one
    // copy's width, so duration is based on half of scrollWidth, not all of it.
    track.style.animation = "none";
    void track.offsetWidth; // force reflow so the animation restart takes effect
    const oneCopyWidth = track.scrollWidth / 2;
    const duration = Math.max(oneCopyWidth / PX_PER_SECOND, 8);
    track.style.animation = `ticker-scroll ${duration}s linear infinite`;
  }

  function escapeHtml(s) {
    const div = document.createElement("div");
    div.textContent = s;
    return div.innerHTML;
  }

  function flashItem(id) {
    document.querySelectorAll(`[data-item-id="${CSS.escape(id)}"]`).forEach((el) => {
      el.classList.add("interrupt");
      setTimeout(() => el.classList.remove("interrupt"), INTERRUPT_FLASH_MS);
    });
  }

  // Set by map_app.js (window.tickerScope) whenever the World Map is on
  // screen vs. a real country (see setWorldNavVisible) -- "world" pulls
  // real international election headlines instead of this app's own US
  // results/polls-closed/key-race-poll ticker (see routes_ticker.py /
  // ticker_service.build_world_ticker_items). Defaults to "us" so a page
  // that never touches window.tickerScope at all (there is no map on it,
  // or map_app.js hasn't run yet) behaves exactly as it always has.
  function currentTickerUrl() {
    if (window.tickerScope === "country" && window.tickerCountry) {
      return `/api/ticker?scope=country&country=${encodeURIComponent(window.tickerCountry)}`;
    }
    return window.tickerScope === "world" ? "/api/ticker?scope=world" : "/api/ticker?scope=us";
  }

  function fetchTicker(onNewCalledItem) {
    // The empty 2027 world shell has no election headlines to show (and 2026 ones must not be relabeled 2027):
    // just the shared ticker shell with the live clock.
    if (window.tickerScope === "world-empty") {
      if (lastIds === null || lastIds.length) {
        lastIds = [];
        renderItems([]);
      }
      return;
    }
    fetch(currentTickerUrl())
      .then((r) => r.json())
      .then((data) => {
        let items = data.items || [];
        // The world and country tickers carry headlines only. If a stale
        // server ever answers one with the US results/polls ticker, drop
        // everything that isn't a headline rather than show US polling on a
        // non-US map.
        if (window.tickerScope === "world" || window.tickerScope === "country") {
          items = items.filter((i) => i.kind === "headline");
        }
        const ids = items.map((i) => i.id);
        const idsChanged = !lastIds || ids.length !== lastIds.length || ids.some((id, i) => id !== lastIds[i]);
        if (!idsChanged) return;

        const previousIds = new Set(lastIds || []);
        lastIds = ids;
        renderItems(items);

        if (onNewCalledItem) {
          const freshInterrupts = items.filter((i) => i.interrupt && !previousIds.has(i.id));
          freshInterrupts.forEach((i) => flashItem(i.id));
        }
      })
      .catch(() => {
        // Transient fetch failure — leave whatever's currently scrolling in
        // place rather than clearing the ticker; the next interval retries.
      });
  }

  fetchTicker();
  setInterval(() => fetchTicker(), FETCH_INTERVAL_MS);

  // map_app.js calls this the moment window.tickerScope flips (world map
  // <-> a real country) so the ticker's content switches immediately
  // rather than waiting up to FETCH_INTERVAL_MS for its next regular poll.
  window.refreshTicker = () => fetchTicker();

  // Updates the clock item's text in place every second — deliberately NOT
  // a full renderItems() call, which would restart the scroll animation
  // (visible jump) every single second. Re-queries the DOM each tick
  // rather than caching element refs, since renderItems replaces
  // track.innerHTML wholesale on every ~25s fetch/interrupt.
  setInterval(() => {
    const text = clockText();
    document.querySelectorAll('[data-clock="true"]').forEach((el) => { el.textContent = text; });
  }, 1000);

  const wsProto = window.location.protocol === "https:" ? "wss" : "ws";
  const ws = new WebSocket(`${wsProto}://${window.location.host}/ws/live`);
  ws.onmessage = (event) => {
    let msg;
    try {
      msg = JSON.parse(event.data);
    } catch {
      return;
    }
    if (msg.type === "ticker_interrupt") {
      fetchTicker(true);
    }
  };
})();

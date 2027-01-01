// An election still to come shows the same count-progress block as every other: the empty bar, "0.0% Expected Vote In", "0 Votes Left" (owner, 2026-12-31).
// It goes under the candidate or party list in the side panels and on a selected area's card. U.S. race panels draw it themselves (renderRaceSummaryBody, which knows whether
// polls have closed); this covers the rest from one place, so a new map needs no code of its own. Nothing is added to a panel that already shows a count or a figure, and
// nothing once the election date has passed. Loaded after map_app.js and certified_results.js and relies on their globals.
(function () {
  "use strict";
  const MARK = "upcoming-count";
  const PANELS = "#county-panel [id$='-candidate-list'], #us-president-list, #canada-province-summary, #nz-party-vote-summary, #race-selector [id$='-detail']";
  const COUNT = ".reporting, .reporting-bar, .expected-votes-left, .nz-live-reporting, .aus-vote-progress";
  const FIGURE_RE = /\d\s*%|\d[\d,]*\s+(?:votes?|seats?)\b/i;
  // certified_results.js names the round already reached; a map still to vote in two rounds is upcoming until the last of them.
  const LAST_ROUND = { france: "2027-04-25" };
  const US_2028 = { PRES_GENERAL: "2028-11-07", PRES_DEM_PRIMARY: "2028-01-01", PRES_REP_PRIMARY: "2028-01-01" };      // primaries: gone by the start of the primary season

  const today = () => {
    const now = new Date();
    return `${now.getFullYear()}-${String(now.getMonth() + 1).padStart(2, "0")}-${String(now.getDate()).padStart(2, "0")}`;
  };

  // True when the election on screen has not happened yet.
  function upcoming() {
    if (showingWorld || window.SwingMaps?.active) return false;
    if (mode !== "country") {
      if (mode === "national") return usElectionYear === 2028 && today() < (US_2028[currentNationalOfficeType] || "");
      return Boolean(document.querySelector(`#race-summary .${MARK}`));      // a U.S. area card follows its race's own panel
    }
    if (!activeCountryMap) return false;
    const event = legislativeEventFor(activeCountryMap) || presidentialEventFor(activeCountryMap) || combinedEventFor(activeCountryMap);
    const eventDates = event ? [event.date, ...(event.rounds || event.offices || []).map((r) => r.date)].filter(Boolean).sort() : [];
    const date = LAST_ROUND[activeCountryMap] || eventDates[eventDates.length - 1] || window.certifiedResults?.countryKey()?.split(":")[1];
    return date ? date >= today() : worldYear >= 2027;      // no date yet: only the maps of elections to come have none
  }

  function hasCount(panel) {
    // The polls under a list have a line of the same class ("Average of 5 polls ..."): it is not a count.
    if ([...panel.querySelectorAll(COUNT)].some((el) => !el.closest(`.${MARK}, .country-polling-block`))) return true;
    return [...panel.querySelectorAll(".candidate-row")].some((row) => FIGURE_RE.test(row.textContent));
  }

  function block() {
    const box = document.createElement("div");
    box.className = MARK;
    box.innerHTML = expectedVoteInHtml(0, 0);
    box.querySelectorAll(".reporting, .expected-votes-left").forEach((el) => { el.dataset.dc = "1"; el.dataset.dcdone = "1"; });      // already in declutter.js's wording
    return box;
  }

  function apply() {
    const coming = upcoming();
    document.querySelectorAll(PANELS).forEach((panel) => {
      if (!panel.getClientRects().length) return;
      const own = panel.querySelector(`:scope > .${MARK}`);
      // A panel with a heading or rows is showing this election; a blank or still-loading one is left alone.
      const wanted = coming && panel.querySelector("h3, h4, .candidate-row") && !panel.querySelector(".no-contest") && !hasCount(panel);
      if (!wanted) own?.remove();
      else if (!own) {
        const polls = panel.querySelector(":scope > .country-polling-block");
        if (polls) polls.before(block());
        else panel.appendChild(block());
      }
    });
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      try { apply(); } catch (e) { /* a view this script cannot place keeps what it shows */ }
    });
  }
  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  schedule();
})();

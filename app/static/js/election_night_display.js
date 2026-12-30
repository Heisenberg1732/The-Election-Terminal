// U.S. election-night display (ELECTION_NIGHT_DISPLAY_AUDIT.md, stages 2-4): the light-versus-solid map fill rule, honest seat-bar accounting and the motion of the chamber seat bars.
//
// Presentation only. The accepted numbers are the ones the server sends (and each element keeps its own in data-edn-*); the figures drawn mid-tick are never read back by any calculation, call or
// export. A first draw, another chamber or a navigation is a BASELINE: it is drawn as-is, never counted up. Any failure falls back to the plain, final render.
//
// Pure helpers (lightTint, fillForResult, validCounts, segmentsFor, isRelevantUpdate) are exported for the Node tests; the DOM parts need a browser.
(function (root) {
  "use strict";

  const config = { enabled: true, barMs: 580, tickMs: 580, fillMs: 380, refreshDebounceMs: 250, refreshMaxWaitMs: 2000, fallbackMs: 10000 };
  const TINT = 0.6;                                                       // a fixed share of white mixed into the party's own map colour: visibly lighter than a called (solid) fill

  // ---- pure --------------------------------------------------------------------------------------------------------------------------------------------------------
  function lightTint(hex, mix = TINT) {
    const m = /^#?([0-9a-f]{6})$/i.exec(String(hex || ""));
    if (!m) return null;
    const n = parseInt(m[1], 16);
    const channel = (shift) => Math.round(((n >> shift) & 255) * (1 - mix) + 255 * mix);
    return `#${[16, 8, 0].map((s) => channel(s).toString(16).padStart(2, "0")).join("")}`;
  }

  // Deeper shades of the called colours: a seat that changed party. party_palette.js holds them for the page's theme (a deep navy and maroon on the light page, vivid royal blue and crimson on the dark
  // one, where near-black would vanish; independents are the purple of a major independent). Without it (the Node tests) these are the light page's.
  const PALETTE = (typeof window !== "undefined" && window.PartyPalette) || (typeof require === "function" ? (() => { try { return require("./party_palette.js"); } catch (e) { return null; } })() : null);
  const FLIP_SHADE = PALETTE ? PALETTE.flip : { DEM: "#053061", REP: "#67001f", OTHER: "#4a1d6b" };
  const FAMILY_NAME = { DEM: "Democratic", REP: "Republican", OTHER: "Independent/other" };
  function familyColor(family, palette) {
    return family === "DEM" ? palette.DEM : family === "REP" ? palette.REP : family === "OTHER" ? palette.INDEPENDENT : null;
  }

  // The fill an accepted result earns: a called race with an identified winner is that party's full colour; an uncalled race with a real leader a fixed light tint of the leader's colour; a tie,
  // no returns, a combined/mixed place or a race not yet closed earns neither (null -> the caller's existing treatment). Leading is never awarded.
  function fillForResult(result, palette) {
    if (!result || result.election_type !== "GENERAL") return null;
    if (result.phase === "called" && result.called_party) {
      const color = familyColor(result.called_party, palette);
      // A FLIP: the accepted winner's party differs from the one that held the seat (the server decides: result.flipped). Same call, a deeper shade of the winner's colour.
      const flipped = result.flipped === true && result.previous_party && result.previous_party !== result.called_party;
      return color ? { color: flipped ? FLIP_SHADE[result.called_party] || color : color, kind: "called", party: result.called_party, flipped: !!flipped } : null;
    }
    if (result.phase === "live" && !result.tied && result.leading_party) {
      const base = familyColor(result.leading_party, palette);
      return base ? { color: lightTint(base), kind: "leading", party: result.leading_party } : null;
    }
    return null;
  }

  function fillLabel(result, palette) {
    const fill = fillForResult(result, palette);
    if (!fill) return null;
    if (fill.flipped) return `${FAMILY_NAME[fill.party]} flip`;
    if (fill.kind === "called") return result.previous_party === fill.party ? `${FAMILY_NAME[fill.party]} hold` : `Called — ${FAMILY_NAME[fill.party]}`;
    return `Leading — ${FAMILY_NAME[fill.party]} (not yet called)`;
  }

  // The tooltip line for a result: leading is never worded as won, and a tie or an unresolved place says so.
  function tooltipLine(result) {
    if (!result || result.election_type !== "GENERAL") return "";
    if (result.phase === "called" && result.called_party) {
      const kind = result.flipped === true && result.previous_party && result.previous_party !== result.called_party ? "flip" : result.previous_party === result.called_party ? "hold" : null;
      return `<div class="tooltip-result-call">Results: ${FAMILY_NAME[result.called_party]}${kind ? ` <strong>${kind}</strong>` : ""}</div>`;
    }
    const runoff = result.runoff_date && result.phase !== "called" ? '<div class="tooltip-result-lead">Heading to a runoff</div>' : "";
    if (runoff && result.phase === "live" && result.leading_party && !result.tied) return `${runoff}<div class="tooltip-result-lead">Leading: ${FAMILY_NAME[result.leading_party]}</div>`;
    if (runoff) return runoff;
    if (result.rcv_pending && result.phase !== "called") return '<div class="tooltip-result-lead">Going to ranked-choice tabulation</div>';
    if (result.phase === "mixed") return `<div class="tooltip-result-lead">Separate races here are not in agreement</div>`;
    if (result.phase === "live" && result.tied) return `<div class="tooltip-result-lead">Tied — no leader yet</div>`;
    if (result.phase === "live" && result.leading_party) return `<div class="tooltip-result-lead">Leading: ${FAMILY_NAME[result.leading_party]} — not yet called</div>`;
    if (result.phase === "awaiting") return `<div class="tooltip-result-lead">Polls closed — awaiting returns</div>`;
    return "";
  }

  // A call-count payload is used only when it is a well-formed, non-negative integer set with no operational issue; otherwise the last good one stays (an outage is not a retraction).
  function validCounts(payload) {
    if (!payload || typeof payload !== "object" || payload.issue) return null;
    const keys = ["calledDem", "calledRep", "calledOther"];
    for (const k of keys) if (!Number.isInteger(payload[k]) || payload[k] < 0) return null;
    return { calledDem: payload.calledDem, calledRep: payload.calledRep, calledOther: payload.calledOther, revision: payload.revision == null ? null : String(payload.revision) };
  }

  // The four keyed segments of a chamber bar, always present (zero width included) so a node survives a count going 0 -> n -> 0. `balance` is the sourced baseline; `counts` the accepted calls.
  function segmentsFor(balance, counts, palette) {
    const calledDem = counts.calledDem, calledRep = counts.calledRep, calledOther = counts.calledOther;
    const demSecured = balance.democratic.notUp + calledDem;
    const repSecured = balance.republican.notUp + calledRep;
    const unresolved = balance.seatsUp - calledDem - calledRep - calledOther;
    const otherNotUp = balance.other ? balance.other.notUp : 0;                // state chambers: independents (and vacancies) not on the ballot sit with the called independents
    return {
      valid: unresolved >= 0 && demSecured + repSecured + unresolved + calledOther + otherNotUp === balance.totalSeats,   // a bad total is an issue to surface, never clamped into a plausible bar
      demSecured, repSecured, unresolved, calledOther: calledOther + otherNotUp,
      list: [
        { key: "dem", count: demSecured, color: palette.DEM, textColor: "#fff" },
        { key: "unresolved", count: Math.max(0, unresolved), color: "#cccccc", textColor: "#333" },
        { key: "other", count: calledOther + otherNotUp, color: palette.INDEPENDENT, textColor: "#fff" },
        { key: "rep", count: repSecured, color: palette.REP, textColor: "#fff" },
      ],
    };
  }

  // Does a race_update concern the view on screen? An update that says what it is (office, election type, state) is matched; one that does not is treated as relevant (a refresh is cheap, a stale map is not).
  // view: { mode: "national"|"state", officeType, stateFips, districtOverview }
  function isRelevantUpdate(msg, view) {
    if (!msg || msg.type !== "race_update") return false;
    if (msg.election_type && msg.election_type !== "GENERAL") return false;
    const office = msg.office_type;
    if (view.mode === "national") {
      if (!office) return true;
      if (view.officeType === "HOUSE") return office === "HOUSE" || office === "HOUSE_SPECIAL";   // the House national view shows the seat bar (and special-election states)
      return office === view.officeType;
    }
    if (view.mode === "state" && view.districtOverview) {
      if (office && !(office === "HOUSE" || office === "HOUSE_SPECIAL")) return false;
      return !msg.state_fips || msg.state_fips === view.stateFips;
    }
    if (view.mode === "state" && view.slegChamber) {                                               // a state legislative chamber map (any state)
      if (office && office !== "STATE_HOUSE" && office !== "STATE_LEG_UPPER" && office !== "STATE_LEG_LOWER") return false;
      return !msg.state_fips || msg.state_fips === view.stateFips;
    }
    if (view.mode === "state" && view.stateHouseOverview) {                                        // Alaska's State House district overview
      if (office && office !== "STATE_HOUSE") return false;
      return !msg.state_fips || msg.state_fips === view.stateFips;
    }
    return false;
  }

  const api = { config, lightTint, fillForResult, fillLabel, tooltipLine, validCounts, segmentsFor, isRelevantUpdate, flipShade: (family) => FLIP_SHADE[family] || null };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  // ---- browser -----------------------------------------------------------------------------------------------------------------------------------------------------
  const reduceQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  const motionOn = () => config.enabled && !(reduceQuery && reduceQuery.matches) && !document.hidden;
  const running = new WeakMap();                                          // number element -> rAF handle

  // Ticks a number element through WHOLE integers from `from` to `to` (a one-seat change is one step), finishing exactly on `to`. The accepted target lives in data-edn-count; the text is presentation.
  function tick(el, from, to) {
    const prior = running.get(el);
    if (prior) cancelAnimationFrame(prior);
    running.delete(el);
    el.dataset.ednCount = String(to);
    if (!motionOn() || !Number.isFinite(from) || from === to) {
      el.textContent = String(to);
      return;
    }
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / config.tickMs);
      const eased = 1 - Math.pow(1 - t, 3);
      const value = t >= 1 ? to : Math.round(from + (to - from) * eased);
      el.textContent = String(value);
      if (t < 1) running.set(el, requestAnimationFrame(step));
      else running.delete(el);
    };
    running.set(el, requestAnimationFrame(step));
  }
  const shownOf = (el) => (el && el.textContent.trim() !== "" && Number.isFinite(Number(el.textContent)) ? Number(el.textContent) : NaN);

  function settle(rootEl) {
    rootEl.querySelectorAll("[data-edn-count]").forEach((el) => {
      const prior = running.get(el);
      if (prior) cancelAnimationFrame(prior);
      running.delete(el);
      el.textContent = el.dataset.ednCount;
    });
  }

  // Draws the bar's four segments and both totals. `first` (baseline) draws final values directly; otherwise the same nodes animate from where they are to the new accepted values.
  // els: { segmentsEl, totalDemEl, totalRepEl }. Keyed nodes persist across updates, so a CSS width transition has an old value to start from.
  function drawChamberBar(els, view, balance, palette, baseline) {
    const animate = !baseline && motionOn();
    const track = els.segmentsEl;
    if (track) {
      let nodes = new Map(Array.from(track.children).map((n) => [n.dataset.ednSeg, n]));
      if (nodes.size !== view.list.length) {
        track.innerHTML = view.list.map((s) => `<div class="senate-balance-segment" data-edn-seg="${s.key}"><span data-edn-count="${s.count}">${s.count}</span></div>`).join("");
        nodes = new Map(Array.from(track.children).map((n) => [n.dataset.ednSeg, n]));
        if (animate) track.querySelectorAll(".senate-balance-segment").forEach((n) => { n.style.width = "0%"; });
        void track.offsetWidth;
      }
      for (const s of view.list) {
        const node = nodes.get(s.key);
        const label = node.firstElementChild;
        node.style.background = s.color;
        node.style.color = s.textColor;
        // Prevent flex-shrink from competing with the explicitly animated
        // widths, especially as a zero-width party segment first gains seats.
        node.style.flex = "0 0 auto";
        node.style.transitionDuration = animate ? `${config.barMs}ms` : "0ms";
        node.classList.toggle("senate-balance-segment-empty", s.count === 0);
        node.style.width = `${(s.count / balance.totalSeats) * 100}%`;          // the final width; the CSS transition carries it there
        tick(label, animate ? shownOf(label) : NaN, s.count);
        if (!animate) label.textContent = String(s.count);
      }
    }
    const demLeads = view.demSecured >= balance.majoritySeats;
    if (els.totalDemEl) {
      if (!els.totalDemEl.querySelector(".senate-balance-count")) {
        els.totalDemEl.innerHTML = `<span class="senate-balance-count" data-edn-count="0" style="color:${palette.DEM};">0</span><span class="senate-balance-letter" style="background:${palette.DEM};">D</span>`;
      }
      const check = els.totalDemEl.querySelector(".senate-balance-check");
      if (demLeads && !check) els.totalDemEl.insertAdjacentHTML("afterbegin", '<span class="senate-balance-check" style="background:#f5c518;">&#10003;</span>');
      else if (!demLeads && check) check.remove();
      const count = els.totalDemEl.querySelector(".senate-balance-count");
      tick(count, animate ? shownOf(count) : NaN, view.demSecured);
      if (!animate) count.textContent = String(view.demSecured);
    }
    if (els.totalRepEl) {
      if (!els.totalRepEl.querySelector(".senate-balance-count")) {
        els.totalRepEl.innerHTML = `<span class="senate-balance-letter" style="background:${palette.REP};">R</span><span class="senate-balance-count" data-edn-count="0" style="color:${palette.REP};">0</span>`;
      }
      const count = els.totalRepEl.querySelector(".senate-balance-count");
      tick(count, animate ? shownOf(count) : NaN, view.repSecured);
      if (!animate) count.textContent = String(view.repSecured);
    }
  }

  // Serializing for the broadcast: every ticking number at its accepted value, so a tablet never receives a half-counted seat total. Fills/widths in the markup are already final (CSS carries the motion).
  function canonicalize(clone) {
    clone.querySelectorAll("[data-edn-count]").forEach((el) => { el.textContent = el.dataset.ednCount; });
    return clone;
  }

  document.addEventListener("visibilitychange", () => { if (document.hidden) settle(document); });
  reduceQuery && reduceQuery.addEventListener && reduceQuery.addEventListener("change", () => { if (!motionOn()) settle(document); });

  Object.assign(api, { drawChamberBar, settle, canonicalize, motionOn, shownOf });
  root.ElectionNightDisplay = api;
})(typeof window !== "undefined" ? window : globalThis);

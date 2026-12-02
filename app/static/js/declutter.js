// Hides the gray explanatory text that sits beside the data: how an election was run, as-of times, source lines, "click a ... on the map" instructions, notes on how a map is drawn.
// That wording is moving to the FAQ. Short STATE messages stay, because without them a blank panel would look broken: loading, unavailable / no data, errors, "not yet announced",
// "Back to ..." links, turnout and registered-voter lines, a ballot question's own wording, and the plain "N% reporting" status.
//
// It works on whatever the page renders, now and later, so no individual map needs to change. Add ?hints=1 to a URL to show everything again (for moving text into the FAQ).
(function () {
  "use strict";
  if (new URLSearchParams(window.location.search).get("hints") === "1") return;

  const HIDDEN = "declutter-hidden";
  const FINISHED_TEXT = "100% Expected Vote In";
  const FINISHED_LEFT = "0 Votes Estimated Remaining";
  const STATE_RE = /\b(loading|unavailable|not available|could not|couldn.t|failed|not enough|not yet|no [a-z'’ ]{0,40}(found|available|yet|published|reported|counted|registered|announced|proclaimed|named))\b/i;
  const PLAIN_STATUS_RE = /^no (votes|results?)( cast| counted)? yet\.?$/i;
  const VOTER_DATA_RE = /\bturnout\b|registered voters|ballots cast|formal votes/i;
  // Any count-progress line stays: it carries a percentage counted ("62% reporting", "100% reporting — all counted", "41.5% reporting (est.)", "82.4% of expected vote counted") or seats declared.
// A source / as-of / "count in progress" line with no figure is still hidden.
const REPORTING_STATUS_RE = /\d+(\.\d+)?\s*%|\bseats? declared\b/i;

  const is2027 = () => { try { return (mode === "country" ? worldYear : usElectionYear) >= 2027; } catch (e) { return false; } };      // 2027 and later: no votes to count yet

  function keepParagraph(text) {
    if (!text) return true;                                        // empty: nothing to hide
    if (/^Official ballot not confirmed/i.test(text)) return true;
    if (/^["“”‘’']/.test(text)) return true;                       // a ballot question quoted verbatim
    if (/^back to\b/i.test(text) || text.startsWith("⚠")) return true;
    if (PLAIN_STATUS_RE.test(text)) return true;
    if (STATE_RE.test(text) && text.length <= 140) return true;
    if (VOTER_DATA_RE.test(text) && text.length <= 220) return true;
    return false;
  }

  function process(root) {
    // Every count-progress block reads the same in every election, past, present and future: the green bar, "X% Expected Vote In", and under it "N Votes Estimated Remaining" (the old separate
    // votes-left line is merged into this one). Only a line that carries both a share and a votes-left figure is rewritten -- a missing figure is never invented.
    const tenths = (v) => { const n = parseFloat(v); return n >= 100 ? "100" : (Math.floor(n * 10) / 10).toFixed(1); };          // one decimal, never rounded up to 100
    const barFor = (pct) => { const bar = document.createElement("div"); bar.className = "reporting-bar"; bar.dataset.dc = "1"; bar.innerHTML = `<div class="reporting-bar-fill" style="width:${Math.min(100, Math.max(0, parseFloat(pct)))}%"></div>`; return bar; };
    const withBar = (line, pct) => {                      // the green bar sits directly above the line (never in 2027 elections)
      if (is2027()) return;
      const before = line.previousElementSibling;
      if (before && before.matches(".reporting-bar, .tooltip-reporting-bar")) return;
      if (line.closest(".tooltip-reporting, .map-tooltip")) return;
      line.before(barFor(pct));
    };
    const newLine = (cls, text) => { const div = document.createElement("div"); div.className = cls; div.dataset.dc = "1"; div.textContent = text; return div; };
    root.querySelectorAll(".expected-votes-left:not([data-dc])").forEach((el) => {
      const text = el.textContent.replace(/\s+/g, " ").trim();
      const left = /~?\s*([\d,]+)\s+(?:expected |valid )?votes left/i.exec(text);
      if (!left) return;
      const own = /(\d+(?:\.\d+)?)\s*%/.exec(text.replace(/\([^)]*\)/g, ""));
      const sibling = el.previousElementSibling;
      const previous = sibling && (sibling.classList.contains("reporting") ? sibling : sibling.querySelector(":scope > .reporting"));   // the progress line, or the wrapper holding it
      const beside = !own && previous ? /^(\d+(?:\.\d+)?)\s*%/.exec(previous.textContent.trim()) : null;
      const pct = own ? own[1] : beside ? beside[1] : null;
      if (pct == null) return;
      el.textContent = `${left[1]} Votes Estimated Remaining`;
      el.setAttribute("data-dc", "1");
      let line = beside ? previous : newLine("reporting", "");
      line.textContent = `${tenths(pct)}% Expected Vote In`;
      line.setAttribute("data-dc", "1");
      line.classList.remove(HIDDEN);
      if (!beside) el.before(line);
      withBar(line, pct);
      line.setAttribute("data-dcdone", "1");      // its votes-left line is this one: the finished-count pass below must not add a second
    });
    root.querySelectorAll(".reporting:not([data-dcdone])").forEach((el) => {
      if (el.closest(".map-tooltip, .tooltip-reporting")) return;
      const text = el.textContent.replace(/\s+/g, " ").trim();
      if (/^100(\.0+)?%\s*(reporting|counted|of expected|votes counted|expected vote in)/i.test(text)) {
        el.textContent = FINISHED_TEXT;
        el.setAttribute("data-dc", "1");
        el.classList.remove(HIDDEN);
        const next = el.nextElementSibling;
        if (next && next.classList.contains("expected-votes-left")) { next.textContent = FINISHED_LEFT; next.setAttribute("data-dc", "1"); next.classList.remove(HIDDEN); }
        else el.after(newLine("expected-votes-left", FINISHED_LEFT));
        withBar(el, 100);
        el.setAttribute("data-dcdone", "1");
      } else if (/^(\d+(?:\.\d+)?)\s*%/.test(text)) {
        withBar(el, /^(\d+(?:\.\d+)?)/.exec(text)[1]);
        el.setAttribute("data-dcdone", "1");
      }
    });
    root.querySelectorAll("p.hint:not([data-dc]), .reporting:not([data-dc])").forEach((el) => {
      el.setAttribute("data-dc", "1");
      const text = el.textContent.replace(/\s+/g, " ").trim();
      const keep = el.classList.contains("reporting") ? REPORTING_STATUS_RE.test(text) : keepParagraph(text);
      if (!keep) el.classList.add(HIDDEN);
    });
  }

  let queued = false;
  function schedule() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => {
      queued = false;
      process(document);
    });
  }

  const style = document.createElement("style");
  style.textContent = "." + HIDDEN + " { display: none !important; }";
  document.head.appendChild(style);
  new MutationObserver(schedule).observe(document.documentElement, { childList: true, subtree: true });
  schedule();
})();

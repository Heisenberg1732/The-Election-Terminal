// Smooth live-result updates (improvements.txt, LIVE RESULTS ANIMATION): the results panel is patched IN PLACE instead of being rebuilt, so the progress bar and candidate bars move from their old
// width to the new one, vote totals count to the newly received figures, and each candidate whose share changed gets a short party-coloured "+0.1 pp" label above their percentage.
//
// Presentation only. The authoritative numbers are always the ones in the fetched data; the figures drawn mid-count are never read back by any calculation, call or export (the counting
// text is written to a text node, which the page's body observers -- they watch child-list changes -- do not see). A first load, another race, or a changed context is a BASELINE: it is drawn
// as-is, nothing is "counted up" and no label is shown. Any failure falls back to the plain render, so a presentation problem can never hide a result.
//
// Pure helpers (shareDeltaPp, formatDeltaPp, fingerprint, compare) are exported for the Node tests; the DOM parts need a browser.
(function (root) {
  "use strict";

  const config = { enabled: true, durationMs: 800, badgeMs: 2000 };

  // ---- pure comparison ------------------------------------------------------------------------------------------------------------------------------------
  // Percentage-point change of one candidate's own share: 100 * (new - old), with 0-1 fractions in. null unless both shares are real numbers (never a number from a missing value).
  function shareDeltaPp(oldShare, newShare) {
    if (typeof oldShare !== "number" || typeof newShare !== "number" || !isFinite(oldShare) || !isFinite(newShare)) return null;
    return 100 * (newShare - oldShare);
  }

  // "+0.10 pp" / "-0.10 pp" at two decimals, deterministic rounding. A share that did not move gets NO label (owner, 2026-12-12): only real changes are shown.
  function formatDeltaPp(delta) {
    if (delta == null || !isFinite(delta)) return null;
    const rounded = Math.round(Math.abs(delta) * 100) / 100;
    if (rounded === 0) return null;
    return `${delta < 0 ? "-" : "+"}${rounded.toFixed(2)} pp`;
  }

  function candidateKey(c) {
    return `${c.name}|${c.party || ""}`;
  }

  // What defines "the same comparison": a different basis, round or race is a new context, not a result swing.
  function contextKey(parts) {
    return parts.map((p) => String(p ?? "")).join("|");
  }

  // A snapshot of the numbers that matter for display. `pctReporting` may be null (unavailable).
  function snapshot(ctx, basis, data) {
    const cands = {};
    for (const c of data.candidates || []) cands[candidateKey(c)] = { votes: c.votes ?? null, share: c.vote_pct ?? null };
    return { ctx, basis, pctReporting: data.pct_reporting ?? null, cands };
  }

  // Only changed RESULT data counts: a stable fingerprint of votes/shares/progress, ignoring timestamps and retrieval times.
  function fingerprint(snap) {
    return JSON.stringify([snap.pctReporting, Object.keys(snap.cands).sort().map((k) => [k, snap.cands[k].votes, snap.cands[k].share])]);
  }

  // Per-candidate deltas between two snapshots of the SAME context; null when they are not comparable (different context/basis) or nothing changed.
  function compare(prev, next) {
    if (!prev || !next || prev.ctx !== next.ctx || prev.basis !== next.basis) return null;
    if (fingerprint(prev) === fingerprint(next)) return null;
    const deltas = {};
    for (const key of Object.keys(next.cands)) {
      const before = prev.cands[key];
      if (!before) continue;                                              // a new candidate has no earlier share to compare with
      deltas[key] = { pp: shareDeltaPp(before.share, next.cands[key].share), votes: before.votes != null && next.cands[key].votes != null ? next.cands[key].votes - before.votes : null };
    }
    return { deltas, pctReporting: { from: prev.pctReporting, to: next.pctReporting } };
  }

  // Net change over a badge window: from the fixed baseline snapshot to the newest target (not a sum of already-cumulative snapshots).
  const net = compare;

  const api = { config, shareDeltaPp, formatDeltaPp, candidateKey, contextKey, snapshot, fingerprint, compare, net };
  if (typeof module !== "undefined" && module.exports) module.exports = api;
  if (typeof document === "undefined") return;

  // ---- browser parts ------------------------------------------------------------------------------------------------------------------------------------------
  const reduceQuery = window.matchMedia ? window.matchMedia("(prefers-reduced-motion: reduce)") : null;
  function reducedMotion() {
    return !!(reduceQuery && reduceQuery.matches);
  }
  function motionOn() {
    return config.enabled && !reducedMotion() && !document.hidden;
  }

  // In-place patching: make `live`'s subtree equal to `fresh`'s while keeping every matching live node (so a CSS width transition has an old value to start from).
  function sameKind(a, b) {
    return a.nodeType === b.nodeType && (a.nodeType !== 1 || a.nodeName === b.nodeName);
  }
  function morphNode(live, fresh) {
    if (live.nodeType === 3) {
      if (live.nodeValue !== fresh.nodeValue) live.nodeValue = fresh.nodeValue;
      return;
    }
    if (live.nodeType !== 1) return;
    for (const attr of Array.from(live.attributes)) if (!fresh.hasAttribute(attr.name)) live.removeAttribute(attr.name);
    for (const attr of Array.from(fresh.attributes)) if (live.getAttribute(attr.name) !== attr.value) live.setAttribute(attr.name, attr.value);
    if (live.matches("input, textarea, select")) return;
    morphChildren(live, fresh);
  }
  function morphChildren(live, fresh) {
    const liveKids = Array.from(live.childNodes);
    const keyed = new Map();
    for (const n of liveKids) if (n.nodeType === 1 && n.dataset && n.dataset.lrmKey) keyed.set(n.dataset.lrmKey, n);
    const used = new Set();
    const cursorOf = (pred) => liveKids.find((n) => !used.has(n) && !(n.nodeType === 1 && n.dataset && n.dataset.lrmKey) && pred(n));
    const order = [];
    for (const f of Array.from(fresh.childNodes)) {
      const key = f.nodeType === 1 && f.dataset ? f.dataset.lrmKey : null;
      let match = key ? keyed.get(key) : cursorOf((n) => sameKind(n, f));
      if (match && (used.has(match) || !sameKind(match, f))) match = null;
      if (match) {
        used.add(match);
        morphNode(match, f);
        order.push(match);
      } else {
        order.push(f);
      }
    }
    for (const n of liveKids) if (!used.has(n)) n.remove();
    let cursor = live.firstChild;
    for (const n of order) {
      if (n === cursor) cursor = cursor.nextSibling;
      else live.insertBefore(n, cursor);
    }
  }

  // ---- figures: the numbers a row shows -------------------------------------------------------------------------------------------------------------------------
  // A "figure" is a span holding ONE text node, marked data-lrm-votes (an integer count) or data-lrm-pct (a 0-1 fraction shown as a percentage, data-lrm-dec decimals). The U.S. renderer marks its own;
  // every other country's rows are marked by annotate() below from what they display.
  const fmtInt = (n, grp) => (grp === "0" ? String(Math.round(n)) : Math.round(n).toLocaleString(grp === "c" ? "en-US" : undefined));
  const fmtPct = (n, dec) => `${(n * 100).toFixed(dec)}%`;
  const formatVotes = (n) => fmtInt(n);
  const formatPct = (n) => fmtPct(n, 2);
  function figure(el) {
    if (el.dataset.lrmVotes != null) {
      const grp = el.dataset.lrmGrp;
      return { value: Number(el.dataset.lrmVotes), fmt: (n) => fmtInt(n, grp) };
    }
    const dec = el.dataset.lrmDec == null ? 2 : Number(el.dataset.lrmDec);
    return { value: Number(el.dataset.lrmPct), fmt: (n) => fmtPct(n, dec) };
  }
  const FIGURES = "[data-lrm-votes], [data-lrm-pct]";

  const ROW_SEL = ".candidate-row, .candidate-row-full";
  const TOKEN = /(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(%?)/g;
  // Wraps the counts and percentages in a row's text (not its name) so they can be counted to. Conservative: a year, an id, a date, a decimal that is not a percentage, a comma-decimal or a small bare
  // integer with no unit is left alone. Wrapping never changes the visible text.
  function wrapFigures(row) {
    const lead = row.firstElementChild;
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    const nodes = [];
    for (let n = walker.nextNode(); n; n = walker.nextNode()) {
      if (n.parentElement && n.parentElement.closest(FIGURES)) continue;
      if (lead && lead !== row && lead.contains(n)) continue;           // the name area
      nodes.push(n);
    }
    for (const node of nodes) {
      const text = node.nodeValue;
      let last = 0;
      let frag = null;
      for (const m of text.matchAll(TOKEN)) {
        const [whole, intPart, decPart, pct] = m;
        const before = text[m.index - 1] || "";
        const after = text[m.index + whole.length] || "";
        if (/[\w.,/:-]/.test(before) || /[A-Za-z:/]/.test(after) || (after === "," && /\d/.test(text[m.index + whole.length + 1] || ""))) continue;
        let el;
        if (pct) {
          el = document.createElement("span");
          el.dataset.lrmPct = String(Number(intPart.replace(/,/g, "") + (decPart || "")) / 100);
          el.dataset.lrmDec = String(decPart ? decPart.length - 1 : 0);
        } else {
          if (decPart) continue;
          const value = Number(intPart.replace(/,/g, ""));
          const grouped = intPart.includes(",");
          const unit = /^\s*(votes?|seats?|MPs?)\b/i.test(text.slice(m.index + whole.length));
          if (!grouped && !unit && (value < 1000 || (value >= 1900 && value <= 2100))) continue;
          el = document.createElement("span");
          el.dataset.lrmVotes = String(value);
          el.dataset.lrmGrp = grouped ? "c" : "0";
        }
        frag = frag || document.createDocumentFragment();
        frag.appendChild(document.createTextNode(text.slice(last, m.index)));
        el.appendChild(document.createTextNode(whole));
        frag.appendChild(el);
        last = m.index + whole.length;
      }
      if (frag) {
        frag.appendChild(document.createTextNode(text.slice(last)));
        node.replaceWith(frag);
      }
    }
  }
  // Gives every result row a stable identity (its name; a repeat gets a counter) and marks its figures. Rows that already carry a key (the U.S. panel) keep it.
  function annotate(root) {
    const seen = new Map();
    root.querySelectorAll(ROW_SEL).forEach((row, i) => {
      if (!row.dataset.lrmKey) {
        const name = ((row.firstElementChild || row).textContent || "").replace(/\s+/g, " ").trim().slice(0, 80) || `row${i}`;
        const n = (seen.get(name) || 0) + 1;
        seen.set(name, n);
        row.dataset.lrmKey = n > 1 ? `${name}#${n}` : name;
      }
      wrapFigures(row);
    });
    root.querySelectorAll(".vote-in, .expected-votes-left, .reporting").forEach(wrapFigures);     // the counted-share / votes-left captions count up too
  }

  // ---- counting numbers ---------------------------------------------------------------------------------------------------------------------------------------
  const running = new WeakMap();                                          // text node -> {raf}
  function easeOut(t) {
    return 1 - Math.pow(1 - t, 3);
  }
  // Counts `el`'s text (a span holding ONE text node) from its currently displayed number to its target, finishing exactly on it.
  function countTo(el, from, duration) {
    const node = el.firstChild;
    if (!node || node.nodeType !== 3) return;
    const { value: to, fmt } = figure(el);
    const prior = running.get(node);
    if (prior) cancelAnimationFrame(prior.raf);
    if (!isFinite(from) || from === to || !motionOn()) {
      node.nodeValue = fmt(to);
      node.__lrmShown = to;
      running.delete(node);
      return;
    }
    node.nodeValue = fmt(from);                                           // the morph wrote the new figure; start from what was on screen
    const start = performance.now();
    const step = (now) => {
      const t = Math.min(1, (now - start) / duration);
      const v = t >= 1 ? to : from + (to - from) * easeOut(t);
      node.__lrmShown = v;
      node.nodeValue = fmt(v);
      if (t < 1) running.set(node, { raf: requestAnimationFrame(step) });
      else running.delete(node);
    };
    running.set(node, { raf: requestAnimationFrame(step) });
  }
  function settleAll(container) {
    container.querySelectorAll(FIGURES).forEach((el) => {
      const node = el.firstChild;
      if (!node || node.nodeType !== 3) return;
      const prior = running.get(node);
      if (prior) cancelAnimationFrame(prior.raf);
      running.delete(node);
      const { value, fmt } = figure(el);
      node.nodeValue = fmt(value);
      node.__lrmShown = value;
    });
  }

  // ---- change labels ------------------------------------------------------------------------------------------------------------------------------------------
  const badgeTimers = new WeakMap();
  function rowColor(row) {
    const fill = row.querySelector(".candidate-row-bar-fill, .reporting-bar-fill, [style*='background']");
    const c = fill ? getComputedStyle(fill).backgroundColor : "";
    return c && c !== "rgba(0, 0, 0, 0)" && c !== "transparent" ? c : "currentColor";
  }
  function showBadge(row, text) {
    row.classList.add("lrm-host");
    let badge = row.querySelector(":scope > .lrm-badge");
    if (!badge) {
      badge = document.createElement("span");
      badge.className = "lrm-badge";
      badge.setAttribute("aria-hidden", "true");                           // the final figures are what a screen reader gets, once
      row.appendChild(badge);
    }
    const color = rowColor(row);
    badge.textContent = text;
    badge.style.color = color;
    badge.style.borderColor = color;
    badge.classList.remove("lrm-badge-on");
    void badge.offsetWidth;                                               // restart the one-shot animation for a refreshed label
    badge.classList.add("lrm-badge-on");
    badge.style.animationDuration = `${config.badgeMs}ms`;
    clearTimeout(badgeTimers.get(badge));
    badgeTimers.set(badge, setTimeout(() => badge.remove(), config.badgeMs + 80));
  }

  // Row shares before/after, read from the figures themselves: {key: fraction} for the first percentage in each row.
  function rowShares(root) {
    const out = {};
    root.querySelectorAll(ROW_SEL).forEach((row) => {
      const el = row.querySelector("[data-lrm-pct]");
      if (row.dataset.lrmKey && el) out[row.dataset.lrmKey] = Number(el.dataset.lrmPct);
    });
    return out;
  }

  // ---- the panel patcher -------------------------------------------------------------------------------------------------------------------------------------
  // `panel` is the live container, `fresh` a detached container holding the newly built (and annotated) markup. `deltas` ({key: {pp}}) comes from the data (U.S. panel) or, when null, from the shares
  // the rows themselves displayed before and after.
  function patchPanel(panel, fresh, deltas) {
    if (root.ShareTotals) root.ShareTotals.tidyContainer(fresh);            // shares rounded together before anything counts towards them
    const shown = new Map();
    panel.querySelectorAll(FIGURES).forEach((el) => shown.set(el, el.firstChild ? el.firstChild.__lrmShown ?? figure(el).value : null));
    const oldShares = rowShares(panel);
    const newShares = rowShares(fresh);
    morphChildren(panel, fresh);
    panel.querySelectorAll(FIGURES).forEach((el) => {
      if (!el.firstChild || el.firstChild.nodeType !== 3) return;
      const from = shown.has(el) ? shown.get(el) : null;
      countTo(el, from == null ? figure(el).value : from, config.durationMs);
    });
    if (motionOn()) {
      const byKey = {};
      if (deltas) for (const k of Object.keys(deltas.deltas)) byKey[k] = deltas.deltas[k].pp;
      else for (const k of Object.keys(newShares)) if (k in oldShares && oldShares[k] !== newShares[k]) byKey[k] = shareDeltaPp(oldShares[k], newShares[k]);
      panel.querySelectorAll(ROW_SEL).forEach((row) => {
        const text = formatDeltaPp(byKey[row.dataset.lrmKey]);
        if (text) showBadge(row, text);
      });
    }
    panel.dispatchEvent(new CustomEvent("lrm:patched", { bubbles: true }));
  }

  // ---- every results panel: refreshes animate, navigation does not -------------------------------------------------------------------------------------------
  // A results container is "refreshed" (patched in place) only when nothing was clicked, typed or navigated since it was last drawn, its heading is unchanged and most of its rows are still there.
  // Anything else -- a click into another region, a different election -- is drawn plainly as a baseline. The safe failure is therefore "no animation", never a count from one place to another.
  let epoch = 0;
  let refreshing = false;                                                  // true while a data refresh (not a click or a navigation) is drawing
  ["pointerdown", "keydown", "change", "popstate", "hashchange"].forEach((type) => window.addEventListener(type, () => { epoch += 1; }, true));
  // Programmatic navigation (the router, a remote display applying a snapshot) is navigation too, not a result refresh.
  ["pushState", "replaceState"].forEach((name) => {
    const original = history[name];
    history[name] = function () { epoch += 1; return original.apply(this, arguments); };
  });
  const CONTAINER_ID = /(candidate-list|-detail|-summary|results-body|multiselect-totals)$/;
  const nativeInner = Object.getOwnPropertyDescriptor(Element.prototype, "innerHTML");
  const headingOf = (el) => ((el.querySelector("h1, h2, h3, h4") || {}).textContent || "").replace(/[\d.,%]+/g, "#").replace(/\s+/g, " ").trim();

  function smartSet(el, html) {
    if (!/candidate-row/.test(html)) {
      nativeInner.set.call(el, html);
      return;
    }
    if (motionOn() && (el.__lrmEpoch === epoch || refreshing) && el.querySelector("[data-lrm-key]")) {
      const scratch = document.createElement("div");
      nativeInner.set.call(scratch, html);
      annotate(scratch);
      const oldKeys = new Set(Array.from(el.querySelectorAll("[data-lrm-key]")).map((n) => n.dataset.lrmKey));
      const newKeys = Array.from(scratch.querySelectorAll("[data-lrm-key]")).map((n) => n.dataset.lrmKey);
      const kept = newKeys.filter((k) => oldKeys.has(k)).length;
      if (newKeys.length && kept * 2 >= newKeys.length && headingOf(el) === headingOf(scratch)) {
        patchPanel(el, scratch, null);
        return;
      }
    }
    nativeInner.set.call(el, html);
    annotate(el);
    el.__lrmEpoch = epoch;
  }

  function install(el) {
    if (el.__lrmInstalled) return;
    el.__lrmInstalled = true;
    Object.defineProperty(el, "innerHTML", {
      configurable: true,
      get() { return nativeInner.get.call(this); },
      set(html) {
        try {
          smartSet(this, String(html));
        } catch (err) {                                                   // a presentation failure must still show the result
          console.warn("live result motion failed; drawing plainly", err);
          nativeInner.set.call(this, html);
        }
      },
    });
  }
  function installAll() {
    document.querySelectorAll("[id]").forEach((el) => { if (CONTAINER_ID.test(el.id) && el.id !== "race-summary") install(el); });   // race-summary has its own data-keyed path (map_app.js renderRaceSummary)
  }

  window.addEventListener && reduceQuery && reduceQuery.addEventListener && reduceQuery.addEventListener("change", () => {
    if (reducedMotion()) document.querySelectorAll("#race-summary").forEach(settleAll);
  });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) document.querySelectorAll("#race-summary").forEach(settleAll);
  });

  // The panel's markup as it will be once everything has settled: no change labels and every counting figure at its final value. Used by the broadcast sync, so a laptop never sends a
  // half-counted number or a label that would then never expire on the tablet.
  function canonicalHtml(el) {
    if (!el.querySelector(`.lrm-badge, ${FIGURES}`)) return el.innerHTML;
    const clone = el.cloneNode(true);
    clone.querySelectorAll(".lrm-badge").forEach((b) => b.remove());
    clone.querySelectorAll(".lrm-host").forEach((r) => r.classList.remove("lrm-host"));
    clone.querySelectorAll(FIGURES).forEach((n) => { const f = figure(n); n.textContent = f.fmt(f.value); });
    return clone.innerHTML;
  }

  // Runs `draw` as a DATA refresh: whatever the user clicked since the panels were last drawn, a panel with the same heading and mostly the same rows is patched in place (so bars move, totals count and change
  // labels appear) instead of being redrawn as a baseline. A click into another place still draws plainly, because its heading and rows differ.
  function refresh(draw) {
    refreshing = true;
    try {
      return draw();
    } finally {
      refreshing = false;
    }
  }

  Object.assign(api, { refresh, navigated: () => { epoch += 1; }, canonicalHtml, morphChildren, patchPanel, settleAll, motionOn, formatVotes, formatPct, annotate, installAll });
  root.LiveResultMotion = api;
  installAll();
  document.addEventListener("DOMContentLoaded", installAll);
  window.addEventListener("load", installAll);
})(typeof window !== "undefined" ? window : globalThis);

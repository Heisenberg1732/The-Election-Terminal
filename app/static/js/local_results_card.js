// Every local election result uses the U.S. county card's vertical layout.
// Keep the country renderers' data, portraits, badges, controls and live nodes.
(() => {
  "use strict";
  const ROOTS = "#race-selector .county-detail-panel > div, #race-selector #sleg-detail";
  const pending = new Set();
  let scheduled = false;

  function canonicalText(element) {
    if (!window.LiveResultMotion) return element.textContent;
    const clone = document.createElement("div");
    clone.innerHTML = LiveResultMotion.canonicalHtml(element);
    return clone.textContent;
  }

  function valuesBeforeShare(values) {
    // Reorder only a plain vote/share pair. Seat counts, turnout, unknown
    // counts and additional ballot explanations retain their source wording.
    const text = canonicalText(values).trim();
    const match = text.match(/^(\d+(?:\.\d+)?)%\s*[—–-]\s*(\d[\d,]*)$/);
    if (!match) return;
    const votes = values.querySelector("[data-lrm-votes]");
    const share = values.querySelector("[data-lrm-pct]");
    if (votes || share) {
      // Move the original figure nodes so count-up animation stays connected.
      // Small bare vote counts are deliberately not annotated by live motion.
      values.replaceChildren(votes || document.createTextNode(match[2]), document.createTextNode(" — "),
        share || document.createTextNode(`${match[1]}%`));
    } else {
      values.textContent = `${match[2]} — ${match[1]}%`;
    }
  }

  function addVoteBar(row, values) {
    if (row.querySelector(".candidate-row-bar") || !values) return;
    const text = canonicalText(values);
    if (/\bseats?\b/i.test(text)) return;
    const marked = values.querySelector("[data-lrm-pct]");
    const match = text.match(/(\d+(?:\.\d+)?)\s*%/);
    const share = marked ? Number(marked.dataset.lrmPct) : match ? Number(match[1]) / 100 : null;
    if (share == null || !Number.isFinite(share) || share < 0 || share > 1) return;
    const swatch = row.querySelector(".candidate-photo");
    const color = row.dataset.barColor || swatch?.style.backgroundColor || swatch?.style.background || "#888";
    const bar = document.createElement("div");
    bar.className = "candidate-row-bar";
    const track = document.createElement("div");
    track.className = "candidate-row-bar-track";
    const fill = document.createElement("div");
    fill.className = "candidate-row-bar-fill";
    fill.style.width = `${(share * 100).toFixed(2)}%`;
    fill.style.background = color;
    track.appendChild(fill);
    bar.appendChild(track);
    row.appendChild(bar);
  }

  function normalize(card) {
    if (!card.isConnected || !card.matches(ROOTS)) return;
    card.classList.add("local-results-card");
    for (const row of card.querySelectorAll(".candidate-row")) {
      const spans = [...row.children].filter(child => child.tagName === "SPAN");
      // Existing U.S./NZ rows already have a separate votes div. Other
      // renderers keep their original two spans; CSS stacks them identically.
      const values = spans.length > 1 ? spans[1] : row.querySelector(":scope > .candidate-row-votes:not(.parl-seats)");
      if (values) valuesBeforeShare(values);
      addVoteBar(row, values);
    }
    // One sidebar scrollbar instead of a capped three-row list inside it.
    for (const list of card.querySelectorAll(".candidate-list-scroll")) {
      if (list.style.maxHeight) list.style.removeProperty("max-height");
    }
  }

  function queue(card) {
    if (!card) return;
    pending.add(card);
    if (scheduled) return;
    scheduled = true;
    queueMicrotask(() => {
      scheduled = false;
      const cards = [...pending];
      pending.clear();
      cards.forEach(normalize);
    });
  }

  const observer = new MutationObserver(records => {
    for (const record of records) {
      const target = record.target instanceof Element ? record.target : record.target.parentElement;
      queue(target?.closest(ROOTS));
      for (const node of record.addedNodes) {
        if (!(node instanceof HTMLElement)) continue;
        if (node.matches(ROOTS)) queue(node);
        node.querySelectorAll(ROOTS).forEach(queue);
      }
    }
  });
  // Child-list changes cover newly rendered/updated cards and mirrored DOM.
  // Avoid rescanning on every animation frame's text/attribute updates.
  observer.observe(document.body, { childList: true, subtree: true });
  document.querySelectorAll(ROOTS).forEach(queue);
})();

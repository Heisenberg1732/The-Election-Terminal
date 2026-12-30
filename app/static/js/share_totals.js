// Every result list's percentages add up to exactly 100, whichever page script drew it (owner, 2026-12-30).
//
// Each map's renderer rounds its rows one at a time, so three rows of 33.333...% read 99.99%. After a list is painted, this pass rounds the whole list together from the vote counts it shows
// (largest remainder). It only ever moves a last digit: where the shown figures are further from 100 than rounding can explain, or disagree with the votes beside them, something else is wrong
// (a missing row, another denominator) and the figures are left as they are, for that to be fixed at its source (app/services/vote_shares.py has the rules).
// A list cut short (a hover box with the top three, a panel of the seat winners only) gets an "All others" line with the rest, and only where the rows shown prove they are parts of one
// larger total: every row's votes and share have to give the same total.
// Poll averages are not votes and are never touched.
(function (root) {
  "use strict";

  const NUMBER = "(\\d{1,3}(?:[,.\\u00a0\\u202f' ]\\d{3})+|\\d+)";
  // "1,234 — 45.67%" and "1,234 votes 45.67%"; then "45.67% — 1,234". A dash or the word "votes" must stand between the two, so "(FP) 17.19%" is never read as 1 and 7.19%.
  const VOTES_FIRST = new RegExp(`(?<![\\d.,])${NUMBER}(?:\\s*votes?\\s*|\\s*[—–-]\\s*)(\\d+(?:\\.\\d+)?)\\s*%`);
  const SHARE_FIRST = new RegExp(`(?<![\\d.])(\\d+(?:\\.\\d+)?)\\s*%\\s*[—–(-]\\s*${NUMBER}(?![\\d%]|[,.]\\d|\\s*(?:%|seats?))`);

  // The vote count and the share a row's text shows, or null when it does not show exactly one of each.
  function readRow(text) {
    const clean = String(text).replace(/\s+/g, " ");
    if ((clean.match(/\d(?:\.\d+)?\s*%/g) || []).length !== 1) return null;
    const first = VOTES_FIRST.exec(clean);
    const second = first ? null : SHARE_FIRST.exec(clean);
    if (!first && !second) return null;
    const share = first ? first[2] : second[1];
    const votes = Number((first ? first[1] : second[2]).replace(/\D/g, ""));
    return { votes, share, places: share.includes(".") ? share.length - share.indexOf(".") - 1 : 0 };
  }

  // The rows' shares as whole last digits, and the total they can all be parts of ([least, most] votes, or null where no one total gives them all). A share is good to a last digit
  // either way, or to half a tenth where the source gives one decimal (every share then ends in 0 at two places).
  function measure(rows) {
    if (rows.length < 2 || rows.some((r) => !r || r.places !== rows[0].places)) return null;
    const places = rows[0].places;
    const target = 100 * 10 ** places;
    const shown = rows.map((r) => Math.round(Number(r.share) * 10 ** places));
    const slack = places === 2 && shown.every((s) => s % 10 === 0) ? 5.5 : 1;
    const least = Math.max(...rows.map((r, i) => (r.votes * target) / (shown[i] + slack)));
    const most = Math.min(...rows.map((r, i) => (shown[i] > slack ? (r.votes * target) / (shown[i] - slack) : Infinity)));
    return { places, target, shown, off: shown.reduce((a, b) => a + b, 0) - target, total: rows.reduce((a, r) => a + r.votes, 0), range: least <= most ? [least, most] : null };
  }

  // The shares a list should show (strings, in the same order), or null when it is already right or is not a rounding matter: the rows' own votes have to be a total their shares allow.
  function roundedTogether(rows) {
    const found = measure(rows);
    if (!found || !found.off || !found.total || !found.range || found.total < found.range[0] || found.total > found.range[1]) return null;
    const { target, total, places } = found;
    const whole = rows.map((r) => Math.floor((r.votes * target) / total));
    const order = rows.map((r, i) => i).sort((a, b) => ((rows[b].votes * target) % total) - ((rows[a].votes * target) % total) || rows[b].votes - rows[a].votes);
    order.slice(0, target - whole.reduce((a, b) => a + b, 0)).forEach((i) => { whole[i] += 1; });
    return whole.map((v) => (v / 10 ** places).toFixed(places));
  }

  // The share of everything a list leaves out (a string), or null when nothing is shown to be left out: the shares have to prove a total with more votes in it than the rows hold.
  function leftOut(rows) {
    const found = measure(rows);
    if (!found || found.off >= 0 || !found.range || found.range[0] <= found.total || !found.shown.some((s) => s >= 10 ** found.places)) return null;
    return (-found.off / 10 ** found.places).toFixed(found.places);
  }

  // What one painted list needs, from its rows' text: `shares` (the new figure by row, where rows round wrong) and `rest` (the share of everything not listed). A row showing no
  // percentage (a party with seats and no list vote) takes no part.
  function review(texts) {
    const counted = texts.map((text, i) => i).filter((i) => /\d\s*%/.test(texts[i]));
    const read = counted.map((i) => readRow(texts[i]));
    const rounded = roundedTogether(read);
    const shares = texts.map(() => null);
    if (rounded) counted.forEach((i, k) => { if (rounded[k] !== read[k].share) shares[i] = [read[k].share, rounded[k]]; });
    return { shares, rest: rounded ? null : leftOut(read) };
  }

  if (typeof module === "object" && module.exports) {
    module.exports = { readRow, roundedTogether, review };
    return;
  }

  const NOT_THE_RESULT = ".seat-change, .lead-margin, .badge, .candidate-row-bar, .tooltip-margin, .tooltip-reporting, .reporting";
  const ROWS = ".candidate-row, .tooltip-candidate";

  function textNodes(row) {
    const nodes = [];
    const walker = document.createTreeWalker(row, NodeFilter.SHOW_TEXT);
    for (let node = walker.nextNode(); node; node = walker.nextNode()) {
      if (!node.parentElement.closest(NOT_THE_RESULT)) nodes.push(node);
    }
    return nodes;
  }

  // What a text node will read once a running count has finished (live_result_motion.js keeps the target beside the figure), so a half-counted number is never
  // taken for the result.
  function settled(node) {
    const figure = node.parentElement.closest("[data-lrm-pct], [data-lrm-votes]");
    if (!figure) return node.nodeValue;
    const { lrmPct, lrmDec, lrmVotes, lrmGrp } = figure.dataset;
    if (lrmVotes === undefined) return `${(Number(lrmPct) * 100).toFixed(lrmDec === undefined ? 2 : Number(lrmDec))}%`;
    return lrmGrp === "0" ? lrmVotes : Number(lrmVotes).toLocaleString("en-US");
  }

  // The line for what a cut list leaves out: a row like the others in a panel, a line under the rows in a hover box. It is added, corrected or taken away as the
  // list changes (`rest` is null where nothing is left out).
  function showRest(rows, rest) {
    const list = rows[0].parentElement;
    const mine = list.querySelector(":scope > [data-share-rest]");
    if (mine && mine.dataset.shareRest === rest) return;
    if (mine) mine.remove();
    if (!rest || list.querySelector(":scope > .all-others") || Array.from(list.querySelectorAll(".tooltip-more")).some((more) => more.textContent.trim().startsWith("+"))) return;
    let after = rows[rows.length - 1];
    while (after.nextElementSibling && after.nextElementSibling.matches(".hint, .lead-margin, .seat-change")) after = after.nextElementSibling;
    if (rows[0].matches(".tooltip-candidate")) {
      after.insertAdjacentHTML("afterend", `<div class="tooltip-more all-others" data-share-rest="${rest}">All others: ${rest}%</div>`);
      return;
    }
    const photo = typeof NO_PHOTO_AVATAR_URL === "string" ? `<img class="candidate-photo" src="${NO_PHOTO_AVATAR_URL}" alt="" loading="lazy" style="background: #8a8f98;">` : "";
    after.insertAdjacentHTML("afterend", `<div class="candidate-row other-votes all-others" data-share-rest="${rest}"><span>${photo}All others</span><span>${rest}%</span></div>`);
  }

  function tidyList(rows) {
    const texts = rows.map(textNodes);
    const { shares, rest } = review(texts.map((nodes) => nodes.map(settled).join(" ")));
    rows.forEach((row, i) => {
      if (!shares[i]) return;
      const [was, now] = shares[i];
      const node = texts[i].find((n) => settled(n).includes(was));
      if (!node) return;
      const counted = node.parentElement.closest("[data-lrm-pct]");       // live_result_motion.js counts to this figure
      if (counted) counted.setAttribute("data-lrm-pct", String(Number(now) / 100));
      if (node.nodeValue.includes(was)) node.nodeValue = node.nodeValue.replace(was, now);
    });
    showRest(rows, rest);
  }

  // The lists a change touched, so a redraw of the map or the ticker costs nothing.
  function listsOf(node, lists) {
    const el = node && node.nodeType === 1 ? node : node && node.parentElement;
    if (!el) return;
    const row = el.closest(ROWS);
    if (row) lists.add(row.parentElement);
    else el.querySelectorAll(ROWS).forEach((found) => lists.add(found.parentElement));
  }

  function tidy(lists) {
    lists.forEach((list) => {
      if (!list || list.closest('[id*="poll"], [class*="polling"]')) return;
      const rows = Array.from(list.children).filter((child) => child.matches(ROWS) && !child.matches(".all-others"));
      if (rows.length) tidyList(rows);
    });
  }

  // live_result_motion.js puts a refreshed panel right before it patches the one on screen, so it never counts towards an unrounded figure.
  root.ShareTotals = {
    tidyContainer(container) {
      const lists = new Set();
      listsOf(container, lists);
      tidy(lists);
    },
  };

  // A mutation observer runs before the next paint, so a list is never seen with the unrounded figures.
  new MutationObserver((records) => {
    const lists = new Set();
    for (const record of records) {
      if (record.type === "characterData") listsOf(record.target, lists);
      else record.addedNodes.forEach((node) => listsOf(node, lists));
    }
    if (lists.size) tidy(lists);
  }).observe(document.body, { childList: true, subtree: true, characterData: true });
  const first = new Set();
  listsOf(document.body, first);
  tidy(first);
})(typeof window !== "undefined" ? window : globalThis);

// Keeps an open page's polling current without a reload (improvements.txt, worldwide poll collection reform, stage 6).
//
// The browser never contacts a pollster or Wikipedia: it only asks THIS server, through one light document (/api/polls/revision), which dataset revision each polling source is at. A revision only
// advances when the published polls really changed, so an unchanged check costs nothing visible. When a source's revision moves, a `polling:changed` event carrying that source's API prefixes is
// dispatched; the views that show polling (map sidebar blocks, a /polls/... detail page, the /polls listing) re-read just their own data and keep the last good version if the read fails.
//   * visible pages check every 45 s; a hidden tab does not poll, and checks once when it becomes visible, regains focus, or the network returns;
//   * a websocket "polling_revision" message (map pages) applies the same comparison immediately;
//   * one request in flight at a time; a failed check changes nothing.
(function () {
  const INTERVAL_MS = 45000;
  let known = null;                      // { sourceKey: revision } from the first successful answer
  let inFlight = false;
  let timer = null;

  function apply(doc) {
    if (!doc || !doc.sources) return;
    const prefixes = [];
    Object.entries(doc.sources).forEach(([key, entry]) => {
      if (known && known[key] !== undefined && known[key] !== entry.revision) prefixes.push(...(entry.api_prefixes || []));
    });
    known = Object.fromEntries(Object.entries(doc.sources).map(([key, entry]) => [key, entry.revision]));
    if (prefixes.length) window.dispatchEvent(new CustomEvent("polling:changed", { detail: { apiPrefixes: prefixes } }));
  }

  function check() {
    if (inFlight || document.hidden) return;
    inFlight = true;
    fetch("/api/polls/revision", { cache: "no-cache" })
      .then((r) => (r.ok ? r.json() : Promise.reject(new Error("HTTP " + r.status))))
      .then(apply)
      .catch(() => {})
      .finally(() => { inFlight = false; });
  }

  function schedule() {
    clearInterval(timer);
    timer = setInterval(check, INTERVAL_MS);
  }

  document.addEventListener("visibilitychange", () => { if (!document.hidden) check(); });
  window.addEventListener("focus", check);
  window.addEventListener("online", check);
  window.pollingRefresh = { apply, check };
  check();
  schedule();
})();

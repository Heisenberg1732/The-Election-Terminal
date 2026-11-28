// Run once in the Console of the official Knesset 26 results page on the
// laptop running Election Terminal. Keep that tab open. No extension or cookies
// are exported: only the public results CSV is forwarded to the local receiver.
(() => {
  "use strict";
  if (!/^https:\/\/(?:cdn-)?votes26\.bechirot\.gov\.il(?::443)?$/.test(location.origin)) {
    throw new Error("Open the official Knesset 26 results page before starting the live bridge.");
  }
  if (/סביבת\s*בדיקות|test\s+environment|TEST_ONLY/i.test(document.body.innerText)) {
    throw new Error("This page is marked as a test environment. No results will be forwarded.");
  }
  window.ElectionTerminalIsraelLive?.stop();
  const config = window.ElectionTerminalIsraelLiveConfig || {};
  const target = config.target || "http://127.0.0.1:8000/api/israel/relay";
  if (!/^http:\/\/(?:127\.0\.0\.1|localhost|\[::1\])(?::\d+)?\/api\/israel\/relay$/.test(target)) {
    throw new Error("The receiver must be the local Election Terminal app.");
  }
  function officialExportUrl(value) {
    try {
      const url = new URL(value, location.href);
      return url.protocol === "https:" && /^(?:cdn-)?(?:votes|media)26\.bechirot\.gov\.il$/.test(url.hostname) && /\.csv$/i.test(url.pathname) && !url.username && !url.password ? url : null;
    } catch (_) {
      return null;
    }
  }
  // The page can also link to older elections. Ignore those links before
  // selecting a locality export, rather than rejecting the entire setup.
  const link = Array.from(document.querySelectorAll("a[href]"))
    .map((a) => officialExportUrl(a.href))
    .find((url) => url && /\/expc\.csv$/i.test(url.pathname));
  // This fallback is the real export URL recorded in the owner's CEC download.
  const selectedUrl = config.exportUrl || link?.href || "https://media26.bechirot.gov.il/files/expc.csv?";
  const exportUrl = officialExportUrl(selectedUrl);
  if (!exportUrl) {
    throw new Error(`Invalid locality export URL: ${selectedUrl}. Use an HTTPS CSV download on an official Knesset 26 host, or delete ElectionTerminalIsraelLiveConfig.exportUrl to use automatic selection.`);
  }
  const interval = Math.max(60000, Math.min(Number(config.interval) || 60000, 900000));
  const fetchImpl = window.fetch.bind(window);
  let stopped = false, timer = null, inFlight = null, controller = null;
  let lastDigest = null, failures = 0, retryAfter = 0;
  const bridge = {
    status: "starting", lastAcceptedAt: null, lastError: null, exportUrl: exportUrl.href,
    stop() {
      stopped = true;
      clearTimeout(timer);
      controller?.abort();
      bridge.status = "stopped";
    },
    pollNow() { return poll(); },
  };
  window.ElectionTerminalIsraelLive = bridge;

  async function perform() {
    controller = new AbortController();
    const deadline = setTimeout(() => controller.abort(), 25000);
    try {
      const response = await fetchImpl(exportUrl.href, { cache: "no-cache", credentials: "same-origin", signal: controller.signal });
      if (!response.ok) {
        retryAfter = Math.max(0, Number(response.headers.get("retry-after")) || 0) * 1000;
        if (response.status === 401 || response.status === 403) {
          stopped = true;
          bridge.status = "blocked";
        }
        throw new Error(`Official download returned HTTP ${response.status}. Check the official tab; no security check will be bypassed.`);
      }
      const modified = Date.parse(response.headers.get("last-modified") || "");
      if (Number.isFinite(modified) && modified < Date.parse("2026-10-27T22:00:00+02:00")) {
        stopped = true;
        bridge.status = "blocked";
        throw new Error("The export is dated before polls closed; it may be a test file. No votes were forwarded.");
      }
      const bytes = await response.arrayBuffer();
      if (bytes.byteLength > 8 * 1024 * 1024) throw new Error("The CSV exceeds the receiver's size limit.");
      let body;
      try { body = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
      catch (_) { body = new TextDecoder("windows-1255", { fatal: true }).decode(bytes); }
      if (body.trimStart().startsWith("<")) {
        stopped = true;
        bridge.status = "blocked";
        throw new Error("The official download returned HTML instead of results. Check the official page in your browser.");
      }
      const header = body.split(/\r?\n/, 1)[0];
      if (!header.includes("שם ישוב") || !header.includes("כשרים")) throw new Error("The response is not the expected locality-results CSV.");
      const digest = Array.from(new Uint8Array(await crypto.subtle.digest("SHA-256", bytes)), (n) => n.toString(16).padStart(2, "0")).join("");
      if (stopped) return false;
      if (digest === lastDigest) { bridge.status = "connected"; return false; }
      const sourceAsOf = Number.isFinite(modified) && modified <= Date.now() ? new Date(modified).toISOString() : null;
      const accepted = await fetchImpl(target, {
        method: "POST", mode: "cors", credentials: "omit", signal: controller.signal,
        headers: { "Content-Type": "text/plain;charset=UTF-8" },
        body: JSON.stringify({ url: exportUrl.href, pageUrl: location.href, status: 200, contentType: "text/csv", sourceAsOf, body }),
      });
      if (!accepted.ok) throw new Error(`Local receiver returned HTTP ${accepted.status}. Check the app and its source-validation log.`);
      lastDigest = digest;
      bridge.lastAcceptedAt = new Date().toISOString();
      bridge.status = "connected";
      console.info("[Election Terminal] New official locality snapshot accepted by the local app.");
      return true;
    } finally {
      clearTimeout(deadline);
      controller = null;
    }
  }

  function poll() {
    if (stopped) return Promise.resolve(false);
    if (inFlight) return inFlight;
    clearTimeout(timer);
    inFlight = perform().then((changed) => {
      failures = 0;
      bridge.lastError = null;
      return changed;
    }).catch((error) => {
      if (stopped && bridge.status === "stopped") return false;
      failures += 1;
      bridge.lastError = error.message;
      if (!stopped) bridge.status = "error";
      console.warn("[Election Terminal]", error.message, "If the browser blocks the public export or localhost delivery, keep using verified CSV downloads. Do not disable browser security.");
      return false;
    }).finally(() => {
      inFlight = null;
      if (!stopped) timer = setTimeout(poll, Math.max(Math.min(interval * 2 ** Math.min(failures, 4), 900000), Math.min(retryAfter, 3600000)));
      retryAfter = 0;
    });
    return inFlight;
  }
  console.info("[Election Terminal] Live locality bridge starting. Keep this official tab open; stop with ElectionTerminalIsraelLive.stop().");
  bridge.ready = poll();
})();

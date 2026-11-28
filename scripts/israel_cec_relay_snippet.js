// Paste this whole script into the browser's developer console (F12 > Console) on the Central Elections Committee's results page (the one that is updating for you), then leave the tab open.
// It forwards every JSON / CSV / text response that page loads -- including its own refreshes -- to The Election Terminal running on THIS computer (http://127.0.0.1:8000/api/israel/relay).
// It only reads what your browser already received; it sends nothing anywhere else, and the server keeps it only if the address is on bechirot.gov.il or data.gov.il.
// If the page's security policy blocks the connection to 127.0.0.1 you will see an error in the console: then save a HAR file instead (Network tab > right-click > "Save all as HAR with content").
(() => {
  const TARGET = "http://127.0.0.1:8000/api/israel/relay";
  const WANT = /json|csv|text|xml/i;
  const nativeFetch = window.fetch.bind(window);
  let sent = 0;
  const forward = (url, status, contentType, body) => {
    if (!body || status !== 200 || !WANT.test(contentType || "")) return;
    try {
      const parsed = new URL(url, location.href);
      if (parsed.protocol !== "https:" || !/(^|\.)(bechirot|data)\.gov\.il$/.test(parsed.hostname)) return;
    } catch (_) { return; }
    nativeFetch(TARGET, { method: "POST", mode: "no-cors", headers: { "Content-Type": "text/plain" }, body: JSON.stringify({ url, status, contentType, body, pageUrl: location.href }) })
      .then(() => { sent += 1; if (sent % 20 === 1) console.log(`[relay] ${sent} responses forwarded; latest: ${url}`); })
      .catch((e) => console.warn("[relay] could not reach the local server:", e));
  };
  window.fetch = function (...args) {
    return nativeFetch(...args).then((response) => {
      try { response.clone().text().then((text) => forward(response.url, response.status, response.headers.get("content-type"), text)); } catch (e) { /* never break the page */ }
      return response;
    });
  };
  const nativeOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url, ...rest) {
    this.addEventListener("load", () => {
      try {
        if (this.responseType === "" || this.responseType === "text") forward(this.responseURL || url, this.status, this.getResponseHeader("content-type"), this.responseText);
      } catch (e) { /* never break the page */ }
    });
    return nativeOpen.call(this, method, url, ...rest);
  };
  console.log("[relay] installed: reload the data (or wait for the page's own refresh) and responses will be forwarded");
})();

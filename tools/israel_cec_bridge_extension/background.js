// Election Terminal: Israel CEC bridge.
// The CEC's servers answer this person's browser but not the computer running Election Terminal, and the official pages' security policy stops a pasted console script from delivering
// to the local app. A browser extension the person installs themselves can do both: it reads the PUBLIC locality results CSV once a minute (with the browser's own session, so the CEC's
// browser check passes), and POSTs a CHANGED file to Election Terminal on this same computer. Nothing is stored or sent anywhere else, no cookie leaves the browser, and Election
// Terminal still validates the file (current election, official address, real counts) before anything is published.
"use strict";

const EXPORT_URL = "https://media26.bechirot.gov.il/files/expc.csv";
const PAGE_URL = "https://votes26.bechirot.gov.il/";
const RECEIVER = "http://127.0.0.1:8000/api/israel/relay";
const MAX_BYTES = 8 * 1024 * 1024;
const ALARM = "israel-cec-poll";

async function sha256(buffer) {
  const digest = await crypto.subtle.digest("SHA-256", buffer);
  return Array.from(new Uint8Array(digest)).map((b) => b.toString(16).padStart(2, "0")).join("");
}

function setStatus(text, badge, color) {
  chrome.action.setBadgeText({ text: badge });
  chrome.action.setBadgeBackgroundColor({ color });
  chrome.storage.local.set({ status: text, at: new Date().toISOString() });
}

async function poll() {
  try {
    const response = await fetch(`${EXPORT_URL}?t=${Date.now()}`, { cache: "no-store", credentials: "include" });
    if (!response.ok) return setStatus(`CEC answered HTTP ${response.status}`, String(response.status), "#b00020");
    const bytes = await response.arrayBuffer();
    if (!bytes.byteLength) return setStatus("The CEC sent an empty file (its browser check may need the results page opened once in this browser).", "…", "#b26a00");
    if (bytes.byteLength > MAX_BYTES) return setStatus("The CSV is larger than the receiver accepts.", "big", "#b00020");
    let body;
    try { body = new TextDecoder("utf-8", { fatal: true }).decode(bytes); }
    catch (_) { body = new TextDecoder("windows-1255").decode(bytes); }
    if (body.trimStart().startsWith("<")) return setStatus("The CEC sent a web page, not the CSV (open the results page in this browser once).", "html", "#b26a00");
    const digest = await sha256(bytes);
    const { last } = await chrome.storage.local.get("last");
    if (last === digest) return setStatus("Connected; no new CEC data since the last file.", "ok", "#1b7f3b");
    const modified = response.headers.get("last-modified");
    const entry = { url: EXPORT_URL, pageUrl: PAGE_URL, status: 200, contentType: "text/csv", body, sourceAsOf: modified ? new Date(modified).toISOString() : null };
    const sent = await fetch(RECEIVER, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(entry) });
    if (sent.status !== 204) return setStatus(`Election Terminal refused the file (HTTP ${sent.status}). Is the app running?`, "!", "#b00020");
    await chrome.storage.local.set({ last: digest });
    setStatus("Sent a new CEC file to Election Terminal.", "new", "#1b7f3b");
  } catch (error) {
    setStatus(`Could not reach the CEC or Election Terminal: ${error && error.message}`, "!", "#b00020");
  }
}

chrome.runtime.onInstalled.addListener(() => { chrome.alarms.create(ALARM, { periodInMinutes: 1 }); poll(); });
chrome.runtime.onStartup.addListener(() => { chrome.alarms.create(ALARM, { periodInMinutes: 1 }); poll(); });
chrome.alarms.onAlarm.addListener((alarm) => { if (alarm.name === ALARM) poll(); });
chrome.action.onClicked.addListener(() => poll());

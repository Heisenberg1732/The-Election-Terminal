// A refresh keeps you on the page you were on (owner, 31 December 2026).
//
// Most views of the map have no address of their own (a country, the U.S. national map, a constituency, a chosen
// round), so the address alone cannot bring them back. This keeps, for this tab only, the address the page was
// opened at and the choices clicked since; after a refresh it opens that address and makes the same choices again.
// Nothing is kept for a new visit, a link or a bookmark: only a refresh. A broadcast display screen follows its
// controller and is left alone.
(function () {
  "use strict";

  var KEY = "electionTerminal:view";
  var MAX_STEPS = 60;
  // Controls that are not a change of view: drawing, zooming, screen and settings buttons.
  var IGNORED = "#map-tools-panel, #zoom-control, #fullscreen-btn, #settings-dropdown, #calendar-btn, #calendar-overlay, " +
    "#pen-canvas, #pen-cursor-dot, #ticker-bar, #metternich-btn, #metternich-panel, [id^='remote-'], .brand";
  var STATE_CLASSES = /^(active|selected|open|hover|focus|is-.*|current|expanded|highlighted)$/;

  var store = window.sessionStorage;
  try {
    if (store.getItem("electionTerminalRemoteDisplayRoom") && store.getItem("electionTerminalRemoteDisplayPaused") !== "1") return;
  } catch (e) { return; }                                   // storage switched off: a refresh behaves as the browser's own

  function read() {
    try { return JSON.parse(store.getItem(KEY) || "null"); } catch (e) { return null; }
  }
  function write(value) {
    try { store.setItem(KEY, JSON.stringify(value)); } catch (e) { /* full or switched off */ }
  }
  function address() { return location.pathname + location.search; }

  // ---- what is on screen -------------------------------------------------------------------------------------

  // map_app.js's own top-level variables; reading one before that script has run throws, hence the try.
  function peek(reader) {
    try { var value = reader(); return value === undefined || value === null ? "" : String(value); } catch (e) { return ""; }
  }

  function hash(text) {
    var h = 5381;
    for (var i = 0; i < text.length; i++) h = ((h << 5) + h + text.charCodeAt(i)) | 0;
    return h;
  }

  function onWorldMap() {
    return peek(function () { return showingWorld; }) === "true" && peek(function () { return mode; }) === "national";
  }

  function signature() {
    var active = [];
    document.querySelectorAll("main .active, header .active, main .selected, main [aria-selected='true'], main [aria-pressed='true'], details[open]").forEach(function (el) {
      if (!el.closest(IGNORED)) active.push(el.id || (el.textContent || "").trim().slice(0, 30));
    });
    var words = "";
    ["topbar", "topbar-contents"].forEach(function (id) { var el = document.getElementById(id); if (el) words += el.innerText; });
    var main = document.querySelector("main");
    if (main) words += main.innerText;
    return hash([
      address(),
      peek(function () { return showingWorld; }), peek(function () { return mode; }), peek(function () { return activeCountryMap; }),
      peek(function () { return worldYear; }), peek(function () { return usElectionYear; }), peek(function () { return currentNationalOfficeType; }),
      peek(function () { return currentStateFips; }), peek(function () { return selectedRaceId; }), peek(function () { return currentElectionType; }),
      active.join(","), words.replace(/\s+/g, " "),
    ].join("|"));
  }

  // ---- naming an element so the same one can be found after the refresh ----------------------------------------

  function datumKey(datum) {
    if (datum === null || typeof datum !== "object") return "";
    var p = datum.properties || datum;
    return [datum.id, p.fips, p.GEOID, p.district_number, p.id, p.code, p.name, p.NAME, datum.name]
      .filter(function (v) { return v !== undefined && v !== null && typeof v !== "object" && v !== ""; }).join("~");
  }

  function words(el) { return (el.textContent || "").replace(/[0-9.,%+]+/g, "").replace(/\s+/g, " ").trim().slice(0, 80); }
  function classes(el) { return (el.getAttribute("class") || "").split(/\s+/).filter(function (c) { return c && !STATE_CLASSES.test(c); }).join(" "); }
  function dataOf(el) {
    var out = {};
    Array.prototype.forEach.call(el.attributes, function (a) { if (a.name.indexOf("data-") === 0 && a.value.length < 100) out[a.name] = a.value; });
    return out;
  }
  function scopeOf(el) {
    var parent = el.parentElement;
    while (parent && !parent.id) parent = parent.parentElement;
    return parent ? parent.id : null;
  }
  function candidates(scope, tag) {
    var root = scope ? document.getElementById(scope) : document;
    return root ? Array.prototype.slice.call(root.getElementsByTagName(tag)) : [];
  }

  function describe(target, event) {
    var shape = target;
    while (shape && shape.namespaceURI === "http://www.w3.org/2000/svg" && shape.localName !== "svg") {
      var key = datumKey(shape.__data__);
      if (key) return { kind: "datum", scope: scopeOf(shape), tag: shape.localName, key: key, cls: classes(shape) };
      shape = shape.parentElement;
    }
    var el = target.closest("button, a, summary, li, tr, [role='button'], [role='tab'], [role='menuitem']") || target;
    if (el.id) return { kind: "id", id: el.id };
    var scope = scopeOf(el), tag = el.localName;
    var found = { kind: "like", scope: scope, tag: tag, cls: classes(el), data: dataOf(el), text: words(el), index: candidates(scope, tag).indexOf(el) };
    if (tag === "canvas") {
      var box = el.getBoundingClientRect();
      found.at = [(event.clientX - box.left) / (box.width || 1), (event.clientY - box.top) / (box.height || 1)];
    }
    return found;
  }

  function visible(el) { var box = el.getBoundingClientRect(); return box.width > 0 && box.height > 0; }

  function find(spec) {
    if (spec.kind === "id") return document.getElementById(spec.id);
    var best = null, bestScore = 0;
    var list = candidates(spec.scope, spec.tag);
    if (!list.length && spec.scope) list = candidates(null, spec.tag);
    for (var i = 0; i < list.length; i++) {
      var el = list[i], score = 0;
      if (spec.kind === "datum") {
        if (datumKey(el.__data__) !== spec.key) continue;
        score = 1 + (classes(el) === spec.cls ? 2 : 0);
      } else {
        var data = dataOf(el), names = Object.keys(spec.data || {});
        if (names.some(function (n) { return data[n] !== spec.data[n]; })) continue;
        var sameWords = words(el) === spec.text;
        if (!names.length && spec.text && !sameWords) continue;
        if (!names.length && !spec.text && (i !== spec.index || classes(el) !== spec.cls)) continue;
        score = 1 + (names.length ? 4 : 0) + (sameWords ? 3 : 0) + (classes(el) === spec.cls ? 1 : 0) + (i === spec.index ? 1 : 0);
      }
      if (visible(el)) score += 10;
      if (score > bestScore) { best = el; bestScore = score; }
    }
    return best;
  }

  // ---- recording ---------------------------------------------------------------------------------------------

  var record = null;
  var restoring = false;
  var lastClickAt = 0;

  // The year the home page shows by itself: the visitor's own, from 1 January (world_year.js's worldDefaultYear).
  function homeYear() { return Math.min(Math.max(2026, new Date().getFullYear()), 2028); }
  // The address that reopens the world map as it was: plain "/" while the year shown is still the home page's own.
  function worldAddress(year) { return year === homeYear() ? "/" : "/?year=" + year; }

  // Drops the steps that led back to where an earlier step had already been, and starts afresh at the world map.
  function compact() {
    var now = signature();
    if (onWorldMap()) {
      var year = Number(peek(function () { return worldYear; }));
      record.base = address();
      record.year = 0;
      // The world map's year is remembered as a year, not an address, so that a refresh after New Year's midnight still
      // returns to the year that was on screen.
      if (year && location.pathname === "/" && (location.search === "" || location.search === "?year=" + year)) record.year = year;
      record.steps = [];
      return now;
    }
    for (var i = 0; i < record.steps.length; i++) {
      if (record.steps[i].before === now) { record.steps.length = i; break; }
    }
    return now;
  }

  function add(step) {
    if (restoring || !record || !document.querySelector("main")) return;
    var now = compact();
    if (record.steps.length >= MAX_STEPS) return;
    step.before = now;
    var last = record.steps[record.steps.length - 1];
    if (last && step.type === "set" && last.type === "set" && JSON.stringify(last.spec) === JSON.stringify(step.spec)) {
      step.before = last.before;                              // a slider moved again: only where it was left matters
      record.steps.pop();
    }
    record.steps.push(step);
    write(record);
  }

  function ignored(target) { return !(target instanceof Element) || Boolean(target.closest(IGNORED)); }

  function listen() {
    document.addEventListener("click", function (event) {
      if (!event.isTrusted || ignored(event.target) || event.target.closest("input, select, textarea, option, label")) return;
      lastClickAt = Date.now();
      add({ type: "click", spec: describe(event.target, event) });
    }, true);
    document.addEventListener("change", function (event) {
      var el = event.target;
      if (!event.isTrusted || ignored(el) || !el.matches("select, input[type='range'], input[type='checkbox'], input[type='radio']")) return;
      add({ type: "set", spec: describe(el, event), value: el.value, checked: el.checked });
    }, true);
    document.addEventListener("keydown", function (event) {
      if (event.isTrusted && event.key === "Escape" && event.target instanceof Element && !ignored(event.target)) add({ type: "escape" });
    }, true);
    window.addEventListener("popstate", function () {
      if (Date.now() - lastClickAt > 700) add({ type: "back" });           // the browser's own Back / Forward, not a button on the page
    });
    window.addEventListener("pagehide", function () {
      if (restoring || !record) return;
      if (document.querySelector("main")) compact();
      write(record);
    });
  }

  // ---- restoring ---------------------------------------------------------------------------------------------

  var pending = 0, quietSince = Date.now();

  function watchFetches() {
    var original = window.fetch;
    if (!original) return;
    window.fetch = function () {
      pending++;
      var done = function () { pending = Math.max(0, pending - 1); quietSince = Date.now(); };
      var result = original.apply(this, arguments);
      result.then(done, done);
      return result;
    };
  }

  function sleep(ms) { return new Promise(function (resolve) { setTimeout(resolve, ms); }); }

  // The last choice has finished loading and drawing: nothing being fetched for a moment (never waited on for long).
  async function settled() {
    var started = Date.now();
    await sleep(150);
    while (Date.now() - started < 6000 && (pending > 0 || Date.now() - quietSince < 120)) await sleep(40);
  }

  async function waitFor(spec) {
    var started = Date.now(), el = find(spec);
    while (Date.now() - started < 6000) {
      // A menu entry that only shows on hover is chosen though it is not on screen: not waited for long.
      if (el && (visible(el) || Date.now() - started > 900)) return el;
      await sleep(120);
      el = find(spec);
    }
    return el;
  }

  function press(el, spec) {
    var box = el.getBoundingClientRect();
    var at = spec.at || [0.5, 0.5];
    el.dispatchEvent(new MouseEvent("click", { bubbles: true, cancelable: true, view: window, detail: 1,
      clientX: box.left + box.width * at[0], clientY: box.top + box.height * at[1] }));
  }

  async function replay(steps) {
    var stopped = false;
    var stop = function (event) { if (event.isTrusted) stopped = true; };      // the visitor takes over: leave the page to them
    window.addEventListener("pointerdown", stop, true);
    window.addEventListener("keydown", stop, true);
    var done = 0;
    try {
      await settled();
      for (; done < steps.length && !stopped; done++) {
        var step = steps[done];
        if (step.type === "back") history.back();
        else if (step.type === "escape") document.body.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
        else {
          var el = await waitFor(step.spec);
          if (!el || stopped) break;
          if (step.type === "click") press(el, step.spec);
          else {
            el.value = step.value;
            if (step.checked !== undefined) el.checked = step.checked;
            el.dispatchEvent(new Event("input", { bubbles: true }));
            el.dispatchEvent(new Event("change", { bubbles: true }));
          }
        }
        await settled();
      }
    } finally {
      window.removeEventListener("pointerdown", stop, true);
      window.removeEventListener("keydown", stop, true);
      record.steps = steps.slice(0, done);        // what was actually reached: a second refresh returns there
      write(record);
      restoring = false;
    }
  }

  // The page is not shown while the choices are made again, so it appears where you left it.
  function hideUntil(work) {
    var root = document.documentElement;
    root.style.opacity = "0";
    var show = function () { root.style.opacity = ""; };
    var limit = setTimeout(show, 9000);
    work().then(function () { clearTimeout(limit); show(); }, function () { clearTimeout(limit); show(); });
  }

  // ---- start -------------------------------------------------------------------------------------------------

  var saved = read();
  var navigation = window.performance && performance.getEntriesByType && performance.getEntriesByType("navigation")[0];
  var resuming = Boolean(saved && saved.resume);
  var reloaded = Boolean(saved && navigation && navigation.type === "reload");

  if (saved && saved.steps && saved.steps.length && (reloaded || resuming)) {
    var base = saved.year ? worldAddress(saved.year) : saved.base;
    if (!resuming && address() !== base) {
      saved.resume = true;
      write(saved);
      location.replace(base);                      // back to where this page was opened, then the same choices again
      return;
    }
    delete saved.resume;
    record = saved;
    restoring = true;
    write(record);
    watchFetches();
    hideUntil(function () {
      return new Promise(function (resolve) {
        window.addEventListener("load", function () { replay(record.steps.slice()).then(resolve, resolve); });
      });
    });
  } else {
    record = { base: address(), steps: [] };
    write(record);
    watchFetches();
  }
  listen();
})();

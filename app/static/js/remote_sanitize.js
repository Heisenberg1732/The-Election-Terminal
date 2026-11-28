// Display-side safety rules for the broadcast mirror (see remote_sync.js and app/services/remote_guard.py).
//
// A display receives HTML from the relay and a path to navigate to. It must never trust either: the relay is reachable by whoever can reach the server, so the
// display neutralises what it is given before touching its own page. This file has no dependency on the rest of the app so it can be tested on its own.
//
//   sanitizeMirroredHtml(html)  -> the same markup with scripts, frames, every event-handler attribute and script URLs removed. The mirrored regions are
//                                  passive on a display; its Broadcasting and Fullscreen buttons are wired in script (remote_sync.js), not by attribute.
//   isSafeNavigationPath(path)  -> true only for a same-site path ("/state/24?x=1"): no scheme, no "//", no backslash or control characters.
(function () {
  "use strict";

  const REMOVED_ELEMENTS = new Set(["script", "iframe", "frame", "frameset", "object", "embed", "applet", "link", "meta", "base", "template", "noscript"]);
  const URL_ATTRIBUTES = new Set(["href", "xlink:href", "src", "action", "formaction", "data", "poster", "background", "ping", "manifest", "codebase"]);
  const MAX_PATH = 2048;

  function unsafeUrl(value) {
    // Browsers ignore whitespace/control characters inside a scheme ("java\nscript:"), so compare with them removed.
    let compact = "";
    for (const ch of String(value)) {
      const code = ch.codePointAt(0);
      const ignored = code <= 0x20 || (code >= 0x7f && code <= 0xa0) || code === 0x1680 || code === 0x180e || (code >= 0x2000 && code <= 0x200f)
        || code === 0x2028 || code === 0x2029 || code === 0x205f || code === 0x3000 || code === 0xfeff;
      if (!ignored) compact += ch;
    }
    compact = compact.toLowerCase();
    return /^(javascript|vbscript|livescript):/.test(compact) || /^data:(text\/(html|javascript|xml)|application\/)/.test(compact);
  }

  function sanitizeMirroredFragment(html) {
    // A <template>'s content is inert while it is parsed and walked: nothing runs and no image loads until the cleaned markup is inserted by the caller.
    const holder = document.createElement("template");
    holder.innerHTML = String(html);
    for (const el of Array.from(holder.content.querySelectorAll("*"))) {
      const tag = el.localName.toLowerCase();
      if (REMOVED_ELEMENTS.has(tag)) {
        el.remove();
        continue;
      }
      if ((tag === "set" || tag === "animate") && /href/i.test(el.getAttribute("attributeName") || "")) {
        el.remove();                                  // SMIL can rewrite an href to a script URL
        continue;
      }
      for (const attr of Array.from(el.attributes)) {
        const name = attr.name.toLowerCase();
        const value = attr.value;
        if (name.startsWith("on")) {
          el.removeAttribute(attr.name);              // every event-handler attribute: the page wires its own controls in script (remote_sync.js)
        } else if (name === "srcdoc") {
          el.removeAttribute(attr.name);
        } else if (URL_ATTRIBUTES.has(name) && unsafeUrl(value)) {
          el.removeAttribute(attr.name);
        }
      }
    }
    return holder.content;
  }

  function sanitizeMirroredHtml(html) {
    const holder=document.createElement('template');
    holder.content.appendChild(sanitizeMirroredFragment(html));
    return holder.innerHTML;
  }

  function isSafeNavigationPath(path) {
    if (typeof path !== "string" || path.length === 0 || path.length > MAX_PATH) return false;
    if (path[0] !== "/" || path[1] === "/") return false;
    if (path.indexOf("\\") !== -1) return false;
    for (let i = 0; i < path.length; i += 1) {
      const code = path.charCodeAt(i);
      if (code < 32 || code === 127) return false;
    }
    return true;
  }

  window.RemoteSanitize = { sanitizeMirroredHtml, sanitizeMirroredFragment, isSafeNavigationPath };
})();

// Tablet-as-remote-control: one browser tab ("control" role, normally the
// tablet) drives navigation as it's used completely normally; every
// navigation it makes is relayed by /ws/remote/{room} to every other tab in
// the same room ("display" role, normally this PC's own open window),
// which makes the exact same real navigation (a full page load, not a
// client-side re-render) so it ends up showing exactly what a person
// directly visiting that URL would see -- reuses 100% of this app's
// existing URL-routing/deep-link logic (every office/state/district/race
// query param this app already understands) rather than re-implementing
// "what does this URL mean" a second time here.
//
// Deliberately its own small file, loaded from base.html (not map_app.js),
// so remote-control keeps working from every page (Polls included), not
// just the map.
(function () {
  const DISPLAY_ROOM_KEY = "electionTerminalRemoteDisplayRoom";
  const CONTROL_ROOM_KEY = "electionTerminalRemoteControlRoom";
  const wsProto = window.location.protocol === "https:" ? "wss" : "ws";
  const inputPeerId = randomRoomCode() + randomRoomCode() + randomRoomCode();
  const configuredRelayPort = Number.isInteger(window.REMOTE_RELAY_PORT) && window.REMOTE_RELAY_PORT > 0
    && window.REMOTE_RELAY_PORT <= 65535 ? window.REMOTE_RELAY_PORT : null;
  let relayPort = configuredRelayPort;

  function roomSocketUrl(code, role, channel = "view", port = relayPort) {
    const query = new URLSearchParams({peer: inputPeerId});
    if (channel !== "view") query.set("channel", channel);
    const endpoint = new URL(window.location.href);
    if (port) endpoint.port = String(port);
    return `${wsProto}://${endpoint.host}/ws/remote/${encodeURIComponent(code)}/${role}?${query}`;
  }
  function newRoomSocket(code, role, channel = 'view') {
    const direct = relayPort !== null;
    const socket = new WebSocket(roomSocketUrl(code,role,channel));
    if (direct) {
      let opened = false;
      const fallback = () => { if (!opened) relayPort = null; };
      const timeout = setTimeout(() => {
        if (!opened && socket.readyState === WebSocket.CONNECTING) { fallback(); socket.close(); }
      },1500);
      socket.addEventListener('open',()=>{opened=true;clearTimeout(timeout);});
      socket.addEventListener('error',fallback);
      socket.addEventListener('close',()=>{clearTimeout(timeout);fallback();});
    }
    return socket;
  }
  let relayProbe = null;
  setInterval(() => {
    // A temporary worker outage must not pin this page to the slower bridge
    // forever. Probe without changing the current session; upgrade only once
    // the isolated server has answered its own heartbeat.
    if (relayPort || !configuredRelayPort || relayProbe || document.hidden) return;
    const role=activeRemoteRole, room=role==='control'?controllerCode:displayCode;
    if (!room || !['control','display'].includes(role) || !inputActive(room,role)) return;
    const socket=new WebSocket(roomSocketUrl(room,role,'input',configuredRelayPort));
    relayProbe=socket;
    const timeout=setTimeout(()=>socket.close(),1500);
    socket.addEventListener('open',()=>socket.send(JSON.stringify({type:'ping'})));
    socket.addEventListener('message',event=>{
      let message;try{message=JSON.parse(event.data);}catch(_){return;}
      if(message.type!=='pong' || !inputActive(room,role) || relayPort) return;
      relayPort=configuredRelayPort;
      stopInputSocket();
      if(role==='control') {const old=controlSocket;connectAsController(room);old?.close();}
      else {const old=displaySocket;connectAsDisplay(room);old?.close();}
      socket.close();
    });
    socket.addEventListener('close',()=>{clearTimeout(timeout);if(relayProbe===socket)relayProbe=null;});
  },10000);

  function randomRoomCode(length = 6) {
    const alphabet = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"; // no 0/O/1/I -- easy to read/type aloud
    let code = "";
    // The browser's cryptographic generator: a room code is the only thing between a stranger and control of a display.
    const random = new Uint8Array(length);
    if (window.crypto && window.crypto.getRandomValues) window.crypto.getRandomValues(random);
    else for (let i = 0; i < length; i++) random[i] = Math.floor(Math.random() * 256);
    for (let i = 0; i < length; i++) {
      code += alphabet[random[i] % alphabet.length];          // 256 is a multiple of 32: every letter is equally likely
    }
    return code;
  }
  // A display opened by a visitor who is not on the owner's own network pairs with a code too long to guess (the server refuses a short one from
  // outside, see routes_remote.py); pairing there is by QR code or link, so nobody types it. On the owner's network the short spoken code stays.
  function newDisplayRoomCode() {
    return randomRoomCode(window.REMOTE_STRONG_ROOM_CODES ? 24 : 6);
  }

  // Shared by both roles' own reconnect-after-drop logic (see
  // controllerReconnectDelay/displayReconnectDelay below) -- a real,
  // previously-missing gap: neither socket ever retried a drop on its
  // own before this, so a transient network hiccup (real over Tailscale,
  // relayed through a DERP server rather than a direct connection, or
  // just a laptop briefly sleeping) left the far end permanently stale --
  // "Connecting…" forever -- until someone manually intervened. That's
  // the most likely real cause behind reports of the PC/laptop side
  // "lagging behind," not per-message latency. Starts fast (a dropped
  // connection between two devices sitting a few feet apart should
  // recover in about a second, not several) and only backs off if
  // repeated attempts keep failing.
  const RECONNECT_DELAY_START_MS = 500;
  const RECONNECT_DELAY_CAP_MS = 4000;

  // A WebSocket can sit in readyState OPEN forever without ever firing a
  // real close/error event even though the underlying path is actually
  // dead -- a real, common failure mode specifically over something like
  // Tailscale, where a NAT/relay hop can silently drop an idle connection
  // without sending either side a proper close frame. Left undetected,
  // this looks exactly like "laggy" from the user's side: the socket
  // LOOKS connected (no reconnect ever triggers), but nothing sent on it
  // ever actually arrives. A small app-level ping/pong (the server
  // answers directly, see routes_remote.py's own comment) catches this:
  // no pong within HEARTBEAT_TIMEOUT_MS after a ping means the path is
  // dead, so the socket is force-closed, which hands off to the exact
  // same reconnect logic a real close event would have triggered.
  const HEARTBEAT_INTERVAL_MS = 6000;
  const HEARTBEAT_TIMEOUT_MS = 3000;

  // Shared by both connectAsController and connectAsDisplay. Returns an
  // {onPong, stop} pair: call onPong() from the socket's own "message"
  // handler whenever a {type:"pong"} arrives, and stop() from its "close"
  // handler so a stale timer from a since-replaced socket never fires.
  function wireHeartbeat(socket, onDead) {
    let pingTimer = null;
    let pongTimeout = null;
    function sendPing() {
      if (socket.readyState !== WebSocket.OPEN) return;
      socket.send(JSON.stringify({ type: "ping" }));
      pongTimeout = setTimeout(onDead, HEARTBEAT_TIMEOUT_MS);
    }
    pingTimer = setInterval(sendPing, HEARTBEAT_INTERVAL_MS);
    return {
      onPong() {
        clearTimeout(pongTimeout);
      },
      stop() {
        clearInterval(pingTimer);
        clearTimeout(pongTimeout);
      },
    };
  }

  // ---------- fix: :hover-based nav-dropdowns don't reliably open via touch ----------
  //
  // A general touch-usability fix, not specific to remote control -- but
  // placed here (this file already loads on every page) since it's what
  // makes the topbar's Year/Election Maps/Data Maps & Tools menus (see
  // base.html's #nav-dropdown-year/-election/-dataviz, and style.css's
  // own .nav-dropdown:hover rule) actually usable FROM the tablet at all.
  // Those menus were built as pure CSS :hover/:focus-within reveals --
  // fine with a mouse, but a real, well-known gap on touch devices (a
  // tap's "hover" behavior is inconsistent across mobile browsers, some
  // needing a second tap just to activate a link under a hover-only
  // menu) -- the exact bug already found and fixed for this file's OWN
  // earlier Remote-button dropdown design (that dropdown has since been
  // replaced entirely by a single always-visible #remote-toggle-btn --
  // see toggleRemoteBroadcast -- specifically because a two-item dropdown
  // no longer had any real second choice once role selection became
  // automatic). Rather than replace these three the same way (they're a
  // real, reusable menu-of-links pattern, not a two-button binary
  // choice), a real .open class is toggled by an actual click/tap here,
  // which style.css's own selector now honors alongside :hover -- works
  // identically regardless of whether the browser's own touch-hover
  // emulation cooperates.
  document.querySelectorAll(".nav-dropdown-trigger").forEach((trigger) => {
    trigger.addEventListener("click", (e) => {
      const dropdown = trigger.closest(".nav-dropdown");
      if (!dropdown) return;
      const wasOpen = dropdown.classList.contains("open");
      document.querySelectorAll(".nav-dropdown.open").forEach((d) => d.classList.remove("open"));
      if (!wasOpen) {
        dropdown.classList.add("open");
        e.stopPropagation(); // don't let the very same click immediately close it again via the document listener below
      }
    });
  });
  document.addEventListener("click", () => {
    document.querySelectorAll(".nav-dropdown.open").forEach((d) => d.classList.remove("open"));
  });

  // Keyboard and screen-reader semantics for every topbar dropdown (same .open/:focus-within behavior, no second framework): the trigger announces that it opens a menu and
  // whether it is open; Enter/Space already activate a <button>; Escape closes the menu and returns focus to the trigger; leaving the menu (focus or pointer) re-arms it.
  document.querySelectorAll(".nav-dropdown").forEach((dropdown) => {
    const trigger = dropdown.querySelector(".nav-dropdown-trigger");
    if (!trigger) return;
    trigger.setAttribute("aria-haspopup", "true");
    const shown = () => !dropdown.classList.contains("suppressed") && (dropdown.classList.contains("open") || dropdown.matches(":focus-within") || dropdown.matches(":hover"));
    const sync = () => trigger.setAttribute("aria-expanded", String(shown()));
    sync();
    new MutationObserver(sync).observe(dropdown, { attributes: true, attributeFilter: ["class"] });
    dropdown.addEventListener("focusin", sync);
    dropdown.addEventListener("mouseenter", sync);
    dropdown.addEventListener("focusout", () => setTimeout(() => { if (!dropdown.matches(":focus-within")) dropdown.classList.remove("suppressed"); sync(); }, 0));
    dropdown.addEventListener("mouseleave", () => { dropdown.classList.remove("suppressed"); sync(); });
    trigger.addEventListener("click", () => dropdown.classList.remove("suppressed"));
  });
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape") return;
    const dropdown = document.querySelector(".nav-dropdown.open, .nav-dropdown:focus-within, .nav-dropdown:hover");
    if (!dropdown) return;
    dropdown.classList.remove("open");
    dropdown.classList.add("suppressed");
    const trigger = dropdown.querySelector(".nav-dropdown-trigger");
    if (trigger) trigger.focus();
    const sync = dropdown.querySelector(".nav-dropdown-trigger");
    if (sync) sync.setAttribute("aria-expanded", "false");
  });

  // ---------- full screen toggle ----------
  //
  // General topbar utility, not specific to remote control -- placed here
  // for the same reason as the nav-dropdown touch fix above (this file
  // already loads on every page). Fullscreens the WHOLE page
  // (document.documentElement), not just #map, so it works identically on
  // every page this app has, not only the map view. Standard Fullscreen
  // API on both desktop and touch devices (a real tablet/phone's own
  // Chrome/Edge/Firefox all support it on a plain element the same way a
  // desktop browser does) -- the one real, known exception is iOS Safari,
  // which doesn't expose requestFullscreen on arbitrary elements at all;
  // feature-detected on every call (not just once at load) and the
  // button hidden there rather than shown as a dead control.
  //
  // #fullscreen-btn lives INSIDE #topbar, same as #remote-status/
  // #remote-toggle-btn -- so it's ALSO vulnerable to a topbar dom-sync
  // mirror overwriting its icon/hidden state with whatever the
  // CONTROLLER's own fullscreen state happens to be, not this device's
  // real one. updateFullscreenButton is idempotent and cheap, so it's
  // safe to call it again right after every topbar sync (see
  // reassertOwnRemoteStatus) the same way that function already
  // re-asserts the broadcasting status/toggle button.
  //
  // "Whenever active, stay in full screen" -- the real obstacle here is
  // that the display's own remote-navigate-triggered reload (see
  // connectAsDisplay's own "navigate" handler) is a genuine full page
  // load, and full screen state does NOT survive ANY page load in ANY
  // browser -- there is no API to make it do so. FULLSCREEN_DESIRED_KEY
  // (sessionStorage, survives the reload) records "the user turned this
  // on and hasn't turned it back off," and every fresh script load
  // attempts requestFullscreen() again immediately if that's set. Whether
  // that attempt actually SUCCEEDS depends on the browser: the Fullscreen
  // API requires "transient activation" (a real, recent user gesture) for
  // an ordinary call, which a script-triggered page load never has on its
  // own -- BUT Chromium-based browsers specifically carry fullscreen
  // state across a SAME-ORIGIN navigation made WHILE already fullscreen
  // (exactly what window.location.href = msg.path is, when it runs on a
  // page that's currently fullscreen), so this has a real chance of
  // working seamlessly there. Where it doesn't (Firefox, Safari, or any
  // case the browser declines), the rejected promise is caught silently
  // and the button simply reverts to showing its correct, real "off"
  // state -- one tap puts it right back, rather than a dead retry loop or
  // a misleading icon. This is the most this API allows; no code can
  // force a browser into fullscreen with zero user interaction ever, by
  // design (anti-abuse).
  const FULLSCREEN_DESIRED_KEY = "electionTerminalFullscreenDesired";
  function fullscreenElement() {
    return document.fullscreenElement || document.webkitFullscreenElement || null;
  }
  function updateFullscreenButton() {
    const el = document.documentElement;
    const supported = Boolean(el.requestFullscreen || el.webkitRequestFullscreen);
    const btn = document.getElementById("fullscreen-btn");
    if (btn) btn.classList.toggle("hidden", !supported);
    if (!supported) return;
    const active = Boolean(fullscreenElement());
    const expandIcon = document.getElementById("fullscreen-icon-expand");
    const compressIcon = document.getElementById("fullscreen-icon-compress");
    if (expandIcon) expandIcon.classList.toggle("hidden", active);
    if (compressIcon) compressIcon.classList.toggle("hidden", !active);
    if (btn) {
      const label = active ? "Exit full screen" : "Enter full screen";
      btn.title = label;
      btn.setAttribute("aria-label", label);
    }
  }
  function requestFullscreenBestEffort() {
    const el = document.documentElement;
    const request = el.requestFullscreen || el.webkitRequestFullscreen;
    if (!request) return;
    const result = request.call(el);
    if (result && typeof result.then === "function") {
      result.then(() => sessionStorage.setItem(FULLSCREEN_DESIRED_KEY, "1")).catch(() => {});
    } else {
      // Older webkit-prefixed implementations return nothing (no promise
      // to know success/failure from) -- assume it worked; fullscreenchange
      // firing (or not) is the real source of truth either way.
      sessionStorage.setItem(FULLSCREEN_DESIRED_KEY, "1");
    }
  }
  // Clears FULLSCREEN_DESIRED_KEY BEFORE actually exiting -- the ONE
  // deliberate way this file's own exit ever happens, which is exactly
  // how the fullscreenchange handler below tells "the user genuinely
  // wants out" (this ran first, flag already gone by the time the event
  // fires) apart from every OTHER way fullscreen can end (still set,
  // since nothing else in this file ever clears it) -- see that
  // handler's own comment for why those get fought instead of accepted.
  window.toggleFullscreen = function () {
    if (fullscreenElement()) {
      sessionStorage.removeItem(FULLSCREEN_DESIRED_KEY);
      const exit = document.exitFullscreen || document.webkitExitFullscreen;
      if (exit) exit.call(document);
    } else {
      requestFullscreenBestEffort();
    }
  };
  document.addEventListener("fullscreenchange", () => {
    if (!fullscreenElement() && sessionStorage.getItem(FULLSCREEN_DESIRED_KEY) === "1") {
      // Exited without going through toggleFullscreen's own exit path
      // above (that already cleared the flag, so it would never reach
      // here) -- real, confirmed live: some mobile browsers drop
      // fullscreen on their own the instant history.pushState fires
      // during ordinary in-app navigation (e.g. clicking a state on the
      // national map), even with no real page reload involved at all --
      // a browser quirk this app has no control over, not anything this
      // file's own code does (the only exitFullscreen call anywhere in
      // this codebase is the explicit one two lines up). Recovered
      // immediately, from directly inside this event handler -- the one
      // context browsers still treat as "recent enough" user activation
      // to allow a fresh requestFullscreen() call, unlike an ordinary
      // script-triggered one (e.g. from a plain page-load event) with no
      // gesture behind it at all, which gets rejected outright. Matches
      // this app's own explicit "whenever in fullscreen, stay in
      // fullscreen" requirement -- deliberately fights every exit except
      // the user's own explicit tap on this file's own fullscreen
      // button, Escape included.
      requestFullscreenBestEffort();
    }
    updateFullscreenButton();
  });
  document.addEventListener("webkitfullscreenchange", updateFullscreenButton);
  updateFullscreenButton();
  if (sessionStorage.getItem(FULLSCREEN_DESIRED_KEY) === "1") requestFullscreenBestEffort();

  // Real, reported-live gap in the fullscreenchange recovery above: a
  // dom-sync innerHTML replacement of a mirrored region (see this file's
  // own "dom sync" section below -- #topbar, which contains this exact
  // #fullscreen-btn, is one of the three mirrored regions, replaced
  // wholesale every time its own content genuinely changes) can blur
  // whatever element happened to have focus and drop fullscreen on some
  // real touch-device browsers, WITHOUT ever firing a real user-initiated
  // exit -- confirmed live: happens on both the tablet display and the
  // desktop controller while broadcasting, not just one role. Whether
  // that specific drop fires a real "fullscreenchange" event at all (and
  // so reaches the handler above) is itself browser-dependent, so this
  // is a second, independent real safety net, not a duplicate of it: ANY
  // real tap/click anywhere on the page counts as fresh "transient
  // activation" for the Fullscreen API, so the very next one after a
  // silent drop immediately restores it, regardless of why it dropped or
  // whether fullscreenchange ever fired for it. A no-op on every real
  // tap while already fullscreen (or not desired) -- fullscreenElement()
  // is checked first, so this never fights a real, deliberate exit.
  document.addEventListener("pointerdown", () => {
    if (sessionStorage.getItem(FULLSCREEN_DESIRED_KEY) === "1" && !fullscreenElement()) {
      requestFullscreenBestEffort();
    }
  });

  // ---------- QR pop-up: pairing a tablet or phone with this display ----------
  // Shown on the DISPLAY when Broadcasting is turned on. The code is a link to this program with the room in it (?remote=CODE, handled by the init block at the bottom): scanning it opens
  // the program on the other device, which joins this room as its controller -- from then on it steers what this screen shows. The pop-up says when a device has joined and closes itself.
  let qrModalEl = null;
  let qrPollTimer = null;
  let qrGeneration = 0;
  const qrRequests = new Set();
  function closeJoinQr() {
    qrGeneration++;
    clearTimeout(qrPollTimer);
    qrPollTimer = null;
    qrRequests.forEach(controller => controller.abort());
    qrRequests.clear();
    if (qrModalEl) qrModalEl.remove();
    qrModalEl = null;
    document.removeEventListener("keydown", closeJoinQrOnEscape);
  }
  function closeJoinQrOnEscape(event) {
    if (event.key === "Escape") closeJoinQr();
  }
  function showJoinQr(code) {
    closeJoinQr();
    const generation = qrGeneration;
    const modal = document.createElement("div");
    qrModalEl = modal;
    modal.id = "remote-qr-modal";
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-label", "Connect your device");
    const card = document.createElement("div");
    card.className = "remote-qr-card";
    const title = document.createElement("h3");
    title.textContent = "Connect your device";
    const how = document.createElement("p");
    how.className = "remote-qr-how";
    how.textContent = "Finding this laptop's connection addresses\u2026";
    const routeLabel = document.createElement("label");
    routeLabel.className = "remote-qr-route";
    routeLabel.textContent = "Connect using ";
    routeLabel.hidden = true;
    const route = document.createElement("select");
    route.setAttribute("aria-label", "Connection address");
    routeLabel.appendChild(route);
    const code_ = document.createElement("div");
    code_.className = "remote-qr-code";
    const link = document.createElement("p");
    link.className = "remote-qr-link";
    const status = document.createElement("p");
    status.className = "remote-qr-status";
    status.setAttribute("aria-live", "polite");
    status.textContent = "Preparing connection\u2026";
    const retry = document.createElement("button");
    retry.type = "button";
    retry.className = "remote-qr-close";
    retry.textContent = "Retry";
    retry.hidden = true;
    const close = document.createElement("button");
    close.type = "button";
    close.className = "remote-qr-close";
    close.textContent = "Close";
    close.addEventListener("click", closeJoinQr);
    card.append(title, how, routeLabel, code_, link, status, retry, close);
    modal.appendChild(card);
    modal.addEventListener("click", event => { if (event.target === modal) closeJoinQr(); });
    document.body.appendChild(modal);
    document.addEventListener("keydown", closeJoinQrOnEscape);
    const current = () => generation === qrGeneration && qrModalEl === modal &&
      activeRemoteRole === "display" && displayCode === code && !displayPaused;

    async function joinInfo() {
      const aborter = new AbortController();
      qrRequests.add(aborter);
      const deadline = setTimeout(() => aborter.abort(), 6000);
      try {
        const response = await fetch(`/api/remote/join-info?room=${encodeURIComponent(code)}`, {
          signal: aborter.signal, cache: "no-store",
        });
        if (!response.ok) throw new Error("Connection details unavailable");
        return await response.json();
      } finally {
        clearTimeout(deadline);
        qrRequests.delete(aborter);
      }
    }

    let options = [];
    let waitingSince = Date.now();
    function paintAddress() {
      const selected = options[Number(route.value) || 0];
      if (!selected) return;
      link.textContent = selected.url;
      code_.replaceChildren();
      if (typeof window.qrcode === "function") {
        const qr = window.qrcode(0, "M");
        qr.addData(selected.url);
        qr.make();
        code_.innerHTML = qr.createSvgTag(8, 32); // four-module quiet zone, generated entirely locally
      }
      how.textContent = selected.kind === "tailscale"
        ? "Keep Tailscale connected on both devices, then scan this code with your tablet camera."
        : "Connect both devices to the same Wi-Fi, then scan this code. If it will not open on campus or guest Wi-Fi, choose Tailscale above.";
      waitingSince = Date.now();
      status.textContent = "Waiting for your tablet to connect\u2026";
    }
    route.addEventListener("change", paintAddress);

    async function poll() {
      if (!current()) return;
      try {
        const info = await joinInfo();
        if (!current()) return;
        if (info.controllers > 0) {
          status.textContent = "Device connected \u2014 it is now in control.";
          status.classList.add("connected");
          qrPollTimer = setTimeout(() => { if (current()) closeJoinQr(); }, 1800);
          return;
        }
        if (Date.now() - waitingSince > 15000) {
          status.textContent = "Still waiting. If the scanned page will not open, try the other connection address above.";
        }
      } catch (_) {
        if (!current()) return;
        status.textContent = "Connection check interrupted. Retrying\u2026";
      }
      // Never stack requests when the server/network stops responding.
      if (current()) qrPollTimer = setTimeout(poll, 2000);
    }

    async function load() {
      clearTimeout(qrPollTimer);
      retry.hidden = true;
      status.textContent = "Preparing connection\u2026";
      try {
        const info = await joinInfo();
        if (!current()) return;
        options = info.options?.length ? info.options : info.reachable ? [{url: info.url, kind: info.kind || "current", label: "Network"}] : [];
        route.replaceChildren();
        options.forEach((option, index) => {
          const el = document.createElement("option");
          el.value = String(index);
          el.textContent = `${option.label}${index === 0 ? " (recommended)" : ""}`;
          route.appendChild(el);
        });
        routeLabel.hidden = options.length < 2;
        if (!options.length) throw new Error("No network address");
        paintAddress();
        qrPollTimer = setTimeout(poll, 2000);
      } catch (_) {
        if (!current()) return;
        how.textContent = "The laptop's connection details could not be loaded.";
        status.textContent = "Check the laptop's network connection, then retry.";
        retry.hidden = false;
      }
    }
    retry.addEventListener("click", load);
    load();
  }

  // ---------- banner (shared UI for both roles) ----------

  let bannerEl = null;
  function showBanner(html) {
    if (!bannerEl) {
      bannerEl = document.createElement("div");
      bannerEl.id = "remote-sync-banner";
      document.body.appendChild(bannerEl);
    }
    bannerEl.innerHTML = html;
    bannerEl.style.display = "flex";
  }
  function hideBanner() {
    if (bannerEl) bannerEl.style.display = "none";
  }

  // The ordinary connected-session indicator -- just "Broadcasting"/
  // "Live" in the topbar (see base.html's #remote-status), not the full
  // room-code/join-instructions text that used to sit in a persistent
  // bottom bar. That detail isn't gone, just moved into this element's
  // own title tooltip (hover on desktop, long-press on touch) so it's
  // still there to check without permanently taking up screen space.
  // Purely informational now -- no onClick -- see #remote-toggle-btn/
  // toggleRemoteBroadcast for the actual on/off control.
  function setRemoteStatus(text, { connecting = false, title = "" } = {}) {
    const el = document.getElementById("remote-status");
    if (!el) return;
    if (!text) {
      el.classList.add("hidden");
      return;
    }
    el.textContent = text;
    el.title = title;
    el.classList.remove("hidden");
    el.classList.toggle("connecting", connecting);
  }

  // #remote-status, #remote-toggle-btn, and #fullscreen-btn all live
  // INSIDE #topbar (see base.html), which is one of the mirrored dom-sync
  // regions -- so a topbar sync from the CONTROLLER overwrites the
  // display's own #remote-status TEXT, #remote-toggle-btn, AND
  // #fullscreen-btn's icon, all with the controller's OWN state -- real,
  // confirmed: the display ended up showing "Broadcasting" instead of its
  // own correct "Live" every time the controller's topbar changed.
  // Re-renders THIS tab's own real state immediately after -- called from
  // applyRemoteDomSync right after every topbar update.
  function reassertOwnRemoteStatus() {
    if (activeRemoteRole === "control") {
      renderControllerBanner(controllerCode, Boolean(controlSocket && controlSocket.readyState === WebSocket.OPEN));
    } else if (activeRemoteRole === "display") {
      renderDisplayBanner(displayCode, Boolean(displaySocket && displaySocket.readyState === WebSocket.OPEN));
    } else {
      setRemoteStatus(null);
      updateRemoteToggleButton();
    }
    updateFullscreenButton();
  }

  // Which role (if any) THIS tab is currently in -- "control" | "display"
  // | null. null means broadcasting has never been turned on this
  // session (the off-by-default starting state); it's set the first time
  // toggleRemoteBroadcast picks a role, and stays set across a pause (see
  // controllerPaused/displayPaused below), only cleared on a real
  // stopControlling/stopDisplaying.
  let activeRemoteRole = null;

  // Shared by both roles' own updateRemoteToggleButton call sites. Always
  // visible (unlike the old dropdown-driven design, which hid this until
  // a role had been picked from a separate menu) -- this single button
  // IS how broadcasting gets turned on in the first place now, so it has
  // to be reachable before activeRemoteRole is ever set.
  function updateRemoteToggleButton() {
    const btn = document.getElementById("remote-toggle-btn");
    if (!btn) return;
    const paused = !activeRemoteRole || (activeRemoteRole === "control" ? controllerPaused : displayPaused);
    // Whatever the button SAYS is the action a click takes, which is
    // always the opposite of the current state -- "Turn Broadcasting On"
    // only ever appears while broadcasting is actually off.
    btn.classList.toggle("active", !paused);
    btn.textContent = paused ? "Turn Broadcasting On" : "Turn Broadcasting Off";
    btn.title = paused
      ? (activeRemoteRole
          ? "Resume broadcasting -- reconnects to the same room, no new code needed"
          : "Start broadcasting -- show the QR code for another device to scan and control this display")
      : "Pause broadcasting -- keeps this room so turning it back on reconnects instantly";
  }

  // The one broadcasting control, replacing the old "Remote" dropdown
  // entirely -- no separate "pick Display vs. Control" step: the very
  // first click (activeRemoteRole still null) starts this display and shows
  // its QR. Scanning the link explicitly selects the controller role. Every click
  // after that pauses/resumes the SAME session (closes the socket but
  // keeps the room code, so turning it back on reconnects instantly
  // rather than starting over with a new code / new pairing).
  // The Broadcasting and Fullscreen buttons are wired here rather than with onclick="" attributes: the page's Content-Security-Policy does not run inline
  // handlers (that is what stops injected markup from running code). Listening on the document, in the capture phase, keeps both working after a
  // broadcast display replaces the top bar's markup, exactly as the old attributes did.
  document.addEventListener("click", (event) => {
    const target = event.target instanceof Element ? event.target : null;
    if (!target) return;
    if (target.closest("#remote-toggle-btn")) window.toggleRemoteBroadcast();
    else if (target.closest("#fullscreen-btn")) window.toggleFullscreen();
  }, true);

  window.toggleRemoteBroadcast = function () {
    const settingsDropdown = document.getElementById("settings-dropdown");        // the control lives in the Settings menu: close it, stay on the page
    if (settingsDropdown) settingsDropdown.classList.remove("open");
    if (!activeRemoteRole) {
      // Hosting is an explicit action, independent of touch/pen/media-query
      // capabilities. Only the scanned ?remote= link joins as a controller.
      stopControlling();
      hideBanner();
      connectAsDisplay(newDisplayRoomCode());
      try {
        showJoinQr(displayCode);
      } catch (error) {
        console.error("Could not show the connection QR code", error);
        showBanner(`<span>Broadcasting is on, but the QR code could not be drawn. Room code: <strong>${displayCode}</strong></span>` +
          `<button type="button" id="remote-sync-stop">Dismiss</button>`);
        const btn = document.getElementById("remote-sync-stop");
        if (btn) btn.addEventListener("click", hideBanner);
      }
      return;
    }
    if (activeRemoteRole === "control") {
      if (controllerPaused) {
        controllerPaused = false;
        connectAsController(controllerCode);
      } else {
        hidePointer();
        stopInputSocket();
        controllerPaused = true;
        clearTimeout(controllerReconnectTimer);
        controllerReconnectTimer = null;
        if (controlSocket) {
          controlSocket.close();
          controlSocket = null;
        }
        renderControllerBanner(controllerCode, false);
      }
    } else if (activeRemoteRole === "display") {
      if (displayPaused) {
        displayPaused = false;
        sessionStorage.removeItem(DISPLAY_PAUSED_KEY);
        connectAsDisplay(displayCode);
        showJoinQr(displayCode);
      } else {
        hidePointer();
        stopInputSocket();
        displayPaused = true;
        sessionStorage.setItem(DISPLAY_PAUSED_KEY, "1");     // survives the one realignment navigation below
        clearTimeout(displayReconnectTimer);
        displayReconnectTimer = null;
        if (displaySocket) {
          displaySocket.close();
          displaySocket = null;
        }
        renderDisplayBanner(displayCode, false);
        alignDisplayWithMirroredView();
      }
    }
  };

  // ---------- controller (tablet) role ----------

  let controlSocket = null;
  let controllerCode = null;
  // true only when the user explicitly paused via #remote-toggle-btn --
  // distinguishes "intentionally off, don't auto-reconnect" from "the
  // socket just dropped, reconnect ASAP" in the close/error handlers
  // below.
  let controllerPaused = false;
  let controllerReconnectTimer = null;
  let controllerReconnectDelay = RECONNECT_DELAY_START_MS;

  // map_app.js's own window.remoteSyncLogicalPath, when present, overrides
  // the real address bar for exactly one case: the plain national US map
  // with nothing drilled into yet deliberately never rewrites the real,
  // bookmarkable URL on a plain World -> US click (so an ordinary browser
  // refresh there correctly lands back on the world map, not the national
  // map -- see enterUnitedStatesFromWorld's own comment for the bug this
  // fixes), which would otherwise leave this mirrored display stuck on
  // the world map after the controller clicks into the US, same real gap
  // this override function's own docstring on the other side describes.
  // Every other view already keeps the real address bar accurate on its
  // own, so the override function returns null there and this just falls
  // back to the real URL as before.
  function currentPath() {
    if (typeof window.remoteSyncLogicalPath === "function") {
      const override = window.remoteSyncLogicalPath();
      if (override) return override;
    }
    return window.location.pathname + window.location.search;
  }

  let lastSentPath = null;
  let lastSentAt = null;
  function broadcastCurrentPath() {
    const path = currentPath();
    if (controlSocket && controlSocket.readyState === WebSocket.OPEN) {
      controlSocket.send(JSON.stringify({ type: "navigate", path }));
      lastSentPath = path;
      lastSentAt = new Date();
      // Re-render so "last sent" is visible on the controller's OWN screen
      // immediately -- confirms the send actually happened without having
      // to go check the display device at all.
      if (controllerCode) renderControllerBanner(controllerCode, true);
    } else if (controllerCode) {
      // The socket exists but isn't open (still connecting, or silently
      // dropped) -- surfaced directly rather than the navigation just
      // quietly going nowhere with no visible sign anything was wrong.
      renderControllerBanner(controllerCode, false);
    }
  }

  // Exposed for map_app.js's own enterUnitedStatesFromWorld -- a no-op
  // (safe to call even while not broadcasting at all, or on a page with
  // no controller connected yet) that asks for the current logical path
  // (see currentPath's own remoteSyncLogicalPath override above) to be
  // sent right now, the same way every real pushState/replaceState call
  // below already triggers this as a side effect.
  window.broadcastRemoteSyncPath = broadcastCurrentPath;
  // True on a screen that is showing a controller's copy of the page: scripts that write into mirrored panels leave them alone there.
  window.remoteSyncIsDisplay = () => activeRemoteRole === "display" && !displayPaused;

  // Every navigation in this whole app goes through history.pushState/
  // replaceState (see map_app.js's own many pushState call sites) -- wrapped
  // ONCE here rather than touching every individual call site, so this stays
  // a self-contained add-on file instead of a change scattered across the
  // rest of the app.
  let historyWrapped = false;
  function wrapHistoryOnce() {
    if (historyWrapped) return;
    historyWrapped = true;
    const realPushState = history.pushState.bind(history);
    const realReplaceState = history.replaceState.bind(history);
    history.pushState = function (...args) {
      realPushState(...args);
      broadcastCurrentPath();
    };
    history.replaceState = function (...args) {
      realReplaceState(...args);
      broadcastCurrentPath();
    };
    // Browser back/forward on the controller itself doesn't go through
    // pushState/replaceState at all -- catch it separately.
    window.addEventListener("popstate", broadcastCurrentPath);
  }

  // ---------- DOM region mirroring (real-time, not page-reload-based) ----------
  //
  // Covers everything the navigate-and-reload mechanism above doesn't:
  // which candidates/results/polling numbers are showing, which country's
  // own drill-down detail panel is open, a "no race here" toast, an
  // election-type/shade-by toggle's own active state, a multiselect
  // county summary, the topbar's own state name/office label/badges, AND
  // the real map itself -- every fill/transform/class D3 sets via
  // .attr() on the SVG -- mirrored generically via a MutationObserver
  // rather than hand-wiring each individual interaction one at a time.
  //
  // Mirrored as several INDEPENDENT regions, not one combined #app-layout
  // snapshot. #app-layout has exactly three direct children (per its own
  // template): #race-selector, #map, #county-panel -- and none of THEM
  // ever has its own class list toggled after the initial render (only
  // #app-layout's own class list is -- ~500 real appLayout.classList
  // calls throughout map_app.js: .state-mode, .margin-map-mode,
  // .sidebar-left-collapsed, .country-mode, .peru-mode, ...). So
  // #app-layout's class list is synced on its own, as a plain string
  // (appLayoutClass on the dom-sync message), while each of its three
  // children -- plus #topbar/#country-results-panel/#banner -- is
  // mirrored as independent, separately-cached plain innerHTML. This is
  // about RESPONSE TIME, not just correctness: #map's own innerHTML (the
  // whole SVG, every state/county path in it) is by far the largest of
  // these regions -- an earlier single-outerHTML-of-#app-layout design
  // re-serialized, re-sent, AND forced the display to re-parse the ENTIRE
  // map on every unrelated change anywhere in #app-layout (a sidebar
  // toggle, a topbar label change), even when the map itself hadn't
  // changed at all -- confirmed at ~650KB per send regardless of which
  // region actually changed. Splitting these apart lets
  // broadcastDomSync's own unchanged-region cache (below) skip #map
  // specifically whenever a change doesn't actually touch it, which is
  // most of them.
  //
  // Real, confirmed gap this whole section closes (2026-09-19):
  // #app-layout's own class list is what most of this app's own CSS keys
  // its "which sidebar/panel is even visible right now" rules on.
  // Mirroring only the three children's own innerHTML with no class sync
  // at all (an even earlier version of this file) left the display
  // showing its OWN stale mode's sidebars regardless of what the
  // controller was actually doing -- correct content, wrong visibility,
  // which looked exactly like "the sidebars are missing."
  //
  // The real, accepted tradeoff of mirroring #map's own innerHTML this
  // way: map_app.js's own cached D3 selections INTO it
  // (svg/nationalLayer/countyLayer/..., all captured ONCE at page load)
  // go stale the instant a snapshot replaces #map's children -- a STALE
  // D3 selection doesn't throw or break anything (D3's own
  // .attr()/.data() calls against a detached node are simply invisible,
  // not an error), so the practical effect is limited to: if this exact
  // display's own code independently tries to redraw the map (this same
  // client's own live /ws/live race_update, a real but occasional
  // trigger, not the normal path), that ONE redraw is invisible until the
  // controller's own next MutationObserver tick re-syncs it moments later
  // (the controller gets that same live update on its own, real, un-stale
  // page, which its own observer then relays here) -- a brief,
  // self-healing gap, never a crash or a permanently broken mirror.
  // #map ITSELF, unlike its children, is never destroyed by this design
  // (only its innerHTML is replaced) -- map_app.js's own `mapEl` const
  // and the ResizeObserver watching it (see dims()'s and
  // resizePenCanvas's own comments in map_app.js) both stay valid across
  // every sync, which an earlier outerHTML-of-#app-layout design broke
  // permanently on the first swap.
  const APP_LAYOUT_REGION_ID = "app-layout";
  const MAP_REGION_ID = "map";
  const INNER_HTML_REGION_IDS = ["topbar", "country-results-panel", "banner", "race-selector", MAP_REGION_ID, "county-panel"];
  const MIRROR_REGION_IDS = [...INNER_HTML_REGION_IDS, APP_LAYOUT_REGION_ID];

  // Small panels publish within one frame. Structural map replacements still
  // settle briefly; animation attributes use a separate, tiny frame channel.
  // Never serialize the entire map for each frame of a pan or shading change.
  const DOM_SYNC_DEBOUNCE_MS = 16;
  let domObserver = null;
  let domSyncDebounceTimer = null, mapSyncDebounceTimer = null;
  let mapRevision = 0, sentMapRevision = null, receivedMapRevision = null;
  let mapNodeIds = new WeakMap(), receivedMapNodes = new Map();
  let widgetTransformOrigin = '';
  let emptyMapLayers = new WeakSet();
  const MAP_UI_NODE_IDS = new Set(['map-widget-layer','us-senate-balance-bar','us-house-balance-bar',
    'back-to-world-btn','national-legend-panel','zoom-control','pen-clear-btn','country-key-panel','margin-legend-panel','population3d']);
  const pendingMapAttributes = new Map();
  let mapAttributeTimer = null;
  const MAP_NUMERIC_ATTRS = new Set(["opacity", "fill-opacity", "stroke-opacity", "stroke-width", "width", "height"]);
  function safeMapAttribute(name, value) {
    if (!["transform", "fill", "stroke", "class", "display", "viewBox", "data-camera", ...MAP_NUMERIC_ATTRS].includes(name)) return false;
    if (value === null) return true;
    if (typeof value !== "string" || value.length > 400) return false;
    if (name === 'class') return /^[A-Za-z0-9_ -]*$/.test(value);
    if (name === 'display') return /^(none|block|inline|inline-block|flex|grid)$/.test(value);
    if (name === 'viewBox') return /^[-+0-9.eE]+(?:[ ,]+[-+0-9.eE]+){3}$/.test(value);
    if (name === 'data-camera') return /^[-+0-9.eE]+(?:,[-+0-9.eE]+){4}$/.test(value);   // the 3D map's viewpoint (population_3d.js)
    if (MAP_NUMERIC_ATTRS.has(name)) return /^[-+0-9.eE]+$/.test(value);
    if (name === "transform") return value === "" || /^(?:(?:matrix|translate|scale|rotate|skewX|skewY)\([-+0-9., eE]+\)\s*)+$/.test(value);
    return /^(?:#[0-9a-fA-F]{3,8}|none|transparent|currentColor|(?:rgb|rgba|hsl|hsla)\([-+0-9.,%\s]+\))$/.test(value);
  }
  function scheduleMapAttributes() {
    if (mapAttributeTimer !== null) return;
    mapAttributeTimer = setTimeout(() => {
      mapAttributeTimer = null;
      if (!pendingMapAttributes.size || !sentMapRevision || controlSocket?.readyState !== WebSocket.OPEN) return;
      // Keep the latest position, not a backlog of obsolete animation frames.
      if (controlSocket.bufferedAmount > 128000) { scheduleMapAttributes(); return; }
      const updates = [];
      for (const [el, attrs] of pendingMapAttributes) {
        pendingMapAttributes.delete(el);
        const node = mapNodeIds.get(el);
        if (node !== undefined && el.isConnected) updates.push({node, attrs});
        if (updates.length === 5000) break;
      }
      if (updates.length) controlSocket.send(JSON.stringify({type:"map-attrs", revision:sentMapRevision, updates}));
      if (pendingMapAttributes.size) scheduleMapAttributes();
    }, 16);
  }
  function applyMapAttributes(msg) {
    if (msg.revision !== receivedMapRevision || !Array.isArray(msg.updates) || msg.updates.length > 5000) return;
    for (const update of msg.updates) {
      if (!Number.isInteger(update.node) || !update.attrs || typeof update.attrs !== "object") continue;
      const el = receivedMapNodes.get(update.node);
      if (!el?.isConnected) continue;
      for (const [name,value] of Object.entries(update.attrs)) {
        if (!safeMapAttribute(name,value)) continue;
        if (el instanceof HTMLElement && name === 'transform') el.style.transform = value || '';
        else if (name === 'display') el.style.display = value || '';
        else if (value === null) el.removeAttribute(name); else el.setAttribute(name,value);
      }
    }
  }
  const dirtyRegionIds = new Set();
  function markRegionDirty(node) {
    const el = node && node.nodeType === 1 ? node : node && node.parentElement;
    if (!el) return;
    for (const id of INNER_HTML_REGION_IDS) {
      const root = document.getElementById(id);
      if (root && (root === el || root.contains(el))) {
        dirtyRegionIds.add(id);
        return;
      }
    }
  }
  function wrapDomMirrorOnce() {
    if (domObserver) return;
    const regions = MIRROR_REGION_IDS.map((id) => document.getElementById(id)).filter(Boolean);
    if (!regions.length) return;
    domObserver = new MutationObserver((records) => {
      if (controlSocket?.readyState !== WebSocket.OPEN) return;
      // Which region each mutation belongs to is recorded here so a change confined to the top bar never clones and serializes the (multi-megabyte) map.
      let meaningful=false, structuralMap=false;
      for (const rec of records) {
        const target=rec.target.nodeType === 1 ? rec.target : rec.target.parentElement;
        // D3 routinely reapplies unchanged paths/classes during live refreshes.
        // Such mutations need neither an attribute message nor an SVG clone.
        if (rec.type === 'attributes' && rec.oldValue === target?.getAttribute(rec.attributeName)) continue;
        if (target?.closest("#pen-cursor-dot,#pen-canvas,.population3d-canvas,.subdivision-ghost")) continue;
        // The fading copy of the old units stays on this screen: sending it would double the map, and each screen makes its own.
        if (rec.type === "childList" && [...rec.addedNodes, ...rec.removedNodes].every(n => n.classList?.contains("subdivision-ghost"))) continue;
        if (rec.type === "characterData" && rec.target.parentElement?.hasAttribute("data-edn-count")) continue;
        const map = document.getElementById(MAP_REGION_ID);
        const inMap = map && (target === map || map.contains(target));
        if (inMap && target instanceof SVGElement && emptyMapLayers.has(target)
            && !target.childElementCount && rec.type === 'attributes' && rec.attributeName === 'style'
            && Array.from(target.style).every(name=>name==='display')) {
          const display=target.style.display || null;
          if (safeMapAttribute('display',display)) {
            const attrs=pendingMapAttributes.get(target)||{};attrs.display=display;
            pendingMapAttributes.set(target,attrs);scheduleMapAttributes();continue;
          }
        }
        if (inMap && target instanceof HTMLElement && mapNodeIds.has(target) && rec.type === 'attributes') {
          const name = rec.attributeName === 'class' ? 'class' : rec.attributeName === 'data-camera' ? 'data-camera'
            : rec.attributeName === 'style' && Array.from(target.style).every(n=>n==='display') ? 'display' : null;
          const value = name === 'display' ? target.style.display || null : name && target.getAttribute(name);
          if (name && safeMapAttribute(name,value)) {
            const attrs=pendingMapAttributes.get(target)||{};attrs[name]=value;
            pendingMapAttributes.set(target,attrs);scheduleMapAttributes();continue;
          }
        }
        // Moving the small widget overlay must not retransmit a megabyte
        // of unchanged national polygons while a state is opening.
        if (inMap && rec.type === 'attributes' && rec.attributeName === 'style'
            && target.id === 'map-widget-layer' && mapNodeIds.has(target)
            && target.style.transformOrigin === widgetTransformOrigin
            && Array.from(target.style).every(name=>['transform','transform-origin'].includes(name))) {
          let matrix;
          try { matrix = new DOMMatrixReadOnly(target.style.transform || undefined).toString(); } catch (_) {}
          if (matrix && safeMapAttribute('transform',matrix)) {
            pendingMapAttributes.set(target,{transform:matrix});
            scheduleMapAttributes();
            continue;
          }
        }
        if (inMap && rec.type === "attributes" && rec.attributeName !== 'display' && target instanceof SVGElement && mapNodeIds.has(target)) {
          const value = target.getAttribute(rec.attributeName);
          if (safeMapAttribute(rec.attributeName,value)) {
            const attrs = pendingMapAttributes.get(target) || {};
            attrs[rec.attributeName] = value;
            pendingMapAttributes.set(target,attrs);
            scheduleMapAttributes();
            continue;
          }
        }
        if (inMap) structuralMap = true; else meaningful = true;
        markRegionDirty(rec.target);
      }
      if (meaningful && domSyncDebounceTimer === null) domSyncDebounceTimer=setTimeout(() => {
        domSyncDebounceTimer=null;
        broadcastDomSync(false,false);
      },16);
      if (structuralMap && mapSyncDebounceTimer === null) {
        // Bound the wait from the first change. A continuous redraw must
        // not postpone delivery until the map has been quiet for 80 ms.
        mapSyncDebounceTimer=setTimeout(() => {mapSyncDebounceTimer=null;broadcastDomSync();},DOM_SYNC_DEBOUNCE_MS);
      }
    });
    for (const el of regions) {
      domObserver.observe(el, { childList: true, subtree: true, attributes: true, attributeOldValue: true, characterData: true });
    }
  }

  // A clone, never the live #map itself -- stripping the pen canvas/
  // cursor dot out of a detached copy leaves the controller's own
  // on-screen map completely undisturbed while still producing a
  // snapshot string that never mentions either (so applyMapSnapshot on
  // the receiving end has nothing of theirs to accidentally overwrite).
  function mapSnapshotHtml(mapEl) {
    widgetTransformOrigin = mapEl.querySelector('#map-widget-layer')?.style.transformOrigin || '';
    mapNodeIds=new WeakMap();
    emptyMapLayers=new WeakSet();
    pendingMapAttributes.clear();
    // Retain definitions referenced by <use>, even under a hidden group.
    const referenced = new Set(Array.from(mapEl.querySelectorAll('use'))
      .map(el => el.getAttribute('href') || el.getAttribute('xlink:href'))
      .filter(href => href?.startsWith('#')).map(href => href.slice(1)));
    const needed = new Set();
    for (const id of referenced) {
      let el = document.getElementById(id);
      if (!el || !mapEl.contains(el)) continue;
      while (el && el !== mapEl) { needed.add(el); el = el.parentElement; }
    }
    let index = 0;
    function copyNode(el, definition = false) {
      if (el.nodeType !== Node.ELEMENT_NODE) return el.cloneNode(true);
      if (el.id === 'pen-canvas' || el.id === 'pen-cursor-dot' || el.classList.contains('population3d-canvas')) return null;   // each screen draws its own canvases
      if (el.classList.contains('subdivision-ghost')) return null;
      const clone = el.cloneNode(false);
      if (el instanceof SVGElement || MAP_UI_NODE_IDS.has(el.id)) {
        if (index <= 50000) {
          mapNodeIds.set(el,index);
          clone.setAttribute('data-remote-node',String(index++));
        }
        if (el instanceof SVGElement && el.localName === 'g' && !el.childElementCount) emptyMapLayers.add(el);
      }
      definition ||= ['defs','symbol','clipPath','mask','pattern','marker'].includes(el.localName);
      // Skip hidden geometry BEFORE cloning it. Previously a warmed-up
      // browser cloned and indexed all other countries, then discarded them.
      if (el instanceof SVGElement && el.localName === 'g' && !definition && !needed.has(el)
          && (el.style.display === 'none' || el.getAttribute('display') === 'none')) return clone;
      for (const child of el.childNodes) {
        const copy = copyNode(child,definition);
        if (copy) clone.appendChild(copy);
      }
      return clone;
    }
    const clone = copyNode(mapEl);
    if (window.ElectionNightDisplay) window.ElectionNightDisplay.canonicalize(clone);
    return clone.innerHTML;
  }

  // Region -> last HTML string actually SENT (not just computed) for it,
  // plus the same for #app-layout's own class string -- the
  // MutationObserver above fires on ANY change anywhere in ANY region, so
  // without this a single topbar text update was re-serializing,
  // re-sending, and forcing the display to re-parse the (huge) untouched
  // map on every unrelated change -- real, wasted latency, worse the
  // larger/slower the network hop between the two devices (e.g. Tailscale
  // relaying through a DERP server rather than a direct LAN hop). `force`
  // (broadcastFullSync's own use, for a (re)joining display) bypasses
  // this and resends everything regardless, since a display that just
  // joined has never seen ANY of it yet no matter what this cache thinks
  // changed since the controller's own last routine sync.
  let lastSentRegionHtml = {};
  let lastSentAppLayoutClass;
  let lastSentRecipe;

  function broadcastDomSync(force = false, includeMap = true) {
    if (!(controlSocket && controlSocket.readyState === WebSocket.OPEN)) return;
    // Some map transitions change the logical view without pushState (e.g.
    // returning to the world). Send its identity before the matching DOM so
    // the input lane can attach hover/scroll to the correct view.
    if (lastSentPath !== currentPath()) broadcastCurrentPath();
    const regions = {};
    const dirty = new Set(dirtyRegionIds);
    for (const id of INNER_HTML_REGION_IDS) {
      if (id === MAP_REGION_ID && !includeMap) continue;
      if (!force && !dirty.has(id)) continue;          // untouched since the last send: not cloned, not serialized, not compared
      if (!force && id === MAP_REGION_ID && controlSocket.bufferedAmount > 128000) {
        if (mapSyncDebounceTimer === null) mapSyncDebounceTimer=setTimeout(() => {
          mapSyncDebounceTimer=null;broadcastDomSync();
        },DOM_SYNC_DEBOUNCE_MS);
        continue;  // leave dirty: send the latest map after the previous one drains
      }
      const el = document.getElementById(id);
      if (!el) continue;
      dirtyRegionIds.delete(id);
      const html = id === MAP_REGION_ID ? mapSnapshotHtml(el) : window.LiveResultMotion ? window.LiveResultMotion.canonicalHtml(el) : el.innerHTML;   // settled figures, no transient change labels
      if (force || lastSentRegionHtml[id] !== html) {
        if (id === MAP_REGION_ID) sentMapRevision=String(++mapRevision);
        regions[id] = html;
        lastSentRegionHtml[id] = html;
      }
    }
    const payload = { type: "dom-sync", regions };
    if (regions.map !== undefined) payload.mapRevision=sentMapRevision;
    const layoutEl = document.getElementById(APP_LAYOUT_REGION_ID);
    if (layoutEl) {
      const cls = layoutEl.className;
      if (force || lastSentAppLayoutClass !== cls) {
        payload.appLayoutClass = cls;
        lastSentAppLayoutClass = cls;
      }
    }
    const recipe = typeof window.remoteSyncRecipe === "function" ? window.remoteSyncRecipe() || "" : "";
    if (force || lastSentRecipe !== recipe) {
      payload.recipe = recipe;                       // how a display can rebuild this view in its own document ("" = no recipe)
      lastSentRecipe = recipe;
    }
    if (!force && Object.keys(regions).length === 0 && payload.appLayoutClass === undefined && payload.recipe === undefined) return;
    controlSocket.send(JSON.stringify(payload));
  }

  // Detach-before/reattach-after, same reasoning as the old outerHTML
  // design's own comment used to explain -- #map's OWN identity now
  // survives every sync untouched (see this section's own top comment),
  // but a plain innerHTML assignment still destroys every EXISTING CHILD
  // unconditionally, canvas/cursor dot included, even though neither is
  // ever mentioned in the snapshot string to begin with.
  function patchMirroredSvg(current, incoming) {
    // Only a previously mirrored SVG can be reused: the original display
    // document is retained separately for Pause and must never be modified.
    if (!receivedMapRevision || !current || !incoming) return false;
    const nodes=root=>{
      const found=[root],walk=document.createTreeWalker(root,NodeFilter.SHOW_ALL);
      while(walk.nextNode())found.push(walk.currentNode);
      return found;
    };
    const previous=nodes(current),next=nodes(incoming);
    if(previous.length!==next.length) return false;
    for(let i=0;i<previous.length;i++){
      const a=previous[i],b=next[i];
      if(a.nodeType!==b.nodeType || a.nodeName!==b.nodeName || a.namespaceURI!==b.namespaceURI
          || a.childNodes.length!==b.childNodes.length) return false;
    }
    for(let i=0;i<previous.length;i++){
      const a=previous[i],b=next[i];
      if(a.nodeType===Node.ELEMENT_NODE){
        for(const attr of Array.from(a.attributes))
          if(!b.hasAttributeNS(attr.namespaceURI,attr.localName))a.removeAttributeNS(attr.namespaceURI,attr.localName);
        for(const attr of b.attributes)
          if(a.getAttributeNS(attr.namespaceURI,attr.localName)!==attr.value)
            a.setAttributeNS(attr.namespaceURI,attr.name,attr.value);
      } else if(a.nodeValue!==b.nodeValue) a.nodeValue=b.nodeValue;
    }
    return true;
  }
  // County <-> Municipality on the controller (the county layer's data-swap changed): the units this screen was showing fade away over the new ones.
  // A copy still fading is taken out while the snapshot is applied (patching needs the sent nodes only) and put back where it had got to.
  function holdSubdivisionGhost(mapEl, fragment) {
    let ghost = mapEl.querySelector('g.subdivision-ghost');
    ghost?.remove();
    const layer = mapEl.querySelector('g.county-layer'), swap = fragment.querySelector('g.county-layer')?.getAttribute('data-swap');
    if (receivedMapRevision && layer?.childElementCount && swap && swap !== layer.getAttribute('data-swap') && typeof subdivisionGhost === 'function'
        && !fragment.querySelector('#population3d') && !window.matchMedia('(prefers-reduced-motion: reduce)').matches) {
      ghost = subdivisionGhost(layer);
      const made = ghost;
      made.dataset.born = String(performance.now());
      setTimeout(() => made.parentNode?.removeChild(made), 900);
    }
    return () => {
      const age = ghost && performance.now() - Number(ghost.dataset.born);
      if (!ghost || age >= 600) return;
      ghost.style.animationDelay = `-${Math.round(age)}ms`;
      mapEl.querySelector('g.county-layer')?.after(ghost);
    };
  }
  function applyMapSnapshot(mapEl, fragment) {
    const putGhostBack = holdSubdivisionGhost(mapEl, fragment);
    const canvas = document.getElementById("pen-canvas");
    const cursor = document.getElementById("pen-cursor-dot");
    const current=mapEl.querySelector('svg.app-svg'),incoming=fragment.querySelector('svg.app-svg');
    if(current?.parentNode===mapEl && incoming?.parentNode===fragment && patchMirroredSvg(current,incoming)){
      // Keep the SVG connected so its unchanged paths retain their parsed
      // geometry. Replace other mirrored map UI as before; keep local ink.
      for(const node of Array.from(mapEl.childNodes))
        if(node!==current && node!==canvas && node!==cursor)node.remove();
      let before=true;
      for(const node of Array.from(fragment.childNodes)){
        if(node===incoming){before=false;continue;}
        if(before)mapEl.insertBefore(node,current);else mapEl.appendChild(node);
      }
    } else {
      if(canvas)canvas.remove();if(cursor)cursor.remove();
      mapEl.replaceChildren(fragment);
    }
    if (canvas) mapEl.appendChild(canvas);
    if (cursor) mapEl.appendChild(cursor);
    putGhostBack();
  }

  // Applied on the DISPLAY side only (see connectAsDisplay's own message
  // listener). Event listeners on whatever WAS inside a mirrored region
  // are lost on every plain innerHTML replace -- fine, since the display
  // isn't meant to be independently clicked on once it's following a
  // remote session.
  function applyRemoteDomSync(msg) {
    if (!msg) return;
    if (typeof msg.appLayoutClass === "string") {
      const layoutEl = document.getElementById(APP_LAYOUT_REGION_ID);
      if (layoutEl) layoutEl.className = msg.appLayoutClass;
    }
    const regions = msg.regions;
    if (!regions) return;
    if (window.LiveResultMotion) window.LiveResultMotion.navigated();   // a mirrored snapshot is drawn as-is, never counted up from whatever this display showed before
    // Fail closed: without the sanitizer nothing received is inserted into this page.
    if (!(window.RemoteSanitize && window.RemoteSanitize.sanitizeMirroredHtml)) return;
    for (const [id, rawHtml] of Object.entries(regions)) {
      if (typeof rawHtml !== "string") continue;
      const el = document.getElementById(id);
      if (!el || !INNER_HTML_REGION_IDS.includes(id)) continue;
      rememberOriginalRegion(el);
      if (id === MAP_REGION_ID) {
        let fragment;
        if(window.RemoteSanitize.sanitizeMirroredFragment)fragment=window.RemoteSanitize.sanitizeMirroredFragment(rawHtml);
        else {const template=document.createElement('template');template.innerHTML=window.RemoteSanitize.sanitizeMirroredHtml(rawHtml);fragment=template.content;}
        applyMapSnapshot(el, fragment);
        receivedMapRevision=typeof msg.mapRevision === "string" ? msg.mapRevision : null;
        receivedMapNodes=new Map(Array.from(el.querySelectorAll("[data-remote-node]")).filter(n=>n instanceof SVGElement || MAP_UI_NODE_IDS.has(n.id))
          .map(n=>[Number(n.getAttribute("data-remote-node")),n]));
      }
      else {
        // Settings/calendar/fullscreen/assistant belong to this device.
        // Keep their original nodes and listeners while the election title
        // and navigation are mirrored. Replacing them made Settings inert.
        const localControls=id==='topbar' ? el.querySelector('.remote-group') : null;
        el.innerHTML = window.RemoteSanitize.sanitizeMirroredHtml(rawHtml);
        if(localControls){const mirrored=el.querySelector('.remote-group');
          if(mirrored)mirrored.replaceWith(localControls);else el.appendChild(localControls);}
      }
    }
    // See reassertOwnRemoteStatus's own comment: #topbar's mirror just
    // overwrote this display's own status badge/toggle button with the
    // CONTROLLER's own per-device state -- correct it back immediately
    // rather than leaving the wrong one showing.
    if (regions.topbar !== undefined) reassertOwnRemoteStatus();
    scrollResizeObserver?.disconnect();
    observedScrollTargets = new WeakSet();
    restoreRemoteScroll();
    restoreRemoteHover();
  }

  // Pointer/scroll state is independent of HTML and ink. Targets are bounded
  // element paths inside known regions, never selectors or executable actions.
  const remotePointer = document.createElement('div');
  remotePointer.id = 'remote-pointer';
  remotePointer.hidden = true;
  remotePointer.setAttribute('aria-hidden', 'true');
  document.body.appendChild(remotePointer);
  const interactionRoots = new Set([...INNER_HTML_REGION_IDS, 'page']);
  // A display's app variables describe its old local view after DOM mirroring;
  // navigation messages keep its address bar current. Never scope interactions
  // using those stale map globals (including during a reconnect/bootstrap).
  const interactionPage = () => activeRemoteRole === 'display'
    ? location.pathname + location.search : currentPath();
  const interactionFraction = n => Math.max(0, Math.min(1, n));
  let pointerTimer = null, pointerExpiry = null, localPointer = {visible:false}, receivedPointer = null;
  let scrollTimer = null, scrollPage = '', receivedScrollPage = '';
  const pendingScroll = new Map(), receivedScroll = new Map();
  let observedScrollTargets = new WeakSet();
  const scrollResizeObserver = typeof ResizeObserver === 'function' ? new ResizeObserver(() => restoreRemoteScroll()) : null;
  let inputSocket = null, inputRoom = null, inputRole = null, inputReconnect = null;
  function inputActive(room, role) {
    return role === 'control' ? controllerCode === room && activeRemoteRole === role && !controllerPaused
      : displayCode === room && activeRemoteRole === role && !displayPaused;
  }
  function stopInputSocket() {
    clearTimeout(inputReconnect); inputReconnect = null;
    const socket = inputSocket;
    if (inputRole === 'control' && socket?.readyState === WebSocket.OPEN)
      socket.send(JSON.stringify({type:'hover-sync',source:inputPeerId,seq:++hoverSequence,visible:false}));
    inputSocket = null; inputRoom = null; inputRole = null;
    if (socket) socket.close();
    hideRemoteHover();
  }
  function connectInputSocket(room, role) {
    if (inputRoom === room && inputRole === role && inputSocket && inputSocket.readyState < WebSocket.CLOSING) return;
    stopInputSocket();
    inputRoom = room; inputRole = role;
    const socket = newRoomSocket(room, role, 'input');
    inputSocket = socket;
    const heartbeat = wireHeartbeat(socket, () => { if (inputSocket === socket) socket.close(); });
    socket.addEventListener('open', () => {
      if (inputSocket !== socket) return;
      publishPointer();
      if (role === 'control') { queueHover(true); broadcastScrollState(); }
      else socket.send(JSON.stringify({type:'request-hover'}));
    });
    socket.addEventListener('message', event => {
      if (inputSocket !== socket || !inputActive(room, role)) return;
      let message; try { message = JSON.parse(event.data); } catch (_) { return; }
      if (message?.type === 'pong') { heartbeat.onPong(); return; }
      if (message?.type === 'pointer-sync') applyPointer(message);
      if (message?.type === 'tool-cursor') applyToolCursor(message);
      if (role === 'display' && message?.type === 'scroll-sync') applyScroll(message);
      if (role === 'display' && message?.type === 'hover-sync') applyHover(message);
      if (role === 'control' && message?.type === 'request-hover') queueHover(true);
    });
    socket.addEventListener('close', () => {
      heartbeat.stop();
      if (inputSocket !== socket || !inputActive(room, role)) return;
      inputSocket = null;
      inputReconnect = setTimeout(() => {
        inputReconnect = null;
        if (inputActive(room, role)) connectInputSocket(room, role);
      },500);
    });
  }
  function interactionSocket() {
    if (inputSocket?.readyState === WebSocket.OPEN && inputActive(inputRoom, inputRole)) return inputSocket;
    return activeRemoteRole === 'control' && !controllerPaused ? controlSocket
      : activeRemoteRole === 'display' && !displayPaused ? displaySocket : null;
  }
  function interactionChildren(node) {
    // The snapshot omits these two local-only children and the receiver
    // reattaches its own at the end. They must not shift SVG target paths.
    return node.id !== MAP_REGION_ID ? node.children : Array.from(node.children)
      .filter(el => !['pen-canvas','pen-cursor-dot'].includes(el.id));
  }
  function interactionTarget(el, mapPoint = true) {
    if (!(el instanceof Element)) return null;
    const root = INNER_HTML_REGION_IDS.map(id => document.getElementById(id)).find(node => node && (node === el || node.contains(el))) || document.body;
    // Map coordinates remain screen-relative, just like the pen tools.
    if (mapPoint && root.id === MAP_REGION_ID) return {root:MAP_REGION_ID,id:'',path:[]};
    const anchor = el.closest('[id]');
    const base = anchor && root.contains(anchor) && /^[A-Za-z0-9_:.-]{1,128}$/.test(anchor.id) ? anchor : root;
    const path = [];
    for (let node = el; node !== base; node = node.parentElement) {
      if (!node?.parentElement || path.length >= 32) return null;
      const index = Array.prototype.indexOf.call(interactionChildren(node.parentElement),node);
      if (index < 0 || index > 10000) return null;
      path.unshift(index);
    }
    return {root:root === document.body ? 'page' : root.id,id:base === root ? '' : base.id,path};
  }
  function validInteractionTarget(target) {
    if (!target || !interactionRoots.has(target.root) || typeof target.id !== 'string'
      || !/^[A-Za-z0-9_:.-]{0,128}$/.test(target.id) || !Array.isArray(target.path) || target.path.length > 32) return false;
    return target.path.every(index => Number.isInteger(index) && index >= 0 && index <= 10000);
  }
  function resolveInteractionTarget(target) {
    if (!validInteractionTarget(target)) return null;
    const root = target.root === 'page' ? document.body : document.getElementById(target.root);
    let el = target.id ? document.getElementById(target.id) : root;
    if (!root || !el || !(root === el || root.contains(el))) return null;
    for (const index of target.path) {
      if (!Number.isInteger(index) || index < 0 || index > 10000) return null;
      el = interactionChildren(el)[index];
      if (!el) return null;
    }
    return el;
  }
  function positionPointer(message) {
    const target = resolveInteractionTarget(message.target);
    const rect = target?.getBoundingClientRect();
    if (!rect || !rect.width || !rect.height) { remotePointer.hidden = true; return; }
    const x = rect.left + message.x * rect.width, y = rect.top + message.y * rect.height;
    remotePointer.hidden = x < 0 || y < 0 || x > innerWidth || y > innerHeight;
    remotePointer.style.transform = `translate3d(${x}px,${y}px,0)`;
  }
  function applyPointer(message) {
    clearTimeout(pointerExpiry);
    receivedPointer = null;
    remotePointer.hidden = true;
    if (!message.visible) { remotePointer.hidden = true; return; }
    if (message.page !== interactionPage() || ![message.x,message.y].every(n => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 1)) return;
    receivedPointer = message;
    positionPointer(message);
    pointerExpiry = setTimeout(() => { receivedPointer = null; remotePointer.hidden = true; },1600);
  }
  function publishPointer() {
    pointerTimer = null;
    const socket = interactionSocket();
    if (socket?.readyState === WebSocket.OPEN && socket.bufferedAmount < 128000)
      socket.send(JSON.stringify({type:'pointer-sync',...localPointer}));
  }
  function hidePointer() {
    clearTimeout(pointerTimer); pointerTimer = null;
    if (localPointer.visible) { localPointer = {visible:false}; publishPointer(); }
    clearTimeout(pointerExpiry); receivedPointer = null; remotePointer.hidden = true;
  }
  document.addEventListener('pointermove', event => {
    if (!interactionSocket() || !['pen','mouse'].includes(event.pointerType)) return;
    const target = event.target instanceof Element ? event.target : null;
    const overMap = target?.closest('#map');
    const toolActive = overMap && ['pen','eraser','laser'].some(name => document.getElementById(`${name}-tool-btn`)?.classList.contains('active'));
    if (!target || toolActive) { hidePointer(); return; }
    const descriptor = interactionTarget(target), el = descriptor && resolveInteractionTarget(descriptor);
    const rect = el?.getBoundingClientRect();
    if (!rect?.width || !rect.height) return;
    localPointer = {visible:true,page:interactionPage(),target:descriptor,
      x:interactionFraction((event.clientX-rect.left)/rect.width),y:interactionFraction((event.clientY-rect.top)/rect.height)};
    clearTimeout(pointerExpiry); receivedPointer = null;
    // A mouse already has a native cursor; an S Pen gets the same arrow.
    if (event.pointerType === 'pen') positionPointer(localPointer); else remotePointer.hidden = true;
    if (pointerTimer === null) pointerTimer = setTimeout(publishPointer,16);
  },{capture:true,passive:true});
  document.addEventListener('pointerout', event => { if (!event.relatedTarget) hidePointer(); },{passive:true});
  document.addEventListener('pointercancel', hidePointer,{passive:true});
  window.addEventListener('blur',hidePointer);
  document.addEventListener('visibilitychange',() => { if (document.hidden) hidePointer(); });
  setInterval(() => { if (localPointer.visible && !document.hidden) publishPointer(); },500);

  const viewportTarget = {root:'page',id:'',path:[]};
  function scrollPosition(el) {
    const viewport = el === document || el === document.documentElement || el === document.body || el === document.scrollingElement;
    const node = viewport ? document.scrollingElement : el;
    if (!(node instanceof HTMLElement)) return null;
    const target = viewport ? viewportTarget : interactionTarget(node,false);
    if (!target) return null;
    return {target,x:interactionFraction(Math.abs(node.scrollLeft)/Math.max(1,node.scrollWidth-node.clientWidth)),
      y:interactionFraction(node.scrollTop/Math.max(1,node.scrollHeight-node.clientHeight))};
  }
  function queueScroll(el) {
    if (activeRemoteRole !== 'control' || controllerPaused) return;
    const page = interactionPage();
    if (scrollPage !== page) { pendingScroll.clear(); scrollPage = page; }
    const position = scrollPosition(el);
    if (!position) return;
    pendingScroll.set(JSON.stringify(position.target),position);
    if (scrollTimer === null) scrollTimer = setTimeout(publishScroll,16);
  }
  function publishScroll() {
    scrollTimer = null;
    const socket = interactionSocket();
    if (activeRemoteRole !== 'control' || controllerPaused || socket?.readyState !== WebSocket.OPEN) return;
    if (socket.bufferedAmount > 128000) { scrollTimer = setTimeout(publishScroll,16); return; }
    while (pendingScroll.size) {
      const positions = Array.from(pendingScroll.values()).slice(0,32);
      positions.forEach(p => pendingScroll.delete(JSON.stringify(p.target)));
      socket.send(JSON.stringify({type:'scroll-sync',page:scrollPage,positions}));
    }
  }

  // The application's country/county/chart cards are body-level siblings,
  // outside the large mirrored map. Send only their current content and a
  // bounded element-relative anchor; never rebuild the map just to hover.
  const remoteHover = document.createElement('div');
  remoteHover.id = 'remote-hover-tooltip';
  remoteHover.className = 'map-tooltip';
  remoteHover.style.display = 'none';
  remoteHover.style.position = 'fixed';
  remoteHover.setAttribute('role','tooltip');
  document.body.appendChild(remoteHover);
  let hoverSequence = 0, hoverTimer = null, hoverForce = false, hoverAnchor = null;
  let lastHoverSent = null, pendingHover = null, hoverExpiry = null, remoteHoverHtml = null;
  const hoverSequences = new Map(), hoverSources = new Set();
  let hoverObserver = null, hoverBodyObserver = null;
  function hideRemoteHover() {
    clearTimeout(hoverExpiry); pendingHover = null;
    remoteHover.style.display = 'none';
  }
  function currentHoverRecipe() {
    return typeof window.remoteSyncRecipe === 'function' ? window.remoteSyncRecipe() || '' : '';
  }
  function rememberHoverAnchor(event) {
    if (activeRemoteRole !== 'control' || controllerPaused || !(event.target instanceof Element)) return;
    let target = interactionTarget(event.target, false), node = target && resolveInteractionTarget(target);
    let rect = node?.getBoundingClientRect();
    if (!rect?.width || !rect.height) {
      target = interactionTarget(event.target); node = target && resolveInteractionTarget(target);
      rect = node?.getBoundingClientRect();
    }
    if (!rect?.width || !rect.height) return;
    hoverAnchor = {target,x:interactionFraction((event.clientX-rect.left)/rect.width),
      y:interactionFraction((event.clientY-rect.top)/rect.height)};
    queueHover();
  }
  function queueHover(force = false) {
    if (activeRemoteRole !== 'control' || controllerPaused) return;
    hoverForce ||= force;
    if (hoverTimer === null) hoverTimer = setTimeout(publishHover,16);
  }
  function publishHover() {
    hoverTimer = null;
    if (activeRemoteRole !== 'control' || controllerPaused) return;
    const socket = interactionSocket();
    if (socket?.readyState !== WebSocket.OPEN) return;
    if (socket.bufferedAmount > 128000) { hoverTimer = setTimeout(publishHover,32); return; }
    const tip = [...hoverSources].find(el => el.isConnected && el.innerHTML &&
      getComputedStyle(el).display !== 'none' && getComputedStyle(el).visibility !== 'hidden');
    let state = {visible:false};
    if (tip && tip.innerHTML.length <= 65536) {
      state = {visible:true,page:currentPath(),recipe:currentHoverRecipe(),
        ...(hoverAnchor || {target:{root:'map',id:'',path:[]},x:.5,y:.5}),html:tip.innerHTML};
    }
    const signature = JSON.stringify(state);
    if (!hoverForce && signature === lastHoverSent) return;
    hoverForce = false; lastHoverSent = signature;
    socket.send(JSON.stringify({type:'hover-sync',source:inputPeerId,seq:++hoverSequence,...state}));
  }
  function observeHoverCards() {
    if (hoverObserver) return;
    hoverObserver = new MutationObserver(() => queueHover());
    const refresh = () => {
      for (const el of hoverSources) if (!el.isConnected) hoverSources.delete(el);
      for (const el of document.querySelectorAll('.map-tooltip:not(#remote-hover-tooltip)')) hoverSources.add(el);
      hoverObserver.disconnect();
      for (const el of hoverSources) hoverObserver.observe(el,{
        subtree:true,childList:true,characterData:true,attributes:true,attributeFilter:['style','class','src'],
      });
      queueHover();
    };
    refresh();
    hoverBodyObserver = new MutationObserver(records => {
      if (records.some(r => [...r.addedNodes,...r.removedNodes].some(n => n instanceof Element &&
          (n.matches('.map-tooltip') || n.querySelector('.map-tooltip'))))) refresh();
    });
    hoverBodyObserver.observe(document.body,{childList:true});
  }
  function restoreRemoteHover() {
    const message = pendingHover;
    if (!message || activeRemoteRole !== 'display' || displayPaused || message.page !== interactionPage()
        || message.recipe !== (displayRecipe || '')) { remoteHover.style.display = 'none'; return; }
    const target = resolveInteractionTarget(message.target), rect = target?.getBoundingClientRect();
    if (!rect?.width || !rect.height) { remoteHover.style.display = 'none'; return; }
    if (remoteHoverHtml !== message.html) {
      if (!window.RemoteSanitize?.sanitizeMirroredHtml) return;
      const clean = document.createElement('template');
      clean.innerHTML = window.RemoteSanitize.sanitizeMirroredHtml(message.html);
      // A hover card is passive presentation; no forms, stylesheets or
      // focusable controls can be introduced through this small channel.
      clean.content.querySelectorAll('style,form,input,button,select,textarea,audio,video').forEach(n=>n.remove());
      clean.content.querySelectorAll('[tabindex]').forEach(n=>n.removeAttribute('tabindex'));
      clean.content.querySelectorAll('a[href]').forEach(n=>n.removeAttribute('href'));
      remoteHover.innerHTML = clean.innerHTML;
      remoteHoverHtml = message.html;
    }
    const x = rect.left + message.x*rect.width, y = rect.top + message.y*rect.height;
    if (x < 0 || y < 0 || x > innerWidth || y > innerHeight) { remoteHover.style.display = 'none'; return; }
    remoteHover.style.display = 'block';
    const size = remoteHover.getBoundingClientRect();
    remoteHover.style.left = `${Math.max(8,Math.min(x+12,innerWidth-size.width-8))}px`;
    remoteHover.style.top = `${Math.max(8,Math.min(y+12,innerHeight-size.height-8))}px`;
  }
  function applyHover(message) {
    if (typeof message.source !== 'string' || !/^[A-Za-z0-9_-]{1,40}$/.test(message.source)
        || !Number.isSafeInteger(message.seq) || message.seq < 0) return;
    if ((hoverSequences.get(message.source) ?? -1) >= message.seq) return;
    hoverSequences.set(message.source,message.seq);
    if (hoverSequences.size > 8) hoverSequences.delete(hoverSequences.keys().next().value);
    clearTimeout(hoverExpiry);
    if (!message.visible) { hideRemoteHover(); return; }
    if (typeof message.html !== 'string' || message.html.length > 65536 || typeof message.page !== 'string'
        || typeof message.recipe !== 'string' || ![message.x,message.y].every(n=>Number.isFinite(n) && n>=0 && n<=1)) return;
    pendingHover = message;
    restoreRemoteHover();
    hoverExpiry = setTimeout(hideRemoteHover,1600);
  }
  remoteHover.addEventListener('load',restoreRemoteHover,true);
  document.addEventListener('mousemove',rememberHoverAnchor,{capture:true,passive:true});
  document.addEventListener('pointermove',rememberHoverAnchor,{capture:true,passive:true});
  function dismissSourceHover() {
    if (activeRemoteRole !== 'control' || controllerPaused) return;
    for (const el of hoverSources) el.style.display = 'none';
    queueHover();
  }
  document.addEventListener('pointerout',event=>{if (!event.relatedTarget) dismissSourceHover();},{passive:true});
  document.addEventListener('pointerout',event=>{
    if (activeRemoteRole==='control' && !controllerPaused && event.pointerType==='pen'
        && event.target instanceof Element && event.target.closest('#map')
        && !event.target.contains(event.relatedTarget))
      event.target.dispatchEvent(new MouseEvent('mouseleave',{view:window,relatedTarget:event.relatedTarget}));
  },{passive:true});
  window.addEventListener('blur',dismissSourceHover);
  document.addEventListener('visibilitychange',()=>{if(document.hidden)dismissSourceHover();});
  setInterval(()=>{
    if (activeRemoteRole==='control' && !controllerPaused && !document.hidden &&
        [...hoverSources].some(el=>el.isConnected && el.style.display!=='none')) queueHover(true);
  },500);

  // Some S Pen browsers deliver hover PointerEvents without the compatibility
  // mousemove used by D3. Supply it only when the browser did not do so itself.
  let penHoverTimer = null, lastMouseHover = 0;
  document.addEventListener('mousemove',()=>{lastMouseHover=performance.now();},{capture:true,passive:true});
  document.addEventListener('pointermove',event=>{
    if (activeRemoteRole!=='control' || controllerPaused || event.pointerType!=='pen' || event.buttons
        || !(event.target instanceof Element) || !event.target.closest('#map')
        || ['pen','eraser','laser'].some(name=>document.getElementById(`${name}-tool-btn`)?.classList.contains('active'))) return;
    clearTimeout(penHoverTimer);
    const at=performance.now(), target=event.target, x=event.clientX, y=event.clientY;
    penHoverTimer=setTimeout(()=>{
      if(lastMouseHover>=at || !target.isConnected || activeRemoteRole!=='control' || controllerPaused)return;
      target.dispatchEvent(new MouseEvent('mousemove',{bubbles:true,view:window,clientX:x,clientY:y}));
    },0);
  },{capture:true,passive:true});
  function restoreRemoteScroll() {
    if (activeRemoteRole !== 'display' || displayPaused || receivedScrollPage !== interactionPage()) return;
    for (const position of receivedScroll.values()) {
      const {target,x,y} = position;
      const node = target.root === 'page' && !target.id && !target.path.length ? document.scrollingElement : resolveInteractionTarget(target);
      if (!(node instanceof HTMLElement)) continue;
      if (scrollResizeObserver && !observedScrollTargets.has(node)) {
        observedScrollTargets.add(node);
        scrollResizeObserver.observe(node);
      }
      const direction = getComputedStyle(node).direction === 'rtl' ? -1 : 1;
      node.scrollTo({left:direction*x*Math.max(0,node.scrollWidth-node.clientWidth),top:y*Math.max(0,node.scrollHeight-node.clientHeight),behavior:'instant'});
    }
    if (receivedPointer) positionPointer(receivedPointer);
    restoreRemoteHover();
  }
  function applyScroll(message) {
    // The input lane may arrive before the matching map/panel snapshot.
    // Retain bounded descriptors now; restore them when that DOM exists.
    if (!window.RemoteSanitize?.isSafeNavigationPath(message.page) || !Array.isArray(message.positions) || message.positions.length > 32) return;
    if (receivedScrollPage !== message.page) { receivedScroll.clear(); receivedScrollPage = message.page; }
    for (const position of message.positions) {
      if (!position || ![position.x,position.y].every(n => typeof n === 'number' && Number.isFinite(n) && n >= 0 && n <= 1)
        || !validInteractionTarget(position.target)) continue;
      receivedScroll.set(JSON.stringify(position.target),position);
      while (receivedScroll.size > 128) receivedScroll.delete(receivedScroll.keys().next().value);
    }
    restoreRemoteScroll();
  }
  document.addEventListener('scroll',event => {
    queueScroll(event.target);
    if (receivedPointer) positionPointer(receivedPointer);
  },{capture:true,passive:true});
  window.addEventListener('resize',restoreRemoteScroll);
  function broadcastScrollState() {
    queueScroll(document);
    // One scan on join/resync only; normal scrolling publishes its own target.
    for (const el of document.querySelectorAll('body *')) {
      if (el instanceof HTMLElement && (el.scrollTop || el.scrollLeft)) queueScroll(el);
    }
    publishScroll();
  }

  // ---------- pen sync (real-time, not page-reload-based) ----------
  //
  // The pen/eraser tool (see map_app.js's own "pen/eraser tools" section)
  // is deliberately screen-space, not map/geo-space -- penStrokes is a
  // plain array of {points: [[x, y], ...]} in CSS pixels relative to
  // #map's own current size, redrawn from scratch by redrawPenCanvas
  // every time it changes (a point added, a stroke erased, or Clear).
  // That's the one shared hook point for every kind of pen edit, wrapped
  // here the same way wrapHistoryOnce wraps history.pushState above,
  // rather than touching each of map_app.js's own several call sites.
  //
  // Broadcast as FRACTIONS of the sender's own #map width/height (via
  // dims(), which map_app.js also already defines), not raw pixels --
  // the tablet and the monitor are almost never the same size or aspect
  // ratio, so a circle drawn around the upper-left 20% of the tablet's
  // own screen lands in the upper-left 20% of the monitor's, not at the
  // same raw pixel offset (which could be off-screen entirely on a
  // larger display). This does mean a portrait tablet's circle looks
  // stretched on a landscape monitor -- a real, disclosed limit of
  // reusing one simple protocol for every possible screen shape, not
  // hidden or pretended away.
  //
  // Controller -> display only, same direction as navigation -- drawing
  // is something done FROM the tablet while presenting, mirrored onto the
  // monitor, not the other way around.
  function penFeatureAvailable() {
    return typeof penStrokes !== "undefined" && typeof redrawPenCanvas === "function" && typeof dims === "function";
  }

  let penSyncWrapped = false;
  function wrapPenSyncOnce() {
    if (penSyncWrapped || !penFeatureAvailable()) return;
    penSyncWrapped = true;
    const realRedraw = redrawPenCanvas;
    redrawPenCanvas = function (...args) {
      realRedraw(...args);
      schedulePenPublish();
    };
  }

  // Pen publication (A13). Every redraw used to send the WHOLE drawing, so a long stroke cost more with every added point. Now:
  //  * publication is coalesced to at most one message per animation frame (a timer covers a hidden tab), so the final state is always sent;
  //  * when the drawing only GREW since the last send (new strokes, points appended to existing ones, same colors, same map size) just the new points go as a
  //    "delta" with a sequence number; anything else (erase, clear, resize, a stroke changed) sends a full snapshot; a full snapshot is also sent every
  //    PEN_FULL_EVERY deltas as a checkpoint and whenever a display asks for a resync or joins (broadcastFullSync).
  const PEN_FULL_EVERY = 50;
  let penSeq = 0;
  let penDeltasSinceFull = 0;
  let lastPenSent = null;                                  // [{ n, color, first, last }] and the map size it was sent at
  let lastPenDims = null;
  let penPublishScheduled = false;

  function penSummary(strokes) {
    return strokes.map((s) => ({ n: s.points.length, color: s.color, first: s.points[0] || null, last: s.points[s.points.length - 1] || null }));
  }
  function samePoint(a, b) {
    return a === b || (a && b && a[0] === b[0] && a[1] === b[1]);
  }
  function penOnlyGrew(strokes, width, height) {
    if (!lastPenSent || !lastPenDims || lastPenDims.width !== width || lastPenDims.height !== height || strokes.length < lastPenSent.length) return false;
    return lastPenSent.every((prev, i) => {
      const s = strokes[i];
      return s.color === prev.color && s.points.length >= prev.n && samePoint(s.points[0] || null, prev.first) && (prev.n === 0 || samePoint(s.points[prev.n - 1], prev.last));
    });
  }
  const fraction = (p, width, height) => [p[0] / width, p[1] / height];

  function schedulePenPublish() {
    if (penPublishScheduled) return;
    penPublishScheduled = true;
    const run = () => {
      if (!penPublishScheduled) return;                    // whichever of the frame callback / the timer fires first publishes; the other finds nothing to do
      penPublishScheduled = false;
      publishPen(false);
    };
    requestAnimationFrame(run);
    setTimeout(run, 100);
  }

  function publishPen(forceFull) {
    if (!(controlSocket && controlSocket.readyState === WebSocket.OPEN)) return;
    if (!penFeatureAvailable()) return;
    const { width, height } = dims();
    if (!width || !height) return;
    if (!forceFull && penDeltasSinceFull < PEN_FULL_EVERY && penOnlyGrew(penStrokes, width, height)) {
      const ops = [];
      penStrokes.forEach((s, i) => {
        const had = lastPenSent[i] ? lastPenSent[i].n : 0;
        if (i >= lastPenSent.length || s.points.length > had) {
          const op = { i, add: s.points.slice(had).map((p) => fraction(p, width, height)) };
          if (i >= lastPenSent.length) op.color = s.color;
          ops.push(op);
        }
      });
      if (ops.length === 0) return;                          // nothing new since the last send
      penDeltasSinceFull += 1;
      controlSocket.send(JSON.stringify({ type: "pen-sync", mode: "delta", seq: ++penSeq, count: penStrokes.length, ops }));
    } else {
      penDeltasSinceFull = 0;
      const strokes = penStrokes.map((s) => ({ points: s.points.map((p) => fraction(p, width, height)), color: s.color }));
      controlSocket.send(JSON.stringify({ type: "pen-sync", seq: ++penSeq, strokes }));
    }
    lastPenSent = penSummary(penStrokes);
    lastPenDims = { width, height };
  }

  // The complete drawing, immediately (a display joining, resuming or asking for a resync).
  function broadcastPenStrokes() {
    publishPen(true);
  }

  // Ephemeral hover positions travel separately from ink and DOM snapshots.
  // Both devices can point; received positions are never re-published.
  let localToolCursor={visible:false}, cursorPublishTimer=null, lastCursorPublish=0, remoteCursorTimer=null;
  function publishToolCursor() {
    cursorPublishTimer=null;
    const socket=interactionSocket();
    if (socket?.readyState !== WebSocket.OPEN || socket.bufferedAmount > 128000) return;
    socket.send(JSON.stringify({type:"tool-cursor",...localToolCursor}));
    lastCursorPublish=performance.now();
  }
  function queueToolCursor(detail) {
    localToolCursor=detail;
    if (!detail.visible) { clearTimeout(cursorPublishTimer); publishToolCursor(); return; }
    if (cursorPublishTimer === null) cursorPublishTimer=setTimeout(publishToolCursor,Math.max(0,16.7-(performance.now()-lastCursorPublish)));
  }
  window.addEventListener("election-tool-cursor",event=>queueToolCursor(event.detail));
  setInterval(()=>{if(localToolCursor.visible && !document.hidden && performance.now()-lastCursorPublish>400)publishToolCursor();},500);
  function applyToolCursor(message) {
    const dot=document.getElementById("pen-cursor-dot");
    if (!dot) return;
    if (message.visible) { remotePointer.hidden = true; receivedPointer = null; }
    clearTimeout(remoteCursorTimer);
    if (!message.visible) { dot.classList.add("hidden"); return; }
    if (!["pen","eraser","laser"].includes(message.tool) || ![message.x,message.y].every(n=>typeof n === "number" && Number.isFinite(n) && n>=0 && n<=1) || !/^#[0-9a-f]{6}$/i.test(message.color || "")) return;
    const {width,height}=dims(), x=message.x*width, y=message.y*height;
    const diameter=message.tool === "eraser" ? ERASER_HIT_WIDTH : message.tool === "laser" ? 14 : PEN_LINE_WIDTH*3;
    dot.style.left=`${x}px`; dot.style.top=`${y}px`; dot.style.width=`${diameter}px`; dot.style.height=`${diameter}px`;
    dot.classList.toggle("eraser",message.tool === "eraser"); dot.classList.toggle("laser",message.tool === "laser");
    dot.classList.remove("hidden");
    if (message.tool === "laser") addLaserPoint(x,y);
    remoteCursorTimer=setTimeout(()=>dot.classList.add("hidden"),1600);
  }
  // A mirrored display preserves its own canvas. Its mirrored active tool
  // can still preview S Pen hover without starting a drawing or navigating.
  document.addEventListener("pointermove",event=>{
    if (!penFeatureAvailable() || activeRemoteRole !== "display" || displayPaused || currentPenTool || !["pen","mouse"].includes(event.pointerType)) return;
    const tool=["pen","eraser","laser"].find(name=>document.getElementById(`${name}-tool-btn`)?.classList.contains("active"));
    const rect=mapEl.getBoundingClientRect(), x=(event.clientX-rect.left)/rect.width, y=(event.clientY-rect.top)/rect.height;
    if (!tool || !mapEl.contains(event.target) || event.target.closest("button,a,input,select,.map-tools-panel,.zoom-control,.swing-controls") || x<0 || x>1 || y<0 || y>1) {
      if(localToolCursor.visible){queueToolCursor({visible:false});applyToolCursor({visible:false});}
      return;
    }
    const message={visible:true,tool,x,y,color:PEN_COLOR};
    applyToolCursor(message); queueToolCursor(message);
  },true);
  document.addEventListener("pointerout",event=>{
    if (penFeatureAvailable() && activeRemoteRole === "display" && localToolCursor.visible && !mapEl.contains(event.relatedTarget)) {
      queueToolCursor({visible:false}); applyToolCursor({visible:false});
    }
  });

  // Applied on the DISPLAY side only -- see connectAsDisplay's own message
  // listener. penStrokes/redrawPenCanvas are map_app.js's own globals
  // (this file is a plain, non-module script loaded after it, so it
  // shares that same top-level scope) -- set directly and repainted with
  // its own existing function rather than a second drawing implementation.
  // Cached in the fraction form it arrived in (not scaled to pixels) so
  // wrapPenRestoreOnResizeOnce's own observer can reapply it after any
  // resize resets the pen canvas -- fractions stay correct regardless of
  // which size #map happens to be at re-application time, raw pixels
  // wouldn't.
  let lastReceivedPenStrokes = null;
  let lastReceivedPenSeq = null;

  // A delta extends the drawing the display already holds. If it does not follow directly from the last message applied (a gap, or nothing applied yet) the
  // display asks the controller for the full drawing instead of guessing.
  function applyRemotePenDelta(msg) {
    if (!lastReceivedPenStrokes || typeof lastReceivedPenSeq !== "number" || msg.seq !== lastReceivedPenSeq + 1 || !Array.isArray(msg.ops)) {
      if (displaySocket && displaySocket.readyState === WebSocket.OPEN) displaySocket.send(JSON.stringify({ type: "request-sync" }));
      return;
    }
    const strokes = lastReceivedPenStrokes.map((s) => ({ points: s.points.slice(), color: s.color }));
    for (const op of msg.ops) {
      if (!op || !Number.isInteger(op.i) || op.i < 0 || op.i > strokes.length || !Array.isArray(op.add)) continue;
      if (op.i === strokes.length) strokes.push({ points: [], color: typeof op.color === "string" ? op.color : "#000000" });
      strokes[op.i].points.push(...op.add);
    }
    applyRemotePenSync(strokes);
    lastReceivedPenSeq = msg.seq;
  }

  function applyRemotePenSync(strokes) {
    if (!penFeatureAvailable() || !Array.isArray(strokes)) return;
    lastReceivedPenStrokes = strokes;
    const { width, height } = dims();
    const finite = (n) => typeof n === "number" && Number.isFinite(n);
    penStrokes = strokes.filter((s) => s && typeof s === "object").map((s) => ({
      points: (Array.isArray(s.points) ? s.points : []).filter((p) => Array.isArray(p) && finite(p[0]) && finite(p[1])).map(([x, y]) => [x * width, y * height]),
      color: typeof s.color === "string" ? s.color : "#000000",
    }));
    currentStroke = null;
    redrawPenCanvas();
  }

  // DISPLAY side only. #map is never destroyed by this file's own DOM
  // mirroring any more (see the "DOM region mirroring" section's own top
  // comment), so map_app.js's own ResizeObserver on it (which drives
  // resizePenCanvas) stays valid and keeps firing on every real size
  // change -- including one caused by an #app-layout class we just
  // applied (e.g. a mirrored sidebar collapse changes #map's CSS grid
  // width). That's correct for the canvas's own pixel buffer/DPI, but
  // resizePenCanvas also deliberately wipes penStrokes (screen-space ink
  // sized for the old viewport has no correct place on a new one -- see
  // its own comment), and map_app.js has no idea this display is
  // supposed to be showing a REMOTE stroke set, not a locally-cleared
  // one. This observer -- a second one on the exact same #map node --
  // notices the same resize and restores the cached fractions right
  // after. rAF, not a synchronous call inline here, because it must run
  // AFTER whichever of the two observers' callbacks fires first for this
  // frame has already settled, regardless of which that turns out to be.
  let penRestoreObserver = null;
  function wrapPenRestoreOnResizeOnce() {
    if (penRestoreObserver || !penFeatureAvailable() || typeof ResizeObserver === "undefined") return;
    const mapNode = document.getElementById(MAP_REGION_ID);
    if (!mapNode) return;
    penRestoreObserver = new ResizeObserver(() => {
      requestAnimationFrame(() => {
        if (lastReceivedPenStrokes) applyRemotePenSync(lastReceivedPenStrokes);
      });
    });
    penRestoreObserver.observe(mapNode);
  }

  // Everything the controller can broadcast, sent together -- on this
  // socket's own "open" (a fresh join) and again on-demand whenever a
  // display asks for one (see connectAsController's own "request-sync"
  // handler above, and connectAsDisplay's own "open" below -- covers a
  // display joining for the first time AND one resuming after its own
  // navigate-triggered reload, which otherwise has no other real content
  // until the controller's next unrelated change happens to touch it).
  function broadcastFullSync() {
    broadcastCurrentPath();
    // force: a (re)joining display -- brand new, or resuming after its
    // own navigate-triggered reload -- has never seen any of this yet, no
    // matter what broadcastDomSync's own unchanged-region cache thinks
    // has or hasn't changed since the controller's last routine sync.
    broadcastDomSync(true);
    broadcastPenStrokes();
    broadcastScrollState();
    queueHover(true);
  }

  // Full stop -- forgets the room entirely (unlike toggleRemoteBroadcast's
  // own pause, which keeps it). Used when switching roles/rooms from the
  // dropdown, never by the power button.
  function stopControlling() {
    hidePointer();
    stopInputSocket();
    pendingMapAttributes.clear();
    mapNodeIds = new WeakMap();
    clearTimeout(mapAttributeTimer);
    mapAttributeTimer = null;
    sessionStorage.removeItem(CONTROL_ROOM_KEY);
    clearTimeout(controllerReconnectTimer);
    controllerReconnectTimer = null;
    controllerReconnectDelay = RECONNECT_DELAY_START_MS;
    if (controlSocket) {
      controlSocket.close();
      controlSocket = null;
    }
    controllerCode = null;
    controllerPaused = false;
    lastSentPath = null;
    lastSentAt = null;
    if (activeRemoteRole === "control") activeRemoteRole = null;
    setRemoteStatus(null);
    updateRemoteToggleButton();
  }

  // Reconnects to the SAME room after an unexpected drop -- capped
  // exponential backoff (1s, 2s, 4s, 8s, then holding at 8s), reset back
  // to 1s on the next successful open. Never fires while deliberately
  // paused (controllerPaused) or after a real stopControlling (the
  // controllerCode === code check catches a stale timer left over from a
  // socket that's since been superseded or fully stopped).
  function scheduleControllerReconnect(code) {
    if (controllerReconnectTimer || controllerPaused) return;
    controllerReconnectTimer = setTimeout(() => {
      controllerReconnectTimer = null;
      if (controllerCode === code && !controllerPaused) connectAsController(code);
    }, controllerReconnectDelay);
    controllerReconnectDelay = Math.min(controllerReconnectDelay * 2, RECONNECT_DELAY_CAP_MS);
  }

  function connectAsController(code) {
    clearTimeout(controllerReconnectTimer);controllerReconnectTimer=null;
    sessionStorage.setItem(CONTROL_ROOM_KEY, code);
    controllerCode = code;
    activeRemoteRole = "control";
    wrapHistoryOnce();
    wrapPenSyncOnce();
    wrapDomMirrorOnce();
    observeHoverCards();
    const previousSocket=controlSocket;
    controlSocket = newRoomSocket(code, "control");
    previousSocket?.close();
    connectInputSocket(code, 'control');
    const thisSocket = controlSocket;
    const heartbeat = wireHeartbeat(thisSocket, () => {
      // No pong in time -- the path is dead even though this socket
      // never fired its own close/error. Force it closed so the "close"
      // handler below (and scheduleControllerReconnect) takes over
      // exactly as if the drop had been a real one.
      if (controlSocket === thisSocket) thisSocket.close();
    });
    controlSocket.addEventListener("open", () => {
      if (controlSocket !== thisSocket) return;
      controllerReconnectDelay = RECONNECT_DELAY_START_MS; // back to a fast retry next time, this connection worked
      broadcastFullSync();
      renderControllerBanner(code, true);
    });
    controlSocket.addEventListener("close", () => {
      heartbeat.stop();
      if (controlSocket !== thisSocket) return;
      renderControllerBanner(code, false);
      scheduleControllerReconnect(code);
    });
    controlSocket.addEventListener("error", () => {if(controlSocket===thisSocket)renderControllerBanner(code, false);});
    // A display that (re)joins later -- most commonly its OWN page
    // reloading after following a navigate message, landing fresh with
    // none of the controller's current sidebar content/ink yet -- asks
    // for a complete resend here rather than sitting on stale/default
    // content until the controller's next UNRELATED change happens to
    // trigger the MutationObserver again.
    controlSocket.addEventListener("message", (evt) => {
      if (controlSocket !== thisSocket) return;
      let msg;
      try {
        msg = JSON.parse(evt.data);
      } catch (e) {
        return;
      }
      if (msg && msg.type === "pong") {
        heartbeat.onPong();
        return;
      }
      if (msg && msg.type === "request-sync") broadcastFullSync();
      if (msg && msg.type === "panel-toggle" && !controllerPaused && PANEL_TOGGLES.has(msg.id)) document.getElementById(msg.id)?.click();
      if (msg && msg.type === 'request-hover') queueHover(true);
      if (msg && msg.type === "tool-cursor") applyToolCursor(msg);
      if (msg && msg.type === 'pointer-sync') applyPointer(msg);
      if (msg && msg.type === "assistant-action" && typeof msg.id === "string") {
        const requestSocket = controlSocket;
        Promise.resolve().then(() => {
          if (!window.MetternichRunRemoteAction) throw new Error("Metternich is still loading on the controller. Please retry.");
          return window.MetternichRunRemoteAction(msg.action);
        }).then(() => {
          if (requestSocket?.readyState === WebSocket.OPEN) requestSocket.send(JSON.stringify({type:"assistant-ack",id:msg.id,ok:true}));
          broadcastFullSync();
        }).catch(error => {
          if (requestSocket?.readyState === WebSocket.OPEN) requestSocket.send(JSON.stringify({type:"assistant-ack",id:msg.id,ok:false,message:String(error.message || "The controller could not open that view.").slice(0,200)}));
        });
      }
    });
    renderControllerBanner(code, false);
  }

  // "Last sent" is the key diagnostic here -- if this never updates past
  // your very first page (or updates but the display never follows), that
  // tells you and whoever's debugging this exactly which half is broken
  // (the tablet not even sending vs. the relay/display not receiving)
  // without needing to add logging and re-deploy to find out. No longer
  // always-visible text (see setRemoteStatus's own comment) -- still
  // there, just in this element's title tooltip now.
  function renderControllerBanner(code, connected) {
    const lastSentText = lastSentPath ? `Last sent: ${lastSentPath} at ${lastSentAt.toLocaleTimeString()}` : "";
    const label = controllerPaused ? null : connected ? "Live" : "Connecting…";       // off: no indicator at all
    setRemoteStatus(label, {
      connecting: !connected,
      title: `Room ${code}${lastSentText ? " — " + lastSentText : ""}${controllerPaused ? " — paused" : ""}`,
    });
    updateRemoteToggleButton();
  }

  // ---------- display (PC/monitor) role ----------

  let displaySocket = null;
  const metternichPending = new Map();
  // Audio/listening stay on the requesting device. A connected display asks
  // the existing controller to navigate, so tablet snapshots cannot undo it.
  window.forwardMetternichAction = function (action) {
    if (activeRemoteRole !== "display" || displayPaused) return Promise.resolve(false);
    if (!displaySocket || displaySocket.readyState !== WebSocket.OPEN) return Promise.reject(new Error("The broadcast display is disconnected. Reconnect or pause broadcasting first."));
    if (metternichPending.size >= 8) return Promise.reject(new Error("Please wait for the previous broadcast command."));
    const id = window.crypto?.randomUUID ? crypto.randomUUID() : `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
    return new Promise((resolve,reject) => {
      const timer=setTimeout(() => { metternichPending.delete(id); reject(new Error("The broadcasting controller did not respond. Please retry.")); },20000);
      metternichPending.set(id,{resolve,reject,timer});
      displaySocket.send(JSON.stringify({type:"assistant-action",id,action}));
    });
  };
  let displayCode = null;
  let displayPaused = false;
  let displayReconnectTimer = null;
  let displayReconnectDelay = RECONNECT_DELAY_START_MS;

  const DISPLAY_LAST_KEY = "electionTerminalRemoteDisplayLastReceived";
  const DISPLAY_PAUSED_KEY = "electionTerminalRemoteDisplayPaused";

  // A display follows the controller by receiving the controller's rendered view (see "DOM region mirroring"), so a map navigation does not need a page
  // load: reloading is what used to drop fullscreen (and the pen canvas) on every controller click. The display therefore stays in its own document and
  // only keeps its address bar in step. Because the displayed view is then a mirror, the page's own scripts no longer describe it ("stale"); that is put
  // right, once, when the user pauses the display (alignDisplayWithMirroredView), so the controls they then use act on what they see.
  let displayStateStale = false;
  let displayRecipe = null;                       // how to rebuild the mirrored view in this document (from the controller; see map_app.js remoteSyncRecipe)
  const RECIPE_RE = /^(fn:enter[A-Za-z0-9]{1,40}FromWorld|(leg|pres|com):[a-z0-9_]{1,40})$/;
  function isMapDocumentPath(path) {
    const pathname = String(path).split("?")[0];
    return pathname === "/" || pathname.startsWith("/state/");
  }
  function onMapDocument() {
    return Boolean(document.getElementById("map")) && isMapDocumentPath(window.location.pathname);
  }
  // The page's own scripts hold references to the ORIGINAL elements of the mirrored regions (buttons, the map's SVG and its D3 layers). Mirroring replaces those
  // elements with copies, so the originals are kept aside the first time a region is replaced and put back when the display is realigned, which brings every
  // listener and reference back with them.
  const regionOriginals = {};
  function rememberOriginalRegion(el) {
    if (!regionOriginals[el.id]) regionOriginals[el.id] = Array.from(el.childNodes).filter((n) => n.id !== "pen-canvas" && n.id !== "pen-cursor-dot");
  }
  function restoreOriginalRegions() {
    receivedMapNodes.clear();
    receivedMapRevision = null;
    for (const [id, nodes] of Object.entries(regionOriginals)) {
      const el = document.getElementById(id);
      if (!el) continue;
      const keep = Array.from(el.childNodes).filter((n) => n.id === "pen-canvas" || n.id === "pen-cursor-dot");   // the pen layer stays on top, untouched
      el.replaceChildren(...nodes, ...keep);
      delete regionOriginals[id];
    }
  }
  // The Hide/Show arrows on the map keys, the tools box and the seat lists: button id -> the box it folds. Nothing else a display sends is ever clicked.
  const PANEL_TOGGLES = new Map([
    ["cities-legend-toggle-btn", "cities-legend"], ["margin-legend-toggle-btn", "margin-legend-panel"],
    ["national-legend-toggle-btn", "national-legend-panel"], ["country-key-toggle-btn", "country-key-panel"], ["map-tools-toggle-btn", "map-tools-panel"],
    ...["thailand-partylist", "nepal-partylist", "germany-partylist", "sweden-leveling", "morocco-partylist"]
      .map((list) => [`${list}-seats-toggle`, `${list}-seats-panel`]),
  ]);
  // A display's mirrored map is a copy, with none of the page's listeners. A press on one of those arrows folds the box here at once and is sent to the
  // controller, which presses its own button, so both screens keep showing the controller's state.
  document.addEventListener("click", (event) => {
    if (!regionOriginals[MAP_REGION_ID]) return;                          // this page's own buttons are still in place and answer for themselves
    const button = event.target instanceof Element ? event.target.closest("button[id]") : null;
    const panel = button && PANEL_TOGGLES.has(button.id) ? document.getElementById(PANEL_TOGGLES.get(button.id)) : null;
    if (!panel) return;
    const collapsed = panel.classList.toggle("collapsed");
    if (button.hasAttribute("aria-expanded")) button.setAttribute("aria-expanded", String(!collapsed));
    else button.textContent = collapsed ? "Show \u25be" : "Hide \u25b4";
    if (activeRemoteRole === "display" && !displayPaused && displaySocket?.readyState === WebSocket.OPEN)
      displaySocket.send(JSON.stringify({type: "panel-toggle", id: button.id}));
  }, true);
  function alignDisplayWithMirroredView() {
    if (!displayStateStale) return;
    displayStateStale = false;
    restoreOriginalRegions();
    reassertOwnRemoteStatus();
    // In the same document whenever the view can be rebuilt from the recipe (fullscreen, pen canvas and the socket all survive)...
    if (displayRecipe && typeof window.remoteApplyRecipe === "function" && window.remoteApplyRecipe(displayRecipe)) return;
    // ...otherwise one real navigation to the mirrored view's own URL, started by the user's click on Pause.
    window.location.href = window.location.pathname + window.location.search;
  }

  // Full stop -- forgets the room entirely (unlike toggleRemoteBroadcast's
  // own pause, which keeps it).
  function stopDisplaying() {
    hidePointer();
    stopInputSocket();
    sessionStorage.removeItem(DISPLAY_ROOM_KEY);
    sessionStorage.removeItem(DISPLAY_PAUSED_KEY);
    sessionStorage.removeItem(DISPLAY_LAST_KEY);
    clearTimeout(displayReconnectTimer);
    displayReconnectTimer = null;
    displayReconnectDelay = RECONNECT_DELAY_START_MS;
    if (displaySocket) {
      displaySocket.close();
      displaySocket = null;
    }
    displayCode = null;
    displayPaused = false;
    if (activeRemoteRole === "display") activeRemoteRole = null;
    setRemoteStatus(null);
    updateRemoteToggleButton();
  }

  // Same reasoning as scheduleControllerReconnect -- capped exponential
  // backoff, reset on the next successful open, never while deliberately
  // paused or after a real stopDisplaying.
  function scheduleDisplayReconnect(code) {
    if (displayReconnectTimer || displayPaused) return;
    displayReconnectTimer = setTimeout(() => {
      displayReconnectTimer = null;
      if (displayCode === code && !displayPaused) connectAsDisplay(code);
    }, displayReconnectDelay);
    displayReconnectDelay = Math.min(displayReconnectDelay * 2, RECONNECT_DELAY_CAP_MS);
  }

  function connectAsDisplay(code) {
    clearTimeout(displayReconnectTimer);displayReconnectTimer=null;
    sessionStorage.setItem(DISPLAY_ROOM_KEY, code);
    displayCode = code;
    activeRemoteRole = "display";
    const previousSocket=displaySocket;
    displaySocket = newRoomSocket(code, "display");
    previousSocket?.close();
    connectInputSocket(code, 'display');
    const thisSocket = displaySocket;
    const heartbeat = wireHeartbeat(thisSocket, () => {
      // No pong in time -- the path is dead even though this socket
      // never fired its own close/error. Force it closed so the "close"
      // handler below (and scheduleDisplayReconnect) takes over exactly
      // as if the drop had been a real one.
      if (displaySocket === thisSocket) thisSocket.close();
    });
    displaySocket.addEventListener("message", (evt) => {
      if (displaySocket !== thisSocket) return;
      let msg;
      try {
        msg = JSON.parse(evt.data);
      } catch (e) {
        return;
      }
      if (msg?.type === "assistant-ack" && typeof msg.id === "string") {
        const pending=metternichPending.get(msg.id);
        if (pending) {
          metternichPending.delete(msg.id); clearTimeout(pending.timer);
          if (msg.ok === true) pending.resolve(true);
          else pending.reject(new Error(msg.message || "The controller could not open that view."));
        }
        return;
      }
      if (msg && msg.type === "pong") {
        heartbeat.onPong();
        return;
      }
      // A real full navigation (not a client-side re-render) -- guarantees
      // this window ends up in exactly the state a direct visit to that URL
      // would produce, using every bit of this app's own existing routing
      // rather than a second, separately-maintained "soft navigate" path.
      // sessionStorage (set above) survives this reload, so the page picks
      // display mode back up automatically once it finishes loading -- see
      // this file's own init block at the bottom.
      if (msg && msg.type === "navigate" && typeof msg.path === "string") {
        // The relay is not trusted: only a same-site path is ever followed (remote_sanitize.js); anything else is ignored.
        if (!(window.RemoteSanitize && window.RemoteSanitize.isSafeNavigationPath(msg.path))) return;
        // Guarded against a same-path no-op: broadcastFullSync (see
        // connectAsController's own "request-sync" handler) always
        // resends a navigate message alongside dom-sync/pen-sync, even
        // when nothing has actually changed since this exact display
        // last reloaded to it -- most commonly the display's own reload
        // in response to a PREVIOUS navigate then immediately re-asking
        // for a full sync once it reconnects. Without this check that's
        // a real reload loop, not just wasted work: setting
        // location.href to the page's own current URL isn't reliably a
        // no-op across every browser.
        if (msg.path === interactionPage()) return;
        if (onMapDocument() && isMapDocumentPath(msg.path)) {
          // Same document: only the address bar moves; the controller's own dom-sync (sent with every navigation) brings the view.
          window.history.replaceState(window.history.state, "", msg.path);
          displayStateStale = true;
          sessionStorage.setItem(DISPLAY_LAST_KEY, JSON.stringify({ path: msg.path, at: new Date().toISOString() }));
          restoreRemoteHover();
          return;
        }
        // Recorded BEFORE navigating (the reload that follows would
        // otherwise wipe out any pre-navigation banner update before
        // anyone could actually see it) -- renderDisplayBanner reads this
        // back after reload so "did this device actually receive
        // anything" is checkable from ITS OWN screen, not just inferred
        // from whether the page visibly changed.
        sessionStorage.setItem(DISPLAY_LAST_KEY, JSON.stringify({ path: msg.path, at: new Date().toISOString() }));
        window.location.href = msg.path;
        return;
      }
      // Live ink -- no page reload involved, applied immediately (see
      // applyRemotePenSync). Silently dropped on a page with no pen
      // canvas at all (penFeatureAvailable() false) rather than erroring.
      if (msg && msg.type === "pen-sync") {
        if (msg.mode === "delta") {
          applyRemotePenDelta(msg);
        } else {
          applyRemotePenSync(msg.strokes);
          lastReceivedPenSeq = typeof msg.seq === "number" ? msg.seq : null;
        }
        return;
      }
      if (msg && msg.type === "tool-cursor") { applyToolCursor(msg); return; }
      if (msg && msg.type === 'pointer-sync') { applyPointer(msg); return; }
      if (msg && msg.type === 'scroll-sync') { applyScroll(msg); return; }
      if (msg && msg.type === 'hover-sync') { applyHover(msg); return; }
      // Sidebar/results-panel/map content plus #app-layout's own class
      // list -- see this file's own "DOM region mirroring" section.
      if (msg && msg.type === "map-attrs") { applyMapAttributes(msg); return; }
      if (msg && msg.type === "dom-sync") {
        if (typeof msg.recipe === "string") displayRecipe = RECIPE_RE.test(msg.recipe) ? msg.recipe : null;
        displayStateStale = true;
        applyRemoteDomSync(msg);
      }
    });
    wrapPenRestoreOnResizeOnce();
    displaySocket.addEventListener("open", () => {
      if (displaySocket !== thisSocket) return;
      displayReconnectDelay = RECONNECT_DELAY_START_MS; // back to a fast retry next time, this connection worked
      // Ask the controller (if one's already connected -- a no-op if
      // not, simply relayed to nobody) for a full resend: covers both a
      // brand new join AND this exact display resuming after its own
      // navigate-triggered reload, which otherwise has nothing real to
      // show until the controller's next UNRELATED change happens to
      // touch the DOM again.
      displaySocket.send(JSON.stringify({ type: "request-sync" }));
      renderDisplayBanner(code, true);
    });
    displaySocket.addEventListener("close", () => {
      heartbeat.stop();
      if (displaySocket !== thisSocket) return;
      renderDisplayBanner(code, false);
      scheduleDisplayReconnect(code);
    });
    displaySocket.addEventListener("error", () => renderDisplayBanner(code, false));
    renderDisplayBanner(code, false);
  }

  function renderDisplayBanner(code, connected) {
    const joinUrl = `${window.location.origin}/?remote=${code}`;
    let lastReceivedText = "";
    const raw = sessionStorage.getItem(DISPLAY_LAST_KEY);
    if (raw) {
      try {
        const last = JSON.parse(raw);
        const at = new Date(last.at);
        lastReceivedText = ` — last followed: ${last.path} at ${at.toLocaleTimeString()}`;
      } catch (e) {
        // ignore a malformed stored value
      }
    }
    const label = displayPaused ? null : connected ? "Live" : "Connecting…";         // off: no indicator at all
    setRemoteStatus(label, {
      connecting: !connected,
      title: `Room ${code}${lastReceivedText} — join at ${joinUrl}${displayPaused ? " — paused" : ""}`,
    });
    updateRemoteToggleButton();
  }

  function renderRoomPickerBanner(codes) {
    const buttons = codes
      .map((code) => `<button type="button" class="remote-sync-pick" data-code="${code}">${code}</button>`)
      .join("");
    showBanner(
      `<span>Multiple remote displays are open &mdash; join one:</span>${buttons}` +
      `<button type="button" id="remote-sync-stop">Cancel</button>`
    );
    document.querySelectorAll(".remote-sync-pick").forEach((btn) => {
      btn.addEventListener("click", () => {
        stopControlling();
        connectAsController(btn.dataset.code);
        hideBanner();
      });
    });
    const cancelBtn = document.getElementById("remote-sync-stop");
    if (cancelBtn) cancelBtn.addEventListener("click", hideBanner);
  }

  // ---------- init: resume whichever role this tab was already in ----------

  const params = new URLSearchParams(window.location.search);
  const joinCode = params.get("remote");
  if (joinCode) {
    // Strip ?remote=... so it doesn't linger in the address bar or get
    // re-broadcast as part of every subsequent navigate message.
    params.delete("remote");
    const cleanQuery = params.toString();
    const cleanPath = window.location.pathname + (cleanQuery ? `?${cleanQuery}` : "");
    window.history.replaceState(window.history.state, "", cleanPath);
    stopDisplaying(); // mutually exclusive with the other role in the same tab
    connectAsController(joinCode.toUpperCase());
  } else {
    // Explicitly scanned controllers keep their role across reloads, regardless
    // of whether a pen, mouse or keyboard is attached later.
    const existingControlRoom = sessionStorage.getItem(CONTROL_ROOM_KEY);
    const existingDisplayRoom = sessionStorage.getItem(DISPLAY_ROOM_KEY);
    if (existingControlRoom) {
      connectAsController(existingControlRoom);
    } else if (existingDisplayRoom) {
      if (sessionStorage.getItem(DISPLAY_PAUSED_KEY) === "1") {
        displayCode = existingDisplayRoom;
        activeRemoteRole = "display";
        displayPaused = true;
        renderDisplayBanner(existingDisplayRoom, false);
      } else {
        connectAsDisplay(existingDisplayRoom);
      }
    }
  }
})();

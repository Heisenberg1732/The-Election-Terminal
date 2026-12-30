/* Metternich: opt-in voice navigation. Ambient transcripts never reach the API.
 * Browser speech recognition may use the browser vendor's speech service.
 * American narrator replies use Edge when installed, with local/browser fallback.
 */
(function () {
  "use strict";
  const panel = document.getElementById("metternich-panel");
  if (!panel) return;
  const el = id => document.getElementById("metternich-" + id);
  const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
  // Only the assistant's name (including likely phonetic transcriptions), or
  // "assistant", can start a spoken interaction. Mentions mid-sentence do not.
  const WAKE = /^\s*(?:(?:hey|hello|ok(?:ay)?)[\s,]+)?(?:m[ae]tt?[\s-]*er[\s-]*ni(?:ch|ck|c|k)|assistant)\b[\s,.:;!?-]*/i;
  const WAKE_REPLIES = ["Yes, Boss?", "Yes, Boss. I'm listening.", "What can I do for you, Boss?"];
  const VIEW_REPLIES = ["Of course, Boss. Let's take a look.", "Certainly, Boss. Here you are.", "Right away, Boss."];
  const CONTROL_REPLIES = ["Of course, Boss.", "Certainly, Boss.", "Done, Boss."];
  const storage = {
    get(key) { try { return sessionStorage.getItem("metternich:" + key); } catch (_) { return null; } },
    set(key, value) { try { sessionStorage.setItem("metternich:" + key, value); } catch (_) {} },
    remove(key) { try { sessionStorage.removeItem("metternich:" + key); } catch (_) {} },
  };
  let enabled = false, listening = false, starting = false, speaking = false, busy = false, waking = false;
  let recognition = null, restartTimer = null, restartDelay = 500, failures = 0;
  let armedUntil = 0, audio = null, utterance = null, speechEpoch = 0;
  let wakeTimer = null, followupTimer = null, indicatorTimer = null;
  let silenceTimer = null, pendingSpeech = "", partialSpeech = "";
  const savedPause = storage.get("pause-seconds");
  let pauseSeconds = savedPause !== null && [0,4,8,12,20].includes(Number(savedPause)) ? Number(savedPause) : 12;
  const finalResults = new Set();
  let audioContext = null, audioSource = null, finishPlayback = null;
  let wakeReplyIndex = 0, viewReplyIndex = 0, controlReplyIndex = 0;
  const speechCache = new Map();
  let conversation = [];
  let capabilities = null, choices = [], submittedAt = 0, submittedText = "";
  const idleStatus = () => "Listening for Metternich or Assistant";
  let channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("metternich-microphone") : null;

  function updateButton() {
    const button = el("btn");
    if (button) {
      button.classList.toggle("active", enabled);
      button.classList.toggle("awaiting-request", enabled && Date.now() < armedUntil);
      button.setAttribute("aria-expanded", String(!panel.hidden));
      button.title = enabled ? "Metternich — microphone enabled on this device" : "Metternich — microphone off";
    }
    el("listen").textContent = enabled ? "Disable microphone" : "Enable microphone";
    el("listen").setAttribute("aria-pressed", String(enabled));
    el("listen").classList.toggle("active", enabled);
  }
  function status(text) { el("status").textContent = text; updateButton(); }
  function indicator(text, duration = 6000) {
    clearTimeout(indicatorTimer);
    el("indicator").textContent = text; el("indicator").hidden = false;
    indicatorTimer = setTimeout(() => { el("indicator").hidden = true; }, duration);
  }
  function armFollowup(ms = pauseSeconds === 0 ? 300000 : 60000) {
    clearTimeout(followupTimer); armedUntil = Date.now() + ms; updateButton();
    followupTimer = setTimeout(() => {
      armedUntil = 0;
      if (pendingSpeech || partialSpeech) { clearBufferedSpeech(); indicator("Say Metternich or Hey assistant when you're ready."); }
      if (enabled && !busy && !speaking) status(idleStatus());
      updateButton();
    }, ms);
  }
  function clearFollowup() { clearTimeout(followupTimer); armedUntil = 0; updateButton(); }
  function clearBufferedSpeech() {
    clearTimeout(silenceTimer); silenceTimer = null; pendingSpeech = ""; partialSpeech = "";
  }
  function scheduleUtterance() {
    clearTimeout(silenceTimer);
    if (!pendingSpeech || partialSpeech || pauseSeconds === 0) return;
    silenceTimer = setTimeout(() => {
      const request = pendingSpeech; clearBufferedSpeech();
      if (enabled && !speaking && !busy && request) submit(request, true);
    }, pauseSeconds * 1000);
  }
  function collectSpeech(text, final) {
    clearTimeout(silenceTimer); silenceTimer = null; armFollowup();
    if (!final) { partialSpeech = text; status("Listening — take your time…"); return; }
    partialSpeech = "";
    if (/^(?:cancel|never mind|stop)[.!]?$/i.test(text.trim())) {
      clearBufferedSpeech(); clearFollowup(); status(idleStatus()); indicator("All right. Cancelled."); return;
    }
    const finish = /(?:\b(?:that['’]s all|that is all|i['’]m finished|i am finished|send it|answer now)|^done)[\s.!?]*$/i;
    const finished = finish.test(text);
    const fragment = text.replace(finish, "").trim();
    pendingSpeech = [pendingSpeech, fragment].filter(Boolean).join(" ");
    if (pendingSpeech.length > 600) {
      clearBufferedSpeech(); clearFollowup(); indicator("That request is too long. Please ask it in a shorter sentence.", 10000); return;
    }
    el("heard").textContent = "You: " + pendingSpeech;
    status("Listening — take your time…");
    if (finished && pendingSpeech) {
      const request = pendingSpeech; clearBufferedSpeech(); submit(request, true);
    } else scheduleUtterance();
  }
  function open(show) {
    panel.hidden = !show;
    updateButton();
    if (show) el("command").focus({preventScroll:true});
  }
  function message(text) { el("message").textContent = text; }
  function setBusy(value) {
    busy = value;
    const button = el("form").querySelector("button[type=submit]");
    button.disabled = value; button.textContent = value ? "Working…" : "Go";
  }
  function pauseRecognition() {
    clearTimeout(restartTimer); clearTimeout(wakeTimer);
    try { if (recognition && (listening || starting)) recognition.abort(); } catch (_) {}
    listening = false; starting = false;
  }
  function scheduleRecognition() {
    clearTimeout(restartTimer);
    if (!enabled || speaking || busy || waking || document.hidden) return;
    restartTimer = setTimeout(startRecognition, restartDelay);
  }
  function stopAudio() {
    speechEpoch++;
    if (audioSource) { try { audioSource.stop(); } catch (_) {} audioSource = null; }
    if (audio) { audio.pause(); audio.dispatchEvent(new Event("metternich-stop")); audio = null; }
    if (utterance && window.speechSynthesis) window.speechSynthesis.cancel();
    if (finishPlayback) { finishPlayback(); finishPlayback = null; }
    utterance = null; speaking = false;
  }
  function disable(reason = "Microphone off") {
    enabled = false; clearBufferedSpeech(); clearFollowup(); storage.remove("enabled");
    pauseRecognition(); stopAudio(); status(reason); indicator(reason);
  }
  function unlockAudio() {
    // Resume during the real user gesture, before any asynchronous fetch.
    // Creating a fresh HTML player only after a wake event can be autoplay-blocked.
    const Context = window.AudioContext || window.webkitAudioContext;
    if (!Context) return;
    try {
      if (!audioContext || audioContext.state === "closed") audioContext = new Context();
      if (audioContext.state === "suspended") audioContext.resume().catch(() => {});
    } catch (_) { /* The normal media/speech-synthesis fallbacks still work. */ }
  }
  function localSpeech(text) {
    if (speechCache.has(text)) return speechCache.get(text);
    const pending = fetch("/api/metternich/speech", {method:"POST", headers:{"Content-Type":"application/json"},
      body:JSON.stringify({text:text.slice(0,600)}), signal:AbortSignal.timeout(65000)})
      .then(async response => {
        if (!response.ok) throw new Error("Speech unavailable");
        const data = await response.arrayBuffer();
        data.speechType = response.headers.get('Content-Type') || 'audio/wav';
        const voice = response.headers.get('X-Metternich-Voice');
        if (voice) el('voice-info').textContent = voice === 'edge-guy'
          ? 'Voice: Guy · American male · classic narrator · online'
          : voice === 'kokoro-am-michael-v1' ? 'Voice: Michael · American male · local fallback'
          : voice === 'edge-ryan' ? 'Voice: Ryan · British male neural voice · online'
          : 'Voice: British male · legacy local fallback';
        return data;
      });
    speechCache.set(text, pending);
    pending.catch(() => { if (speechCache.get(text) === pending) speechCache.delete(text); });
    while (speechCache.size > 16) speechCache.delete(speechCache.keys().next().value);
    return pending;
  }
  async function prepareReplies() {
    if (!(capabilities?.speech_available ?? capabilities?.local_voice)) return;
    // Sequential requests keep the existing speech concurrency limit intact.
    for (const text of [...WAKE_REPLIES, VIEW_REPLIES[0], CONTROL_REPLIES[0]]) {
      if (!enabled || speaking || busy) break;
      try { await localSpeech(text); } catch (_) { break; }
    }
  }
  function preferredVoice() {
    if (!window.speechSynthesis) return null;
    const voices = window.speechSynthesis.getVoices();
    return voices.find(v => /^en[-_]US/i.test(v.lang) && /\b(male|guy|michael|david|mark|alex|aaron)\b/i.test(v.name))
      || voices.find(v => /^en[-_]US/i.test(v.lang)) || voices.find(v => /^en/i.test(v.lang)) || null;
  }
  function speechChunks(text) {
    let rest = text.replace(/https?:\/\/\S+/g, "").replace(/[*_`#]/g, "").trim().slice(0,3000);
    const parts = [];
    while (rest.length > 220) {
      let end = Math.max(rest.lastIndexOf(". ",220), rest.lastIndexOf("? ",220), rest.lastIndexOf("! ",220));
      if (end < 70) end = rest.lastIndexOf(" ",220);
      if (end < 1) end = 219;
      parts.push(rest.slice(0,end+1).trim()); rest = rest.slice(end+1).trim();
    }
    if (rest) parts.push(rest);
    return parts;
  }
  async function speak(text, {wake = false} = {}) {
    // Wake acknowledgements remain audible even when command answers are muted.
    if ((!wake && !el("spoken").checked) || !text) return;
    stopAudio();
    const epoch = speechEpoch;
    speaking = true; pauseRecognition(); status("Speaking…");
    let objectUrl = null;
    let fallbackText = text;
    try {
      let localPlayed = false;
      if (capabilities?.speech_available ?? capabilities?.local_voice) {
        try {
          const chunks = speechChunks(text);
          let next = localSpeech(chunks[0]);
          for (let i=0; i<chunks.length; i++) {
            const data = await next;
            if (epoch !== speechEpoch) return;
            if (i+1 < chunks.length) next = localSpeech(chunks[i+1]);
            if (audioContext?.state === "running") {
            const buffer = await audioContext.decodeAudioData(data.slice(0));
            if (epoch !== speechEpoch) return;
            const source = audioContext.createBufferSource(); audioSource = source;
            source.buffer = buffer; source.connect(audioContext.destination);
            await new Promise(resolve => { finishPlayback = resolve; source.onended = resolve; source.start(); });
            } else {
            objectUrl = URL.createObjectURL(new Blob([data], {type:data.speechType || "audio/wav"}));
            const player = new Audio(objectUrl); audio = player;
            await new Promise((resolve, reject) => {
              finishPlayback = resolve; player.onended = resolve; player.onerror = reject;
              player.addEventListener("metternich-stop", resolve, {once:true});
              player.play().catch(reject);
            });
            }
            fallbackText = chunks.slice(i+1).join(" ");
            if (objectUrl) { URL.revokeObjectURL(objectUrl); objectUrl = null; }
          }
          localPlayed = true;
        } catch (_) { /* A failed local reply can still use the browser voice. */ }
      }
      if (!localPlayed && epoch === speechEpoch) {
        if (!window.speechSynthesis || !window.SpeechSynthesisUtterance) throw new Error("Speech output unavailable");
        await new Promise((resolve, reject) => {
          const u = new SpeechSynthesisUtterance(fallbackText.replace(/\bMetternich\b/gi, "Meh-ter-nik")); utterance = u;
          u.lang = "en-US"; u.rate = .94; u.pitch = 1.0; u.voice = preferredVoice();
          finishPlayback = resolve; u.onend = resolve; u.onerror = reject; speechSynthesis.speak(u);
        });
      }
    } catch (_) {
      if (epoch === speechEpoch) {
        el("voice-info").textContent = "Spoken playback failed. Click Test voice to enable sound or check your audio output.";
        indicator("I heard you. Click the face icon, then Test voice to enable sound.", 10000);
      }
    } finally {
      if (objectUrl) URL.revokeObjectURL(objectUrl);
      if (epoch === speechEpoch) {
        audio = null; audioSource = null; finishPlayback = null; utterance = null; speaking = false;
        status(enabled ? (Date.now() < armedUntil ? "Listening for your request…" : idleStatus()) : "Microphone off");
        scheduleRecognition();
      }
    }
  }
  function clearChoices() { choices = []; el("choices").replaceChildren(); }
  function showSources(sources) {
    el("sources").replaceChildren();
    for (const item of (sources || []).slice(0,8)) {
      try {
        const url = new URL(item.url, location.origin);
        if (!(validPath(item.url) || url.protocol === "https:" && !url.username)) continue;
        const a = document.createElement("a"); a.href = url.href;
        a.textContent = item.title || "Source"; a.rel = "noopener noreferrer";
        if (url.origin !== location.origin) a.target = "_blank";
        else a.addEventListener("click", evt => { evt.preventDefault(); action({kind:"navigate",path:url.pathname+url.search}).catch(err => message(err.message)); });
        el("sources").appendChild(a);
      } catch (_) { /* malformed citation */ }
    }
  }
  function validPath(path) {
    return typeof path === "string" && path.startsWith("/") && !path.startsWith("//") && !/[\\\x00-\x1f]/.test(path)
      && new URL(path, location.origin).origin === location.origin;
  }
  async function action(a, fromRemote = false) {
    if (!a) return;
    if (!fromRemote && window.forwardMetternichAction && (a.kind === "navigate"
      || a.kind === "control" && ["back","zoom","shade","map_type","visible_button"].includes(a.control))) {
      if (await window.forwardMetternichAction(a)) return;
    }
    if (a.kind === "navigate") {
      if (!validPath(a.path)) throw new Error("That destination is not available.");
      const handled = window.MetternichNavigation && await window.MetternichNavigation.navigate(a.path);
      if (!handled) {
        const destination = new URL(a.path, location.origin);
        if (destination.pathname === "/" || /^\/state\/(?:\d{2}|[A-Z]\d)$/.test(destination.pathname)) {
          // Non-map pages have no bridge. Open a neutral map document, then
          // apply the exact destination with its year. The normal startup URL
          // normalizer otherwise discards some 2027 state/race deep links.
          storage.set("pending", JSON.stringify(a));
          const year = destination.searchParams.get("year") || "2026";
          location.assign("/?year=" + encodeURIComponent(year));
        } else location.assign(a.path);
      }
      return;
    }
    if (a.kind !== "control") throw new Error("That command is not available.");
    if (a.control === "listen_off") { disable(); return; }
    if (a.control === "calendar" || a.control === "settings") {
      document.getElementById(a.control === "calendar" ? "calendar-btn" : "settings-btn")?.click(); return;
    }
    if (a.control === "broadcast") {
      const button = document.getElementById("remote-toggle-btn");
      if (!button) throw new Error("Broadcasting is not available on this page.");
      const on = /turn broadcasting off/i.test(button.textContent);
      if (on !== (a.value === "on")) button.click();
      return;
    }
    if (a.control === "fullscreen") {
      try {
        if (a.value === "on" && !document.fullscreenElement) await document.documentElement.requestFullscreen();
        if (a.value === "off" && document.fullscreenElement) await document.exitFullscreen();
      } catch (_) { throw new Error("Your browser requires a click on the fullscreen button for that action."); }
      return;
    }
    if (a.control === "visible_button") {
      const key = text => text.toLowerCase().replace(/[^a-z0-9]+/g," ").trim();
      const wanted = key(a.value || "");
      const matches = [...document.querySelectorAll("button, a[role=button]")].filter(b => !b.closest("#metternich-panel")
        && b.id !== "metternich-btn" && !b.disabled && b.getClientRects().length && !b.closest(".hidden")
        && [b.textContent,b.getAttribute("aria-label"),b.title].some(v => v && key(v) === wanted));
      if (matches.length !== 1) throw new Error(matches.length ? "More than one button matches. Please be more specific." : "I cannot find that button in the current view.");
      matches[0].click(); return;
    }
    if (window.MetternichNavigation && await window.MetternichNavigation.control(a)) return;
    throw new Error("That map control is not available in this view.");
  }
  async function choose(index) {
    const item = choices[index];
    if (!item || busy) return;
    clearChoices(); setBusy(true); pauseRecognition();
    try { await action(item.action); message("Opening " + item.label + "."); await speak("Opening the selected race."); }
    catch (err) { message(err.message); await speak(err.message); }
    finally { setBusy(false); clearFollowup(); scheduleRecognition(); }
  }
  async function submit(text, viaVoice = false) {
    if (!text.trim() || busy) return;
    clearBufferedSpeech();
    const ordinal = /^(?:the )?(first|second|third|fourth|fifth|\d+)(?: one)?[.!]?$/i.exec(text.trim());
    if (choices.length && ordinal) {
      const i = ["first","second","third","fourth","fifth"].indexOf(ordinal[1].toLowerCase());
      return choose(i >= 0 ? i : Number(ordinal[1])-1);
    }
    if (/^(?:stop|cancel|never mind)[.!]?$/i.test(text.trim())) { stopAudio(); clearChoices(); clearFollowup(); scheduleRecognition(); return; }
    const key = text.trim().toLowerCase();
    if (key === submittedText && Date.now()-submittedAt < 500) return;
    submittedAt = Date.now(); submittedText = key; setBusy(true); pauseRecognition(); clearChoices();
    el("heard").textContent = "You: " + text;
    status("Working…"); showSources([]);
    try {
      const pageCountry=document.body.dataset.metternichCountry;
      const context = window.MetternichNavigation?.context() || {country_iso3:/^[A-Z]{3}$/.test(pageCountry || "") ? pageCountry:null};
      const response = await fetch("/api/metternich/command", {method:"POST", headers:{"Content-Type":"application/json"},
        body:JSON.stringify({text,...context,history:conversation}), signal:AbortSignal.timeout(65000)});
      if (!response.ok) throw new Error(response.status === 429 ? "Please wait a moment before the next command." : "I could not reach the assistant. Please try again.");
      const result = await response.json();
      message(result.message);
      showSources(result.sources);
      if (result.kind === "answer") {
        indicator(result.needs_account ? "Open AI account in the face panel to connect Anthropic." : "Answer ready. Sources are in the assistant panel.");
        if (result.model) conversation = [...conversation,{role:"user",content:text.slice(0,1800)},{role:"assistant",content:result.message.slice(0,1800)}].slice(-6);
      }
      choices = result.choices || [];
      choices.forEach((item,i) => {
        const b = document.createElement("button"); b.type = "button"; b.textContent = `${i+1}. ${item.label}`;
        b.addEventListener("click", () => choose(i)); el("choices").appendChild(b);
      });
      if (choices.length) { if (!viaVoice) open(true); }
      else { clearFollowup(); await action(result.action); }
      const spoken = result.choices?.length ? (viaVoice
        ? "Which would you like? " + choices.slice(0,5).map((item,i) => `${i+1}. ${item.label}.`).join(" ") + " Say the number."
        : "Please choose one of the matching races.")
        : result.action?.kind === "navigate" ? VIEW_REPLIES[viewReplyIndex++ % VIEW_REPLIES.length]
        : result.action?.kind === "control" && result.action.control !== "listen_off"
          ? CONTROL_REPLIES[controlReplyIndex++ % CONTROL_REPLIES.length] : result.message;
      await speak(spoken);
      if (choices.length && enabled) armFollowup(30000);
    } catch (err) { message(err.message || "That command could not be completed."); await speak(err.message); }
    finally { setBusy(false); status(enabled ? (Date.now() < armedUntil ? "Listening for your choice…" : idleStatus()) : "Microphone off"); scheduleRecognition(); }
  }
  async function acknowledgeWake() {
    if (!enabled || speaking || busy || waking) return;
    waking = true; clearBufferedSpeech(); clearFollowup(); pauseRecognition();
    const reply = WAKE_REPLIES[wakeReplyIndex++ % WAKE_REPLIES.length];
    indicator("Yes, Boss? I'm listening."); status("Yes, Boss? Listening for your request…");
    try { await speak(reply, {wake:true}); }
    finally {
      waking = false;
      if (enabled) {
        // The user gets the full response window AFTER the acknowledgement,
        // rather than losing it to a slow fetch, playback, or microphone restart.
        armFollowup(); status("Listening for your request…"); scheduleRecognition();
      }
    }
  }
  function transcript(text, final = true) {
    if (!enabled || speaking || busy || waking || !text.trim()) return;
    const wake = WAKE.exec(text);
    if (wake) {
      const command = text.slice(wake.index + wake[0].length).trim();
      if (!final) {
        // A lone wake name can remain interim for a long time in continuous
        // recognition. A short pause wakes us without executing partial commands.
        clearTimeout(wakeTimer);
        if (!command) wakeTimer = setTimeout(acknowledgeWake, 650);
        return;
      }
      clearTimeout(wakeTimer);
      if (command) collectSpeech(command, true);
      else acknowledgeWake();
    } else if (Date.now() < armedUntil) collectSpeech(text, final);
  }
  function startRecognition() {
    if (!enabled || speaking || busy || waking || document.hidden || listening || starting) return;
    if (!recognition) {
      recognition = new Recognition(); recognition.lang = "en-US";
      recognition.continuous = true; recognition.interimResults = true; recognition.maxAlternatives = 3;
      recognition.onstart = () => {
        finalResults.clear();
        starting = false; listening = true;
        if (!enabled || speaking || busy || waking || document.hidden) { pauseRecognition(); return; }
        status(Date.now() < armedUntil ? "Listening for your request…" : idleStatus());
      };
      recognition.onresult = evt => {
        if (!enabled || speaking || busy || waking) return;
        failures = 0; restartDelay = 200;
        clearTimeout(wakeTimer);
        for (let i=evt.resultIndex; i<evt.results.length; i++) {
          const result = evt.results[i];
          if (result.isFinal && finalResults.has(i)) continue;
          if (result.isFinal) finalResults.add(i);
          // An alternate wake spelling can help without guessing or altering the
          // actual command: use the primary transcript unless only an alternate
          // contains a recognised wake phrase while currently idle.
          const candidates = Array.from(result, row => row.transcript);
          const text = Date.now() < armedUntil ? candidates[0]
            : candidates.find(candidate => WAKE.test(candidate)) || candidates[0];
          transcript(text, result.isFinal);
        }
      };
      recognition.onend = () => { listening = false; starting = false; scheduleRecognition(); };
      recognition.onspeechstart = () => {
        if (enabled && !speaking && !busy && Date.now() < armedUntil) { clearTimeout(silenceTimer); silenceTimer = null; armFollowup(); }
      };
      recognition.onspeechend = () => { if (enabled && !speaking && !busy && !partialSpeech && pendingSpeech) scheduleUtterance(); };
      recognition.onerror = evt => {
        listening = false; starting = false;
        if (["not-allowed","service-not-allowed","audio-capture"].includes(evt.error)) {
          disable("Microphone unavailable — check browser permission"); message("Allow microphone access in your browser, then enable listening again. Typing still works."); return;
        }
        if (evt.error === "aborted" || evt.error === "no-speech") return;
        failures++; restartDelay = Math.min(10000,1000 * 2 ** failures);
        if (failures >= 3) disable("Speech recognition is unavailable. You can still type commands.");
      };
    }
    try { starting = true; recognition.start(); }
    catch (_) { starting = false; scheduleRecognition(); }
  }
  function enable() {
    if (!Recognition || !window.isSecureContext) {
      const text = "Voice recognition needs a supported browser on localhost or HTTPS. You can still type commands here.";
      message(text); indicator(text, 10000); return;
    }
    unlockAudio();
    channel?.postMessage("claim"); enabled = true; storage.set("enabled","1"); failures = 0;
    status("Starting microphone…"); startRecognition();
    prepareReplies();
  }
  function wireChannel() {
    if (channel) channel.onmessage = evt => { if (evt.data === "claim" && enabled) disable("Microphone moved to another Terminal tab"); };
  }
  wireChannel();
  document.addEventListener("click", evt => {
    if (evt.target.closest("#metternich-btn")) open(panel.hidden);
    if (evt.target.closest("#metternich-close")) open(false);
  });
  el("listen").addEventListener("click", () => enabled ? disable() : enable());
  el("test-voice").addEventListener("click", () => { unlockAudio(); speak("Hello, Boss. I'm Metternich. What would you like to see?", {wake:true}); });
  el("spoken").addEventListener("change", () => { storage.set("spoken", el("spoken").checked ? "1":"0"); if (!el("spoken").checked) { stopAudio(); scheduleRecognition(); } });
  el("form").addEventListener("submit", evt => { evt.preventDefault(); submit(el("command").value); });
  el("pause").value = String(pauseSeconds);
  el("pause").addEventListener("change", () => {
    pauseSeconds = Number(el("pause").value); storage.set("pause-seconds", String(pauseSeconds));
    if (pendingSpeech) scheduleUtterance();
  });
  async function loadAccount() {
    const response = await fetch("/api/metternich/account");
    if (!response.ok) return;
    const account = await response.json();
    el("account-status").textContent = account.configured ? `Connected to Anthropic · ${account.model}` : "No Anthropic API key configured. Navigation works without one.";
    el("api-key").disabled = !account.can_configure;
    el("account-form").querySelector("button").disabled = !account.can_configure;
    el("disconnect").disabled = !account.can_configure || !account.configured;
    if (!account.can_configure) el("account-status").textContent += " Configure this on the laptop at localhost, or in its server environment.";
  }
  el("account-form").addEventListener("submit", async evt => {
    evt.preventDefault(); const button = el("account-form").querySelector("button"); button.disabled = true;
    try {
      const response = await fetch("/api/metternich/account", {method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify({api_key:el("api-key").value}),signal:AbortSignal.timeout(20000)});
      const result = await response.json();
      if (!response.ok) throw new Error(typeof result.detail === "string" ? result.detail : "Could not connect this API key.");
      await loadAccount();
    } catch (err) { el("account-status").textContent = err.message; }
    finally { el("api-key").value = ""; button.disabled = false; }
  });
  el("disconnect").addEventListener("click", async () => {
    try { const response = await fetch("/api/metternich/account", {method:"DELETE"}); if (!response.ok) throw new Error("Could not disconnect the saved key."); conversation = []; await loadAccount(); }
    catch (err) { el("account-status").textContent = err.message; }
  });
  loadAccount().catch(() => { el("account-status").textContent = "Could not check the API connection."; });
  document.addEventListener("keydown", evt => { if (evt.key === "Escape" && !panel.hidden) open(false); });
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) { pauseRecognition(); clearBufferedSpeech(); clearFollowup(); if (enabled) status("Microphone paused while this tab is hidden"); }
    else scheduleRecognition();
  });
  // Restored listening applies to all pages using the shared layout; a click
  // anywhere can unlock audio after a full page navigation without opening us.
  for (const name of ["pointerdown", "keydown"]) document.addEventListener(name, () => {
    if (enabled) unlockAudio();
  }, {capture:true});
  window.addEventListener("pagehide", () => {
    enabled = false; pauseRecognition(); clearBufferedSpeech(); clearFollowup(); stopAudio(); channel?.close();
    clearTimeout(indicatorTimer); audioContext?.close().catch(() => {});
  });
  window.addEventListener("pageshow", evt => {
    if (!evt.persisted) return;
    channel = typeof BroadcastChannel === "function" ? new BroadcastChannel("metternich-microphone") : null;
    wireChannel();
    if (storage.get("enabled") === "1") enable();
  });
  // The topbar is mirrored by broadcasting. Reassert this device's own state;
  // a remote DOM update can never enable its microphone or speak a reply.
  const topbar = document.getElementById("topbar");
  if (topbar) new MutationObserver(updateButton).observe(topbar,{childList:true,subtree:true});
  if (storage.get("spoken") === "0") el("spoken").checked = false;
  fetch("/api/metternich/capabilities").then(r => r.ok ? r.json():null).then(async data => {
    capabilities = data;
    el("voice-info").textContent = (data?.speech_available ?? data?.local_voice) ? `Voice: ${data.voice || "American male narrator"}` : "Voice: browser fallback; available accents depend on this device.";
    if (storage.get("enabled") === "1") enable();
    const pending = storage.get("pending"); storage.remove("pending");
    if (pending && window.MetternichNavigation) {
      try {
        const a = JSON.parse(pending);
        if (a.kind === "navigate" && validPath(a.path)) {
          setBusy(true); pauseRecognition(); await action(a);
        }
      } catch (err) { message(err.message || "Could not open the requested view."); indicator("Could not open the requested view. Please try again."); }
      finally { setBusy(false); scheduleRecognition(); }
    }
  }).catch(() => { el("voice-info").textContent = "Assistant unavailable — check the server connection."; });
  updateButton();
  // Narrow entry point used only by the paired broadcast controller. It never
  // enables a microphone, speaks, accepts arbitrary URLs or evaluates code.
  window.MetternichRunRemoteAction = a => action(a, true);
})();

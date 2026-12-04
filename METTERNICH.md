# Metternich voice navigation

Metternich opens existing Election Terminal views, operates supported controls, and answers general or election questions through an optional Anthropic API connection. Navigation uses the program's current records and stays local. Answers are read-only: the assistant cannot edit results, call elections, or change scrapers. General questions require an Anthropic API key configured privately in the assistant panel.

Metternich addresses the user as **Boss**. His first wake acknowledgement is **“Yes, Boss?”**; other wake, navigation and control replies use the same form of address. The Anthropic persona uses it naturally, without repeating it in every sentence. **Test voice** plays the updated greeting. The Boss replies have prepared natural British voice clips alongside the legacy clips (29 prepared phrases total), so wake acknowledgements do not require fresh voice synthesis.

## Try it

1. Refresh Election Terminal in Chrome or Edge. If broadcasting, refresh both devices.
2. Click the assistant face icon beside the calendar and settings buttons.
3. Click **Enable microphone** and allow the browser's microphone request. **Test voice** plays the installed British male voice.
4. Say **“Metternich, show the 2026 U.S. Senate results for South Carolina.”**

You can also say just **“Metternich”**, **“Assistant”**, or **“Hey assistant”**, wait for a short reply such as **“Yes?”** or **“Yes, I'm listening”**, then give your request. You have a minute to begin; speaking extends that window. Close the assistant panel after enabling the microphone: voice remains available on maps, polling pages, FAQ, and other pages using the shared layout. Your listening choice carries across navigation within the same tab. A small status indicator confirms the wake without opening the console. The text box still works without microphone access. Turn listening off using the same panel.

Speech fragments are combined across pauses and browser recognition restarts. By default, Metternich waits for 12 seconds of silence after the latest final fragment before submitting the whole request. **Wait through pauses** offers 4, 8, 12 or 20 seconds, or **Until I say “that's all”**. Say **“that's all”**, **“I'm finished”** or **“send it”** to submit immediately. In explicit-finish mode, an idle request expires after five minutes; it is discarded rather than executed. “Cancel” discards a pending spoken request. Unfinished interim recognition does not cause an earlier fragment to execute. Typed commands submit immediately.

Examples:

- “Metternich, show Senate polls for Texas.”
- “Metternich, show the New Zealand election.”
- “Matter Nick, pull up the polling for the 2026 Spanish elections.” opens Spain's existing polling table directly (`/polls/spain`). “Spain,” “Spanish” and “España” select Spain even after using a different country or U.S. state; this navigation does not need an AI API account.
- “Metternich, show Texas state House district 15.”
- “Metternich, shade by flat.”
- “Metternich, switch to the 3D population map.”
- “Metternich, zoom in.”
- “Metternich, open the calendar.”
- “Metternich, help.”

Commands may also target an exact visible button label. If several elections match, choose a listed race. A view or control must already exist in the application; unavailable requests are reported rather than invented.

## Listening and speech

- Enable listening once with a click. Browsers require microphone permission; the feature cannot bypass it. Recognition requires browser support and a secure page, such as localhost or HTTPS. A tablet visiting a plain HTTP LAN address may only support typed commands.
- Keep the Terminal tab open and visible. Listening pauses in hidden tabs and while Metternich speaks. It cannot hear you when the application is closed. Only one tab per browser profile listens at a time.
- Recognition uses the browser's Web Speech API and may send audio to the browser vendor's recognition service. Only commands following the wake name are sent as text to this application's command endpoint. The application does not store microphone recordings or command transcripts.
- Speech replies use the installed Kokoro British male **George** voice. Speech generation is local and does not use a paid speech API. The previous Piper voice and browser speech remain fallbacks. Open-ended question answering uses your Anthropic API account and its separate billing; navigation does not call the paid model.
- The name stays spelled **Metternich** and is spoken **MEH-ter-nik**, matching the requested American pronunciation. Local voices use explicit phonemes; the browser fallback uses a phonetic spelling for speech only. Prepared audio is keyed by engine, spoken input and speech style so older voice clips are not reused.
- **Spoken answers** can be turned off independently of listening. Wake acknowledgements remain audible so you can tell when he is ready. Replies use short, calmly varied wording and slightly livelier pacing, retaining the same British male voice and name pronunciation. New microphone sessions and audio playback remain subject to browser/device policies.
- Only the name or **Assistant** (with an optional “Hey”) starts a spoken interaction. Likely phonetic transcriptions of Metternich are accepted. Other speech is ignored until a wake has been acknowledged. A complete command can also follow the wake phrase in one sentence.
- Name matching also accepts **Matternick**, **Matter Nick**, and **Mat-er-nik**, including “Hey” variants, without changing the displayed name or its spoken pronunciation. This is tolerance for browser transcription of the same name, rather than additional unrelated wake words. It still depends on the browser recognising speech; the application does not train an audio wake-word model.
- Lone wake phrases can be detected from interim recognition after a short pause, while navigation commands wait for final recognition. Audio is unlocked during your click and common wake replies are prefetched into a bounded, per-page memory cache. A failed local reply tries the browser voice; if playback is blocked, a status message directs you to **Test voice**. Recognition and speaker feedback are separate from console visibility.
- This is browser speech recognition followed by wake-name matching, not a dedicated offline hardware wake-word engine. Recognition accuracy depends on the microphone, pronunciation, browser, and connection.

## Broadcasting and fullscreen

The listening device keeps its own microphone and audio. A broadcast display forwards validated map navigation/control commands to the active controller, which updates the ordinary broadcast state. This does not enable the controller's microphone. Keep the controller connected; if none is available, Metternich reports that it cannot apply the command.

Common map navigation reuses the existing map in place, preserving fullscreen. Separate pages use their existing routes. Entering fullscreen by voice may require a real browser button click; browsers restrict that action.

## Optional voice installation on another machine

From the project folder in PowerShell:

```powershell
.venv\Scripts\python.exe -m pip install -r requirements-assistant.txt
.venv\Scripts\python.exe scripts/setup_metternich_natural_voice.py
```

Restart the server after installing dependencies. The natural-voice setup downloads checksum-pinned Kokoro v1.0 assets (about 92 MB model plus 28 MB voices), records attribution and prepares the common replies, including the Boss greetings. Ordinary wake/navigation replies play without loading an inference model. Dynamic speech runs in a short-lived process with two CPU threads and lower Windows scheduling priority, then releases its model memory. This avoids leaving a speech model resident in the memory-constrained election server. Long replies are delivered in short chunks; the next chunk is prefetched during playback. Dynamic speech can still take several seconds on this laptop, while prepared acknowledgements are quick. The download requires internet; local speech generation/playback does not. The old `setup_metternich_voice.py` remains available for the optional Piper fallback.

Natural model: [Kokoro-82M](https://huggingface.co/hexgrad/Kokoro-82M), Apache-2.0; [kokoro-onnx](https://github.com/thewh1teagle/kokoro-onnx), MIT. eSpeak NG phonemization is GPL-3.0. License/attribution files are saved in `data/metternich/kokoro`.

Voice dataset: Northern English male, [OpenSLR 83](https://www.openslr.org/83/), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). Model attribution and its model card are saved alongside the voice. The optional [Piper engine](https://github.com/OHF-Voice/piper1-gpl) is GPL-3.0. These notices should accompany redistributed voice assets/engine as applicable.

## Connect Anthropic for questions

1. On the laptop, open `http://localhost:8000`, click the face icon, and expand **AI account**.
2. Create an [Anthropic API key](https://platform.claude.com/settings/keys), paste it into the password field and click **Connect**. Do not paste a key into the chat or the ordinary question field. [API billing is separate from a paid Claude subscription](https://support.claude.com/en/articles/9876003-why-is-claude-api-usage-billed-separately-from-my-paid-claude-plan).
3. The program validates access with the API's model-list endpoint, not a paid sample generation. It uses Claude Haiku 4.5. Enable web search in your Anthropic API Console if your account requires it.
4. Try **“Hey assistant, who won the 2024 presidential election in Texas? That's all.”** Or ask **“Explain proportional representation. That's all.”**

Only a loopback browser using localhost/127.0.0.1 can change the saved account; tablet/LAN clients cannot configure or retrieve the key. Windows DPAPI encrypts the saved key for the current Windows user under ignored `data/metternich/anthropic_account.json`. The password field clears after submission; keys never appear in capabilities, model prompts, citations or returned account status. API-key configuration through `ANTHROPIC_API_KEY` (and optional `ANTHROPIC_MODEL`) is also supported; environment-configured keys are managed in the server environment. **Disconnect saved key** removes only the saved local configuration.

Question answering sends the requested question, at most six recent conversation entries and bounded relevant stored result data to Anthropic. Conversation is kept only in that tab's memory. The server stores a daily question count, not transcripts. It permits one question in flight, up to 100 API question attempts per Eastern calendar day, at most two server-side web searches per question and 600 output tokens. It does not automatically retry a paid request or continue a paused search. Answers can include clickable citations in the panel. Navigation, map controls and the microphone stay independent of that API account.

Stored statewide/district snapshots use the same snapshot-selection helper as the results UI. Historical county inputs are labelled as potentially incomplete and are not treated as certified statewide totals. Ranked-choice races require verified outside results rather than combining different rounds. Unsupported factual winner/count answers without usable local results or a web citation are withheld. Broader answers can still be mistaken; inspect cited sources for consequential facts. No live provider request was made with a real key during implementation: the owner must connect the account and verify its billing/access before using open-ended answers.

Implementation: `metternich_chat.py` handles bounded evidence and the Anthropic Messages API; `metternich_account.py` handles private account configuration; `metternich_natural_voice.py` isolates Kokoro inference. Provider references: [Messages API](https://platform.claude.com/docs/en/api/messages) and [web search](https://platform.claude.com/docs/en/agents-and-tools/tool-use/web-search-tool).

## Implementation and verification

- `app/services/metternich.py`: bounded command resolver querying existing races; no election-data writes.
- `app/api/routes_metternich.py`: same-origin, rate-limited command/speech endpoints, bounded speech concurrency.
- `app/services/metternich_speech.py`: optional local speech and prepared clips.
- `app/static/js/metternich.js`: opt-in listening, wake matching, speech, panel, and command execution.
- `app/static/js/metternich_navigation.js`: bridge to existing map functions.
- `app/templates/metternich.html` and `app/static/css/metternich.css`: isolated panel in the existing visual style.
- Shared layout/router additions load the feature. Remote synchronization adds narrowly validated `assistant-action`/`assistant-ack` messages; it does not allow arbitrary display navigation, scripts, audio, or microphone commands.

Validation completed during development: 83 backend/remote-security tests passed together, followed by 19 assistant tests passing after the final resolver/context refinements. Five browser tests passed across their runs, covering opt-in behavior, wake filtering, real map navigation, controls, typed fallback, and display-to-controller navigation without losing fullscreen. Browser recognition was simulated; actual microphone recognition and speaker quality still need a user trial on the intended hardware. WAV files were generated and validated. Prepared reply requests measured approximately 0.1–0.8 seconds in local checks; these are individual checks, not a latency guarantee. Existing map data loading and network speed still affect navigation time.

Original shared files and a fresh SQLite backup were saved under `output/backups/metternich_*`. Test reports/screenshots and the isolated test database are under `output/audits/metternich_trial`. No existing election-result data or scraper logic was changed for this feature.

Deployment verified on the running server: capabilities report the local voice available; the South Carolina Senate command resolves to the real race; speech returns a valid WAV; the main page loads the panel and navigation bridge. The exact-example browser navigation test also passed against the running server after restart (26.57 seconds for the entire test). Background job supervision reports `workers_ok: true` with no failed or stale jobs at the check; this does not certify individual scraper data freshness. The isolated test server has been stopped.

### Wake/voice follow-up verification (November 5, 2026)

The revised assistant passed 24 backend tests and 13 browser tests. Coverage includes both wake routes, a lone interim wake, a subsequent command, closed-panel use, navigation to FAQ/polls, ignoring ambient speech and its own output, audio fallback, visible permission errors, and broadcast navigation preserving fullscreen. Recognition, playback, and microphone input are simulated in those browser tests. The running server was separately checked for the new prepared WAV clips, the Assistant-prefixed South Carolina command, and closed-panel wake/reply/calendar navigation with no JavaScript errors. All 17 prepared clips were generated and validated as WAVs. Evidence is in `output/audits/metternich_trial/wake_browser_results.xml`, `wake_live_verification.json`, `conversational_voice.json`, and `wake_indicator.png`. The intended microphone and speakers still need a user trial; automated checks do not prove recognition quality or subjective voice quality on that hardware.

Browser behavior references used for the audio/wake handling: [Web Audio user-gesture guidance](https://developer.mozilla.org/en-US/docs/Web/API/Web_Audio_API/Best_practices) and [interim speech recognition](https://developer.mozilla.org/en-US/docs/Web/API/SpeechRecognition/interimResults).

### Navigation context and year switching

An explicitly named state, country, office or year takes precedence over the previous view. Changing the destination or cycle clears the previous race/office context; short follow-ups such as “show polls” still use the selected race when the destination has not changed. Country adjectives such as Canadian, French and Japanese are accepted. Country maps use their actual configured year(s), and unsupported years produce an explanation instead of silently opening another election. U.S. destinations requested from foreign maps default to the existing U.S. cycle when no year is spoken; an explicitly spoken year always wins.

Map navigation reuses the existing world/year/country/state entry points and their cleanup. It resets the U.S. year-scoped caches/header and picks the destination's office rather than retaining the old state's office. Same-document year changes preserve fullscreen. From FAQ or another non-map page, the assistant carries the exact requested destination into a neutral map document before applying it, so the normal URL startup cannot discard the 2027 state/race selection. Distinct rapid requests are no longer discarded by the duplicate filter, and the Go button indicates when an operation is still working.

No new election records, results, historical cycles, map formats or scraper behavior are added by these fixes. The available world-map cycles remain 2026 and 2027, with country/year availability taken from the existing manifests, country links and bespoke map registrations.

Validation for these fixes: 32 backend tests passed; 17 browser cases passed across the regression run and the non-map completion-wait rerun. The running server was then checked for the Matternick/Kentucky, Canadian, and French requests. A separate live browser test passed the full South Carolina 2026 → Kentucky 2027 → Canada 2027 → France 2027 → South Carolina 2026 trip while retaining its document and fullscreen (43.35 seconds for the whole test, not a map-load benchmark). Browser speech remains simulated. Evidence: `navigation_browser_results.xml`, `navigation_nonmap_results.xml`, `navigation_live_browser_results.xml`, and `navigation_live_verification.json` under `output/audits/metternich_trial`. The isolated test server was stopped after deployment.

### Natural voice, pauses and questions: verification

58 backend tests and 24 browser cases passed across their runs. They cover buffering multiple final fragments, long pauses, unfinished interim speech, recognition restarts, explicit finish, a minute of silence in manual-finish mode, normal navigation, broadcast fullscreen, answer/source rendering, complete speech chunking, local-only account setup, API error handling, spend limits, current/historical evidence selection, rejection of unsupported winner claims, Windows key encryption at rest and concurrent DPAPI calls. Paid Anthropic calls are mocked. Browser microphones and speakers are simulated; actual hardware recognition and subjective voice realism still need the owner's trial.

All 17 natural-voice prepared clips were generated and verified as 24 kHz WAVs. An uncached 191-character sample took 15.37 seconds to generate 11.91 seconds of audio on this memory-constrained laptop with two CPU threads. This is one sample, not a benchmark or latency guarantee; long answers can be slow. Prepared wake acknowledgements avoid inference, and longer answers use short chunks with prefetch. The model runs in an isolated process and releases memory after synthesis.

The running server was verified for the natural voice bytes, account status without secret disclosure, the no-key setup response without a paid request, ordinary navigation and a closed-panel wake → partial request → recognition restart → explicit-finish command. Background supervision reported workers OK. The expanded panel was visually checked at 1024×768 and keeps its heading/close control while scrolling. No real key was supplied, so live Anthropic authentication, billing and generated answers remain to be verified after the owner connects the account.

Evidence: `conversation_browser_results.xml`, `conversation_regression_results.xml`, `conversation_live_verification.json`, `natural_voice_measurement.json`, `natural_voice_sample.wav`, and `conversation_panel_1024.png` under `output/audits/metternich_trial`. `verify_conversation_live.py` repeats the read-only deployment checks without a paid API call. The isolated test server was stopped after the checks.

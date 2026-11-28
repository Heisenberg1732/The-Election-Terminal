Election Terminal: Israel CEC bridge (browser extension)

Why: the Central Elections Committee's servers answer your browser but not the computer running Election Terminal, and the results page's security policy blocks a pasted console script from
delivering to the local app. An extension you install yourself is allowed to do both.

Install (about 30 seconds, Chrome or Edge, on the SAME computer that runs Election Terminal):
 1. Open the official Knesset results page once in this browser (https://votes26.bechirot.gov.il/), so the CEC's browser check sets its cookie.
 2. Go to chrome://extensions (Edge: edge://extensions), turn on "Developer mode".
 3. Click "Load unpacked" and choose this folder: tools/israel_cec_bridge_extension
 4. Restart Election Terminal once (so it accepts the extension), and keep the browser open.

What it does: once a minute it downloads the public locality CSV (https://media26.bechirot.gov.il/files/expc.csv) with your browser's own session and, only when the file changed, posts it to
http://127.0.0.1:8000/api/israel/relay on this computer. Election Terminal checks the file (current election, official address, real counts) and rebuilds the map within seconds; the map
refreshes itself every 30 seconds. No cookie or login leaves the browser and nothing goes anywhere but this computer.

Status: the extension's toolbar icon shows a badge: "new" = sent a new file, "ok" = connected and nothing new, "html"/"..." = the CEC's browser check wants the results page opened once, "!" = the app
or the CEC could not be reached. Click the icon to check immediately. This was written without access to the CEC from the development computer, so the first real run is the test.

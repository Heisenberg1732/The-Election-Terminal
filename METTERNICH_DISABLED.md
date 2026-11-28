# Metternich disabled

Disabled at the owner's request on November 25, 2026.

The assistant button, panel, FAQ entry, stylesheet and browser scripts are omitted by default. All `/api/metternich/*` routes return 404, and broadcast assistant commands are refused. Normal broadcasting, calendar, settings and election navigation remain available.

The implementation, portrait/voice assets and saved configuration have been retained for future editing. Existing provider keys have not been deleted or revoked. No assistant requests or microphone listening start on a refreshed page.

The single feature switch is `METTERNICH_ENABLED`, which defaults to off. To work on the feature later, explicitly set `METTERNICH_ENABLED=1` in the server environment and restart/reload the program. This opt-in is separate from the existing public chat/speech permission switches; it does not bypass them. Do not enable it on a public deployment without resolving the relevant items in `LEGAL_AUDIT.md`.

Refresh open browser tabs after this change to unload any previously running microphone/assistant code. Existing assistant-specific unit tests opt in explicitly. Browser assistant tests require an assistant-enabled test server.

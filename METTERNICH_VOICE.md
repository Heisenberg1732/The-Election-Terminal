# Metternich's British voice — November 11, 2026

The preferred speech engine is now Microsoft's British male **Ryan Neural**, through the optional, free `edge-tts` package. No paid speech API account or key is required. This is an unofficial client for Edge's online service, so availability is not guaranteed. A live sample was successfully generated on this laptop; whether the voice sounds natural enough remains a listening judgement.

Spoken reply text goes to Microsoft for synthesis. This module does not send microphone recordings, ambient transcripts, API credentials or conversation history. The existing browser speech-recognition service and Anthropic question-answering configuration are separate and unchanged.

Common greetings and navigation acknowledgements have been generated and saved locally. In particular, “Yes, Boss?” does not need a fresh network synthesis request. Prepared greetings can play while another request is generating speech. Only predefined stock responses are saved to disk; other speech has a bounded, in-memory cache. Internet failures have an eight-second synthesis timeout and a one-minute retry backoff, with the existing local British voice as fallback. Browser speech remains the final fallback, whose installed voices vary by device.

The existing face panel's **Test voice** button plays the new voice. Refresh the laptop and tablet after deployment. The voice-status line reports whether online Ryan or a local fallback produced the clip. Commands, election navigation, the requested name pronunciation and “Boss” address are retained. Question-answering instructions now favour contractions and conversational sentences without fabricated hesitations or claims to be human. Local fallback speech also uses longer phrase windows to reduce broken intonation.

Install optional voice dependencies with:

`.venv/Scripts/python.exe -m pip install -r requirements-assistant.txt`

Prepare the stock online voice clips with:

`.venv/Scripts/python.exe -B scripts/prepare_metternich_online_voice.py`

Set `METTERNICH_VOICE=local` in the server environment and restart it to disable online synthesis. Existing Kokoro/Piper assets are retained. No large new local model or GPU dependency was installed.

Sources: [edge-tts project and prosody limitations](https://github.com/rany2/edge-tts), [Kokoro voice documentation](https://huggingface.co/hexgrad/Kokoro-82M/blob/main/VOICES.md). The existing Kokoro model and Chatterbox were reviewed as local alternatives; the functioning Edge voice was selected to avoid adding another inference model to the election laptop.

Verification includes generated MP3 samples in `output/audits/metternich_voice_2026-11-11/`, actual prepared greetings in `data/metternich/edge_prepared/`, and regression tests for British voice selection, audio MIME types, local fallback, cache/backoff, and greeting playback while the speech slot is occupied. Browser command and audio checks use simulated microphone/audio output; they do not record or play through the user's hardware.

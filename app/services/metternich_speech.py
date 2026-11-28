"""Optional local speech, bounded CPU workers and prepared replies; no cloud speech calls."""

from __future__ import annotations

from functools import lru_cache
import importlib.util
import hashlib
import io
import json
import re
import os
import subprocess
import sys
from pathlib import Path
import threading
import wave

from app.services.metternich import HELP
from app.services import metternich_voice_profile as profile

VOICE_DIR = Path(__file__).resolve().parents[2] / "data/metternich"
MODEL = "en_GB-northern_english_male-medium.onnx"
# Invalidate prepared clips when pacing/prosody settings change as well as text.
SPEECH_STYLE = profile.STYLE
PREPARED_PHRASES = (
    HELP,
    "Yes, Boss?",
    "Yes, Boss. I'm listening.",
    "What can I do for you, Boss?",
    "Of course, Boss. Let's take a look.",
    "Certainly, Boss. Here you are.",
    "Right away, Boss.",
    "Of course, Boss.",
    "Certainly, Boss.",
    "Done, Boss.",
    "Hello, Boss. I'm Metternich. What would you like to see?",
    "I'm here, Boss. What would you like to see?",
    "Yes, Boss? What would you like to see?",
    "Yes?",
    "Certainly.",
    "Certainly. Opening that view.",
    "Hello. I am Metternich. What would you like to see?",
    "Hello. I'm Metternich. What would you like to see?",
    "Yes, I'm listening.",
    "Yes. What would you like to see?",
    "Of course. Let's take a look.",
    "Certainly. Here you are.",
    "Right away.",
    "Of course.",
    "Done.",
    "Opening the selected race.",
    "Microphone off.",
    "Please choose one of the matching races.",
    "I could not find that view. Please try a more specific command.",
)
_voice = None
_lock = threading.Lock()


def pronunciation_text(text: str) -> str:
    # Piper's explicit phoneme blocks avoid the German "ch" sound. The user
    # requested the American name pronunciation, MEH-ter-nik /ˈmɛtərnɪk/,
    # independently of the selected narrator voice for the rest of the reply.
    return re.sub(r"\bMetternich\b", "[[mˈɛtɚnɪk]]", text, flags=re.IGNORECASE)


def prepared_path(text):
    # Key by spoken input so pronunciation changes cannot reuse stale audio.
    spoken = engine() + "\0" + SPEECH_STYLE + "\0" + pronunciation_text(text)
    return VOICE_DIR / "prepared" / (hashlib.sha256(spoken.encode("utf-8")).hexdigest() + ".wav")


def engine():
    folder = VOICE_DIR / "kokoro"
    if importlib.util.find_spec("kokoro_onnx") and all((folder / name).is_file() for name in ("kokoro-v1.0.int8.onnx", "voices-v1.0.bin")):
        return "kokoro-am-michael-v1"
    return "piper-northern-male"


def available():
    if engine().startswith("kokoro"):
        return True
    return bool(importlib.util.find_spec("piper") and (VOICE_DIR / MODEL).is_file() and (VOICE_DIR / (MODEL + ".json")).is_file())


@lru_cache(maxsize=16)
def synthesize(text: str) -> bytes:
    """Called in a worker thread. A short bounded cache keeps greetings cheap."""
    global _voice
    if not available():
        raise RuntimeError("Local voice is not installed")
    if text in PREPARED_PHRASES:
        path = prepared_path(text)
        if path.is_file() and path.stat().st_size < 6_000_000:
            data = path.read_bytes()
            if data.startswith(b"RIFF"):
                return data
    with _lock:
        if engine().startswith("kokoro"):
            # The laptop is memory constrained. Release the inference process
            # after each uncached phrase; ordinary replies use prepared WAVs.
            flags = subprocess.CREATE_NO_WINDOW | subprocess.BELOW_NORMAL_PRIORITY_CLASS if os.name == "nt" else 0
            process = subprocess.run(
                [sys.executable, "-B", "-m", "app.services.metternich_natural_voice"],
                input=json.dumps({"text": text}).encode("utf-8"), capture_output=True,
                cwd=Path(__file__).resolve().parents[2], timeout=60, creationflags=flags,
            )
            if process.returncode or not process.stdout.startswith(b"RIFF") or len(process.stdout) > 6_000_000:
                raise RuntimeError("Natural speech could not be generated")
            return process.stdout
        if _voice is None:
            import onnxruntime
            from piper import PiperVoice
            from piper.config import PiperConfig

            options = onnxruntime.SessionOptions()
            options.intra_op_num_threads = 1
            options.inter_op_num_threads = 1
            config = json.loads((VOICE_DIR / (MODEL + ".json")).read_text(encoding="utf-8"))
            session = onnxruntime.InferenceSession(str(VOICE_DIR / MODEL), sess_options=options, providers=["CPUExecutionProvider"])
            voice_config = PiperConfig.from_dict(config)
            # Mildly brisker delivery and natural duration variation, retaining
            # the same British male identity and its normal pitch.
            voice_config.length_scale = 0.96
            voice_config.noise_scale = 0.70
            voice_config.noise_w_scale = 0.85
            _voice = PiperVoice(session=session, config=voice_config, download_dir=VOICE_DIR)
        buf = io.BytesIO()
        with wave.open(buf, "wb") as wav:
            _voice.synthesize_wav(pronunciation_text(text), wav)
        return buf.getvalue()

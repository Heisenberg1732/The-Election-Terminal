"""Short-lived CPU voice worker; never keeps a model in the results server."""

from __future__ import annotations

import io
import json
from pathlib import Path
import re
import sys
import wave

from app.services import metternich_voice_profile as profile


def render(text: str) -> bytes:
    import numpy as np
    import onnxruntime as ort
    from kokoro_onnx import Kokoro

    folder = Path(__file__).resolve().parents[2] / "data/metternich/kokoro"
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    options.inter_op_num_threads = 1
    options.enable_mem_pattern = False
    session = ort.InferenceSession(str(folder / "kokoro-v1.0.int8.onnx"), sess_options=options, providers=["CPUExecutionProvider"])
    voice = Kokoro.from_session(session, str(folder / "voices-v1.0.bin"))
    parts = re.split(r"(\bMetternich\b)", text, flags=re.I)
    phonemes = " ".join("mˈɛtəɹnɪk" if re.fullmatch("Metternich", part, re.I) else voice.tokenizer.phonemize(part, lang=profile.LOCAL_LANGUAGE) for part in parts if part.strip())
    # Long utterances create large intermediate tensors. Short word-boundary
    # windows keep peak memory modest on the 16 GB election laptop.
    chunks = []
    chunk = ""
    for word in phonemes.split():
        if chunk and len(chunk) + len(word) > 240:
            chunks.append(chunk)
            chunk = ""
        chunk = (chunk + " " + word).strip()
        if len(chunk) >= 80 and re.search(r"[.!?;:]$", word):
            chunks.append(chunk)
            chunk = ""
    if chunk:
        chunks.append(chunk)
    buffers = []
    for index, chunk in enumerate(chunks):
        part, rate = voice.create(chunk, voice=profile.LOCAL_VOICE, lang=profile.LOCAL_LANGUAGE, speed=profile.LOCAL_SPEED, is_phonemes=True)
        buffers.append(part)
        if index < len(chunks) - 1:
            buffers.append(np.zeros(int(rate * (0.16 if re.search(r"[.!?;:]$", chunk) else 0.035)), dtype=np.float32))
    if not buffers:
        raise ValueError("No speech to generate")
    audio = np.concatenate(buffers)
    pcm = (np.clip(audio, -1, 1) * 32767).astype("<i2")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm.tobytes())
    return output.getvalue()


if __name__ == "__main__":
    payload = json.loads(sys.stdin.buffer.read(8000))
    text = payload.get("text")
    if not isinstance(text, str) or not 1 <= len(text) <= 600:
        raise ValueError("Speech requires 1–600 characters")
    sys.stdout.buffer.write(render(text))

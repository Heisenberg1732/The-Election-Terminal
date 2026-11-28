"""Install checksum-pinned Kokoro voice assets, then prepare the common replies."""

from __future__ import annotations

import hashlib
from pathlib import Path
import sys

import httpx

ROOT = Path(__file__).resolve().parents[1]
BASE = "https://github.com/thewh1teagle/kokoro-onnx/releases/download/model-files-v1.0/"
FILES = {
    "kokoro-v1.0.int8.onnx": "6e742170d309016e5891a994e1ce1559c702a2ccd0075e67ef7157974f6406cb",
    "voices-v1.0.bin": "bca610b8308e8d99f32e6fe4197e7ec01679264efed0cac9140fe9c29f1fbf7d",
}


def main():
    folder = ROOT / "data/metternich/kokoro"
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        for name, expected in FILES.items():
            path = folder / name
            if not path.exists() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
                temp = path.with_suffix(path.suffix + ".download")
                digest = hashlib.sha256()
                size = 0
                try:
                    with client.stream("GET", BASE + name) as response:
                        response.raise_for_status()
                        with temp.open("wb") as target:
                            for chunk in response.iter_bytes(1024 * 1024):
                                size += len(chunk)
                                if size > 120_000_000:
                                    raise ValueError("Unexpected model size")
                                target.write(chunk)
                                digest.update(chunk)
                    if digest.hexdigest() != expected:
                        raise ValueError("Voice asset checksum mismatch")
                    temp.replace(path)
                finally:
                    temp.unlink(missing_ok=True)
            print("Verified:", name, flush=True)
        license_response = client.get("https://www.apache.org/licenses/LICENSE-2.0.txt")
        license_response.raise_for_status()
        (folder / "LICENSE").write_text(license_response.text, encoding="utf-8")
    (folder / "ATTRIBUTION.txt").write_text(
        "Kokoro-82M v1.0, hexgrad, Apache-2.0. American male voice: am_michael.\n"
        "https://huggingface.co/hexgrad/Kokoro-82M\n"
        "ONNX conversion/runtime: https://github.com/thewh1teagle/kokoro-onnx (MIT).\n"
        "Phonemization uses eSpeak NG (GPL-3.0), distributed by espeakng-loader.\n"
        f"Pinned ONNX release: {BASE}\n",
        encoding="utf-8",
    )
    sys.path.insert(0, str(ROOT))
    from app.services import metternich_speech as speech

    (speech.VOICE_DIR / "prepared").mkdir(exist_ok=True)
    for text in sorted(speech.PREPARED_PHRASES, key=len):
        path = speech.prepared_path(text)
        if not path.exists():
            path.write_bytes(speech.synthesize(text))
        print("Prepared:", text, flush=True)


if __name__ == "__main__":
    main()

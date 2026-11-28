"""Download the optional, checksum-pinned British male voice into ignored data/.

Install requirements-assistant.txt first. This never installs a Windows voice,
enables a microphone, or starts a listener. Model/dataset: CC-BY-SA 4.0.
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[1]
VOICE = "en_GB-northern_english_male-medium"
REVISION = "e7229f7d33a10e145e109b886d661984201ac3c4"
BASE = f"https://huggingface.co/rhasspy/piper-voices/resolve/{REVISION}/en/en_GB/northern_english_male/medium/"
FILES = {
    VOICE + ".onnx": "57a219ae8e638873db7d18893304be5069c42868f392bb95c3ff17f0690d0689",
    VOICE + ".onnx.json": "69557ed3d974463453e9b0c09dd99a7ed0e52b8b87b64b357dbeeb2540a97d47",
}


def main():
    folder = ROOT / "data/metternich"
    folder.mkdir(parents=True, exist_ok=True)
    with httpx.Client(timeout=120, follow_redirects=True) as client:
        for name, expected in FILES.items():
            target = folder / name
            if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest() == expected:
                print("Already verified:", name)
                continue
            temp = target.with_suffix(target.suffix + ".download")
            digest = hashlib.sha256()
            size = 0
            try:
                with client.stream("GET", BASE + name) as response:
                    response.raise_for_status()
                    with temp.open("wb") as stream:
                        for chunk in response.iter_bytes(1024 * 1024):
                            size += len(chunk)
                            if size > 70_000_000:
                                raise ValueError("Voice download exceeds the expected size")
                            digest.update(chunk)
                            stream.write(chunk)
                if digest.hexdigest() != expected:
                    raise ValueError("Voice checksum mismatch; incomplete or changed download")
                temp.replace(target)
                print("Downloaded and verified:", name, size, "bytes")
            finally:
                temp.unlink(missing_ok=True)
        card = client.get(BASE + "MODEL_CARD")
        card.raise_for_status()
        (folder / "MODEL_CARD").write_text(card.text, encoding="utf-8")
    (folder / "ATTRIBUTION.txt").write_text(
        "Piper en_GB-northern_english_male-medium\n"
        "Voice dataset: Northern English male, OpenSLR 83, https://www.openslr.org/83/\n"
        "Dataset license: CC-BY-SA 4.0 International, https://creativecommons.org/licenses/by-sa/4.0/\n"
        f"Model: {BASE}\nPiper engine: https://github.com/OHF-Voice/piper1-gpl (GPL-3.0).\n",
        encoding="utf-8",
    )
    # Prepare the common prompts once, outside the running results server.
    # The wake acknowledgement can then play without loading an inference model.
    sys.path.insert(0, str(ROOT))
    from app.services import metternich_speech

    (folder / "prepared").mkdir(exist_ok=True)
    for text in metternich_speech.PREPARED_PHRASES:
        path = metternich_speech.prepared_path(text)
        if not path.exists():
            path.write_bytes(metternich_speech.synthesize(text))
        print("Prepared:", text, flush=True)


if __name__ == "__main__":
    main()

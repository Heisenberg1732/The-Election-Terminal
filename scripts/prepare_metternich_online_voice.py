"""Prepare stock American narrator greetings; no user recordings or paid API."""
from pathlib import Path
import sys
import time

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from app.services import metternich_online_voice as voice  # noqa: E402


if __name__ == '__main__':
    phrases = (
        'Yes, Boss?', "Yes, Boss. I'm listening.", 'What can I do for you, Boss?',
        "Of course, Boss. Let's take a look.", 'Certainly, Boss. Here you are.', 'Right away, Boss.',
        'Of course, Boss.', 'Certainly, Boss.', 'Done, Boss.',
        "Hello, Boss. I'm Metternich. What would you like to see?",
    )
    for text in phrases:
        start=time.perf_counter()
        audio=voice.synthesize(text)
        print(f'{len(audio)} bytes / {time.perf_counter()-start:.2f}s: {text}',flush=True)

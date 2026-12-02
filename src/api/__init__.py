import sys
from pathlib import Path

# The midi library is imported from its source in python-midi/src rather than installed. FastAPI
# Cloud installs dependencies before it copies the code, so a package built from this repo fails
# there. This package's __init__ runs before any of its modules, so `import midi` finds the source
# in every module, src.agent's included.
_MIDI_SRC = str(Path(__file__).resolve().parents[2] / "python-midi" / "src")
if _MIDI_SRC not in sys.path:
    sys.path.insert(0, _MIDI_SRC)

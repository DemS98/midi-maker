"""Render a MIDI file to audio (wav, mp3 or ogg) that sounds like the web UI's MIDI playback.

The web UI plays MIDI with html-midi-player: Magenta.js's SoundFontPlayer on Tone.js, with the SGM+
SoundFont. This module mixes the same recordings offline, the way that player does (Magenta.js 1.23.1
`Instrument.playNote`, on Tone.js 14.7):

- A note plays the recording for its instrument (its channel's GM program, or the drum kit on channel 9),
  its pitch, and the recorded velocity nearest to its own. Velocity only picks the recording; it is not
  applied as a gain.
- A recording is `durationSeconds` of held note followed by `releaseSeconds` of release. A note shorter
  than `durationSeconds` plays the recording at full level until FADE after its note-off, then fades it
  out linearly over FADE, and the recording's release part starts at the note-off. A longer note, or any
  note of a percussive instrument, plays the whole recording.
- A note whose instrument or pitch the SoundFont doesn't have is silent.

The recordings are mp3 files. On first use they are downloaded from the URL the browser loads them from,
and cached on disk. ffmpeg decodes them, and also encodes mp3 and ogg.
"""
import functools
import json
import os
import shutil
import subprocess
import tempfile
import urllib.request
import wave
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO, Literal

import midi
import numpy as np

from ..errors import MidiReadError

AudioFormat = Literal["mp3", "ogg", "wav"]

MEDIA_TYPES: dict[AudioFormat, str] = {"mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav"}

SAMPLE_RATE = 44_100
CHANNELS = 2  # the SoundFont's recordings are stereo
_FFMPEG_CODECS: dict[AudioFormat, list[str]] = {
    "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "5"],
}
_PERCUSSION_CHANNEL = 9
_DEFAULT_MPQN = 500_000  # 120 BPM, the MIDI default until the first tempo event

# The SoundFont <midi-player sound-font> uses by default (html-midi-player's DEFAULT_SOUNDFONT).
SOUNDFONT_URL = "https://storage.googleapis.com/magentadata/js/soundfonts/sgm_plus"
_FADE_SECONDS = 0.1  # Magenta's Instrument.FADE_SECONDS
_MIDI_VELOCITIES = 128  # Magenta's MIDI_VELOCITIES
_PEAK = 0.89  # -1 dBFS: the ceiling for a mix that would otherwise clip
_DOWNLOAD_TIMEOUT = 30  # seconds per file
_DECODERS = 8  # ffmpeg processes decoding recordings at once


@dataclass(frozen=True)
class _Note:
    start: float  # seconds
    end: float  # seconds
    pitch: int
    velocity: int  # 1-127
    instrument: str  # key of soundfont.json's "instruments": a GM program number, or "drums"


@dataclass(frozen=True)
class _Instrument:
    """One instrument's instrument.json."""

    name: str  # also its directory in the SoundFont
    min_pitch: int
    max_pitch: int
    duration: float  # seconds of held note at the start of each recording, before the release
    percussive: bool
    velocities: tuple[int, ...] | None  # the recorded velocities; None if each pitch has one recording

    def recording(self, pitch: int, velocity: int) -> str:
        """Path, within the SoundFont, of the recording for a note."""
        if self.velocities is None:
            return f"{self.name}/p{pitch}.mp3"
        # Magenta reads velocity from @tonejs/midi as floor(velocity / 127 * 128), then takes the
        # nearest recorded velocity; of two equally near, the first listed.
        velocity = velocity * _MIDI_VELOCITIES // 127
        nearest = min(self.velocities, key=lambda recorded: abs(recorded - velocity))
        return f"{self.name}/p{pitch}_v{nearest}.mp3"


def render_audio(midi_file: BinaryIO, fmt: AudioFormat, output: str) -> None:
    """
    Render a MIDI file with the SGM+ SoundFont and write it to `output` as `fmt`.

    Raises:
        MidiReadError: The file is not valid MIDI, or has no notes.
        RuntimeError: ffmpeg is not installed, or a SoundFont file couldn't be downloaded.
        subprocess.CalledProcessError: ffmpeg failed to decode or encode.
    """
    notes = _read_notes(midi_file)
    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError("ffmpeg is needed to decode the SoundFont's recordings")
    pcm = _to_pcm(_mix(notes, ffmpeg))

    if fmt == "wav":
        with wave.open(output, "wb") as wav:
            wav.setnchannels(CHANNELS)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(pcm)
        return

    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error",
         "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", str(CHANNELS), "-i", "pipe:0",
         *_FFMPEG_CODECS[fmt], "-f", fmt, output],
        input=pcm, capture_output=True, check=True,
    )


def _read_notes(midi_file: BinaryIO) -> list[_Note]:
    try:
        pattern = midi.read_midifile(midi_file)
    except Exception as error:
        raise MidiReadError("Not a readable MIDI file") from error
    if not 0 < pattern.resolution < 0x8000:
        raise MidiReadError("MIDI files with SMPTE timing are not supported")

    pattern.make_ticks_abs()
    # Programs belong to channels, not tracks, so walk the events of every track in time order.
    # A program change applies to notes starting on its own tick. (The browser takes each track's
    # last program change for the whole track instead; the two agree on this app's MIDI files,
    # which set one program per track at tick 0.)
    events = sorted(
        (event for track in pattern for event in track),
        key=lambda event: (event.tick, not isinstance(event, midi.ProgramChangeEvent)),
    )
    to_seconds = _tempo_map(pattern.resolution, [e for e in events if isinstance(e, midi.SetTempoEvent)])

    programs = [0] * 16
    held: dict[tuple[int, int], list[tuple[int, int, int]]] = {}  # (channel, pitch) -> [(tick, velocity, program)]
    spans: list[tuple[int, int, int, int, int, int]] = []  # (start, end, channel, pitch, velocity, program)
    for event in events:
        if isinstance(event, midi.ProgramChangeEvent):
            programs[event.channel] = event.value
        elif isinstance(event, midi.NoteOnEvent) and event.velocity > 0:
            held.setdefault((event.channel, event.pitch), []).append((event.tick, event.velocity, programs[event.channel]))
        elif isinstance(event, (midi.NoteOnEvent, midi.NoteOffEvent)) and held.get((event.channel, event.pitch)):
            # A note-on with velocity 0 is a note-off. Overlapping notes on one pitch end first-in, first-out.
            start, velocity, program = held[(event.channel, event.pitch)].pop(0)
            spans.append((start, event.tick, event.channel, event.pitch, velocity, program))

    # Notes that are never switched off ring until the last event.
    last_tick = events[-1].tick if events else 0
    for (channel, pitch), starts in held.items():
        spans.extend((start, last_tick, channel, pitch, velocity, program) for start, velocity, program in starts)

    if not spans:
        raise MidiReadError("The MIDI file has no notes")

    times = to_seconds(np.array([(start, end) for start, end, *_ in spans], dtype=np.float64))
    return [
        _Note(start, end, pitch, velocity, "drums" if channel == _PERCUSSION_CHANNEL else str(program))
        for (start, end), (_, _, channel, pitch, velocity, program) in zip(times.tolist(), spans)
    ]


def _tempo_map(resolution: int, tempos: list[midi.SetTempoEvent]) -> Callable[[np.ndarray], np.ndarray]:
    """Return a function that converts absolute ticks to seconds, following every tempo change."""
    changes = [(0, _DEFAULT_MPQN)] + [(event.tick, event.mpqn) for event in tempos]
    ticks = np.array([tick for tick, _ in changes], dtype=np.float64)
    seconds_per_tick = np.array([mpqn for _, mpqn in changes], dtype=np.float64) / 1e6 / resolution
    seconds_at = np.concatenate(([0.0], np.cumsum(np.diff(ticks) * seconds_per_tick[:-1])))

    def to_seconds(tick: np.ndarray) -> np.ndarray:
        # side="right": of several tempo events on one tick, the last one wins.
        i = np.searchsorted(ticks, tick, side="right") - 1
        return seconds_at[i] + (tick - ticks[i]) * seconds_per_tick[i]

    return to_seconds


def _mix(notes: list[_Note], ffmpeg: str) -> np.ndarray:
    """Mix all notes into one float buffer of shape (frames, CHANNELS) at SAMPLE_RATE."""
    playing: list[tuple[_Note, _Instrument, str]] = []  # (note, its instrument, its recording)
    for note in notes:
        name = _instrument_names().get(note.instrument)
        if name is None:
            continue
        instrument = _instrument(name)
        if instrument.min_pitch <= note.pitch <= instrument.max_pitch:
            playing.append((note, instrument, instrument.recording(note.pitch, note.velocity)))

    recordings = _load_recordings(sorted({recording for *_, recording in playing}), ffmpeg)

    fade = round(_FADE_SECONDS * SAMPLE_RATE)
    fade_out = np.linspace(1, 0, fade, endpoint=False, dtype=np.float32)[:, None]
    # The frames are views of the recordings, and the fade is applied as they are added to the mix,
    # so the parts take no memory of their own: a copy per note would grow with the summed length of
    # all the notes, which is several times the length of the piece.
    parts: list[tuple[int, np.ndarray, int]] = []  # (first frame, frames to add, frames at their end to fade out)
    for note, instrument, recording in playing:
        samples = recordings[recording]
        first = round(note.start * SAMPLE_RATE)
        if instrument.percussive or note.end - note.start >= instrument.duration:
            parts.append((first, samples, 0))
            continue
        # Full level until FADE after the note-off, then a linear fade over FADE...
        held = round((note.end - note.start + _FADE_SECONDS) * SAMPLE_RATE)
        body = samples[:held + fade]
        # The fade is shorter than FADE, or empty, if the recording ends first.
        parts.append((first, body, max(len(body) - held, 0)))
        # ...while the recording's release part starts at the note-off.
        parts.append((round(note.end * SAMPLE_RATE), samples[round(instrument.duration * SAMPLE_RATE):], 0))

    mix = np.zeros((max((first + len(part) for first, part, _ in parts), default=0), CHANNELS), dtype=np.float32)
    for first, part, faded in parts:
        full = len(part) - faded
        mix[first:first + full] += part[:full]
        if faded:
            mix[first + full:first + len(part)] += part[full:] * fade_out[:faded]
    return mix


def _cache_dir() -> Path:
    # Read on each call rather than at import: .env is loaded when src.agent is imported, after this module.
    if configured := os.getenv("MIDI_API_SOUNDFONT_CACHE"):
        return Path(configured)
    return Path(os.getenv("XDG_CACHE_HOME") or Path.home() / ".cache") / "midi-maker" / "sgm_plus"


def _fetch(path: str) -> Path:
    """The SoundFont file at `path` (relative to its root), downloaded into the cache on first use."""
    local = _cache_dir() / path
    if local.exists():
        return local

    url = f"{SOUNDFONT_URL}/{path}"
    try:
        with urllib.request.urlopen(url, timeout=_DOWNLOAD_TIMEOUT) as response:
            data = response.read()
    except OSError as error:  # urllib's errors are OSErrors
        raise RuntimeError(f"Couldn't download {url}: {error}") from error

    # Write to a temp file and rename it, so a conversion running alongside never reads half a file.
    local.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=local.parent, prefix=f".{local.name}.", delete=False) as tmp:
        tmp.write(data)
    Path(tmp.name).replace(local)
    return local


@functools.cache
def _instrument_names() -> dict[str, str]:
    """soundfont.json's "instruments": GM program number (as a string) or "drums" -> instrument name."""
    return json.loads(_fetch("soundfont.json").read_text())["instruments"]


@functools.cache
def _instrument(name: str) -> _Instrument:
    info = json.loads(_fetch(f"{name}/instrument.json").read_text())
    return _Instrument(
        name=name,
        min_pitch=info["minPitch"],
        max_pitch=info["maxPitch"],
        duration=info["durationSeconds"],
        percussive=info["percussive"],
        velocities=tuple(info["velocities"]) if info.get("velocities") else None,
    )


def _load_recordings(paths: list[str], ffmpeg: str) -> dict[str, np.ndarray]:
    """Download (or read from the cache) and decode each recording, several at once."""
    def load(path: str) -> np.ndarray:
        decoded = subprocess.run(
            [ffmpeg, "-loglevel", "error", "-i", str(_fetch(path)),
             "-f", "f32le", "-ac", str(CHANNELS), "-ar", str(SAMPLE_RATE), "pipe:1"],
            capture_output=True, check=True,
        )
        return np.frombuffer(decoded.stdout, dtype="<f4").reshape(-1, CHANNELS)

    with ThreadPoolExecutor(max_workers=_DECODERS) as pool:
        return dict(zip(paths, pool.map(load, paths)))


def _to_pcm(mix: np.ndarray) -> bytes:
    """
    Convert to interleaved 16-bit little-endian PCM.

    The level is the browser's, which doesn't normalize. The difference is that a mix that would clip
    there is scaled down here to peak at -1 dBFS.
    """
    peak = float(np.abs(mix).max(initial=0))
    if peak > _PEAK:
        mix = mix * (_PEAK / peak)
    return (mix * 32767).astype("<i2").tobytes()

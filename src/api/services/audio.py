"""Render a MIDI file to audio (wav, mp3 or ogg) with a small additive synthesizer.

There is no soundfont or synth library: every note is a sum of harmonics shaped by an envelope,
with one timbre per General MIDI instrument family. WAV is written with the standard library;
mp3 and ogg are encoded by the ffmpeg binary.
"""
import shutil
import subprocess
import wave
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO, Literal

import midi
import numpy as np

from errors import MidiReadError

AudioFormat = Literal["mp3", "ogg", "wav"]

MEDIA_TYPES: dict[AudioFormat, str] = {"mp3": "audio/mpeg", "ogg": "audio/ogg", "wav": "audio/wav"}

SAMPLE_RATE = 44_100
_FFMPEG_CODECS: dict[AudioFormat, list[str]] = {
    "mp3": ["-c:a", "libmp3lame", "-q:a", "2"],
    "ogg": ["-c:a", "libvorbis", "-q:a", "5"],
}
_PERCUSSION_CHANNEL = 9
_DEFAULT_MPQN = 500_000  # 120 BPM, the MIDI default until the first tempo event


@dataclass(frozen=True)
class _Timbre:
    harmonics: tuple[float, ...]  # amplitude of the 1st, 2nd, 3rd... partial
    attack: float  # seconds to reach full level
    decay: float  # time constant, in seconds, of the fall from full level to `sustain` (at middle C)
    sustain: float  # level held while the key is down; 0 for struck and plucked sounds
    release: float  # seconds to fade out after the note-off
    damping: float  # extra decay rate per partial number, so high partials die first (struck sounds)

    @property
    def release_samples(self) -> int:
        return int(self.release * SAMPLE_RATE)


_SAW = tuple(1 / k for k in range(1, 11))
_PIANO = _Timbre((1, 0.6, 0.35, 0.25, 0.15, 0.1, 0.05, 0.03), attack=0.005, decay=1.2, sustain=0, release=0.25, damping=1.5)
_MALLET = _Timbre((1, 0, 0.3, 0, 0.1), attack=0.002, decay=0.6, sustain=0, release=0.3, damping=3)
_ORGAN = _Timbre((1, 0.9, 0.5, 0.6, 0.2, 0.3, 0, 0.2), attack=0.01, decay=0.1, sustain=1, release=0.05, damping=0)
_PLUCKED = _Timbre((1, 0.5, 0.4, 0.2, 0.15, 0.1), attack=0.003, decay=0.8, sustain=0, release=0.1, damping=2.5)
_BOWED = _Timbre(_SAW, attack=0.08, decay=0.3, sustain=0.8, release=0.2, damping=0)
_BRASS = _Timbre(_SAW[:8], attack=0.04, decay=0.2, sustain=0.8, release=0.1, damping=0)
_REED = _Timbre((1, 0.05, 0.6, 0.05, 0.35, 0.05, 0.2, 0.05, 0.1), attack=0.03, decay=0.2, sustain=0.85, release=0.08, damping=0)
_PIPE = _Timbre((1, 0.15, 0.05), attack=0.05, decay=0.2, sustain=0.9, release=0.1, damping=0)

# Indexed by GM family (program // 8): piano, chromatic percussion, organ, guitar, bass, strings,
# ensemble, brass, reed, pipe, synth lead, synth pad, synth effects, ethnic, percussive, sound effects.
_TIMBRES = (
    _PIANO, _MALLET, _ORGAN, _PLUCKED, _PLUCKED, _BOWED, _BOWED, _BRASS,
    _REED, _PIPE, _BRASS, _BOWED, _BOWED, _PLUCKED, _MALLET, _BOWED,
)


@dataclass(frozen=True)
class _Note:
    start: float  # seconds
    end: float  # seconds
    pitch: int
    velocity: int
    timbre: _Timbre | None  # None on the percussion channel


def render_audio(midi_file: BinaryIO, fmt: AudioFormat, output: str) -> None:
    """
    Synthesize a MIDI file and write it to `output` as `fmt`.

    Raises:
        MidiReadError: The file is not valid MIDI, or has no notes.
        RuntimeError: ffmpeg, needed for mp3 and ogg, is not installed.
        subprocess.CalledProcessError: ffmpeg failed to encode.
    """
    pcm = _to_pcm(_synthesize(_read_notes(midi_file)))

    if fmt == "wav":
        with wave.open(output, "wb") as wav:
            wav.setnchannels(1)
            wav.setsampwidth(2)
            wav.setframerate(SAMPLE_RATE)
            wav.writeframes(pcm)
        return

    ffmpeg = shutil.which("ffmpeg")
    if ffmpeg is None:
        raise RuntimeError(f"ffmpeg is needed to encode {fmt}")
    subprocess.run(
        [ffmpeg, "-y", "-loglevel", "error",
         "-f", "s16le", "-ar", str(SAMPLE_RATE), "-ac", "1", "-i", "pipe:0",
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
    # A program change applies to notes starting on its own tick.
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
        _Note(start, end, pitch, velocity, None if channel == _PERCUSSION_CHANNEL else _TIMBRES[program // 8])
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


def _synthesize(notes: list[_Note]) -> np.ndarray:
    """Mix all notes into one mono float buffer at SAMPLE_RATE."""
    hit = _drum_hit()
    placed: list[tuple[int, int, _Note]] = []  # (first sample, sounding samples, note)
    tone_lengths: dict[tuple[_Timbre, int], int] = {}
    total = 0
    for note in notes:
        first = round(note.start * SAMPLE_RATE)
        sounding = max(round(note.end * SAMPLE_RATE) - first, 0)
        placed.append((first, sounding, note))
        if note.timbre is None:
            total = max(total, first + hit.size)
        else:
            length = sounding + note.timbre.release_samples
            key = (note.timbre, note.pitch)
            tone_lengths[key] = max(tone_lengths.get(key, 0), length)
            total = max(total, first + length)

    # A tone depends only on timbre and pitch, so render each once, as long as its longest note.
    tones = {key: _tone(*key, length) for key, length in tone_lengths.items()}

    mix = np.zeros(total, dtype=np.float32)
    for first, sounding, note in placed:
        if note.timbre is None:
            samples = hit
        else:
            release = note.timbre.release_samples
            samples = tones[(note.timbre, note.pitch)][:sounding + release].copy()
            samples[sounding:] *= np.linspace(1, 0, release, dtype=np.float32)
        mix[first:first + samples.size] += samples * (note.velocity / 127) ** 2
    return mix


def _tone(timbre: _Timbre, pitch: int, length: int) -> np.ndarray:
    """A note held for `length` samples: harmonics times the attack/decay envelope, without release."""
    t = np.arange(length, dtype=np.float64) / SAMPLE_RATE
    freq = 440 * 2 ** ((pitch - 69) / 12)
    out = np.zeros(length, dtype=np.float64)
    for k, amplitude in enumerate(timbre.harmonics, start=1):
        if k * freq >= SAMPLE_RATE / 2:  # above Nyquist it would alias
            break
        if amplitude:
            partial = amplitude * np.sin(2 * np.pi * k * freq * t)
            if timbre.damping:
                partial *= np.exp(-timbre.damping * (k - 1) * t)
            out += partial

    decay = timbre.decay * 2 ** ((60 - pitch) / 24)  # low notes ring longer
    out *= np.minimum(1, t / timbre.attack) * (timbre.sustain + (1 - timbre.sustain) * np.exp(-t / decay))
    out /= np.sqrt(np.sum(np.square(timbre.harmonics)))  # similar loudness across timbres
    return out.astype(np.float32)


def _drum_hit() -> np.ndarray:
    """A short burst of decaying noise, played for every note on the percussion channel."""
    t = np.arange(int(0.3 * SAMPLE_RATE)) / SAMPLE_RATE
    noise = np.random.default_rng(0).uniform(-1, 1, t.size)
    return (0.5 * noise * np.exp(-t / 0.05)).astype(np.float32)


def _to_pcm(mix: np.ndarray) -> bytes:
    """Normalize to -1 dBFS and convert to 16-bit little-endian PCM."""
    peak = float(np.abs(mix).max())
    if peak > 0:
        mix = mix * (0.89 / peak)
    return (mix * 32767).astype("<i2").tobytes()

"""Concert-hall stereo piano audio renderer (FluidSynth SF2 priority + physical resonance fallback) & MIDI/MP3 export."""
from __future__ import annotations

import logging
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import mido
import numpy as np
import soundfile as sf

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class AudioNoteEvent:
    """Single note event for concert-hall synthesis and MIDI export."""

    start_s: float
    duration_s: float
    pitch: int
    velocity: int
    una_corda_cc67: int = 0
    is_human: bool = True
    role: str = "melody"


@dataclass(slots=True)
class AudioPedalEvent:
    """Continuous pedal timeline event (CC#64 damper or CC#67 una corda)."""

    time_s: float
    cc: int
    value: int


def _midi_to_freq(pitch: int) -> float:
    return 440.0 * (2.0 ** ((pitch - 69) / 12.0))


def find_soundfont() -> Path | None:
    """Locate a SoundFont (.sf2) if configured or placed under data/soundfonts/."""
    env_sf2 = os.environ.get("STRATA_SF2_PATH", "").strip()
    if env_sf2 and Path(env_sf2).is_file():
        return Path(env_sf2)
    sf_dir = Path(__file__).resolve().parents[2] / "data" / "soundfonts"
    if sf_dir.exists():
        found = sorted(sf_dir.glob("*.sf2"))
        if found:
            return found[0]
    return None


def _build_damper_curve(
    pedal_events: list[AudioPedalEvent],
    n_samples: int,
    sample_rate: int,
) -> np.ndarray:
    """Build per-sample CC#64 damper curve (0.0..1.0) preserving repedaling dips."""
    curve = np.full(n_samples, 0.45, dtype=np.float32)
    cc64_events = sorted((e for e in pedal_events if e.cc == 64), key=lambda e: e.time_s)
    if not cc64_events:
        return curve
    cur_val = cc64_events[0].value / 127.0
    curve[:] = cur_val
    for ev in cc64_events:
        idx = max(0, min(n_samples - 1, int(ev.time_s * sample_rate)))
        curve[idx:] = max(0.0, min(1.0, ev.value / 127.0))
    return curve


def synthesize_concert_piano(
    notes: list[AudioNoteEvent],
    pedal_events: list[AudioPedalEvent] | None = None,
    *,
    sample_rate: int = 44100,
    tail_s: float = 2.4,
) -> np.ndarray:
    """Render stereo float32 concert piano audio with CC#64 repedaling and CC#67 una corda timbre."""
    if not notes:
        return np.zeros((sample_rate, 2), dtype=np.float32)

    pedal_list = pedal_events or []
    total_end_s = max(n.start_s + n.duration_s for n in notes) + tail_s
    n_samples = max(sample_rate, int(np.ceil(total_end_s * sample_rate)))
    stereo = np.zeros((n_samples, 2), dtype=np.float32)

    damper_curve = _build_damper_curve(pedal_list, n_samples, sample_rate)

    for ev in notes:
        start_idx = max(0, int(ev.start_s * sample_rate))
        if start_idx >= n_samples:
            continue

        f0 = _midi_to_freq(ev.pitch)
        vel_norm = max(0.08, min(1.0, ev.velocity / 127.0))
        una_norm = max(0.0, min(1.0, ev.una_corda_cc67 / 127.0))

        # Check damper lift point after key release for clean repedaling cut-off
        gate_end_idx = min(n_samples, int((ev.start_s + ev.duration_s) * sample_rate))
        effective_release_idx = gate_end_idx
        if gate_end_idx < n_samples:
            # While damper is pressed (>= 0.18), string keeps ringing; when damper lifts (< 0.18), damp rapidly
            post_damper = damper_curve[gate_end_idx:]
            lift_rel = np.argmax(post_damper < 0.18)
            if post_damper[0] >= 0.18 and lift_rel > 0:
                effective_release_idx = gate_end_idx + int(lift_rel)
            elif post_damper[0] >= 0.18 and np.all(post_damper >= 0.18):
                effective_release_idx = n_samples

        # Max audible buffer length for this voice
        max_ring_s = 4.2 - 2.2 * max(0.0, (ev.pitch - 21) / 87.0)
        voice_end_idx = min(n_samples, effective_release_idx + int(0.85 * sample_rate), start_idx + int((ev.duration_s + max_ring_s) * sample_rate))
        voice_len = max(128, voice_end_idx - start_idx)

        t = np.arange(voice_len, dtype=np.float32) / float(sample_rate)
        attack_s = 0.0038 + (0.0075 * una_norm) + (0.0015 if not ev.is_human else 0.0)
        attack_env = 1.0 - np.exp(-t / attack_s)

        # Register-dependent string decay
        base_decay = max(0.45, 3.8 - 2.35 * max(0.0, (ev.pitch - 21) / 87.0))
        decay_env = np.exp(-t / base_decay)

        # Apply rapid damper felt cut-off once key is up AND damper pedal is lifted
        rel_offset = max(1, effective_release_idx - start_idx)
        if rel_offset < voice_len:
            rel_t = np.maximum(0.0, t - (rel_offset / float(sample_rate)))
            local_damper = float(damper_curve[min(n_samples - 1, start_idx + rel_offset)])
            rel_tau = 0.055 if local_damper < 0.18 else (0.14 + 0.9 * local_damper)
            decay_env *= np.where(t > (rel_offset / float(sample_rate)), np.exp(-rel_t / rel_tau), 1.0)

        # Stiff-string inharmonic partials + una corda upper-harmonic attenuation
        b_inharm = 0.00018 * (2.0 ** ((ev.pitch - 60) / 24.0))
        brightness = (0.34 + 0.66 * vel_norm) * (1.0 - 0.55 * una_norm)
        wave = np.zeros(voice_len, dtype=np.float32)
        n_partials = 8 if f0 < 500 else (6 if f0 < 1200 else 4)
        for k in range(1, n_partials + 1):
            fk = f0 * k * np.sqrt(1.0 + b_inharm * (k * k))
            if fk >= sample_rate * 0.44:
                break
            amp = (brightness ** (k - 1)) / (k ** 1.22)
            p_decay = np.exp(-t * (0.32 * (k - 1)))
            wave += (amp * p_decay) * np.sin(2.0 * np.pi * fk * t)

        # Felt hammer attack transient (suppressed by una corda)
        thump = (
            (0.055 * vel_norm * (1.0 - 0.68 * una_norm))
            * np.sin(2.0 * np.pi * min(185.0, max(55.0, f0 * 0.5)) * t)
            * np.exp(-t / 0.016)
        )
        voice = (wave + thump) * attack_env * decay_env

        # Melody sings slightly forward relative to inner accompaniment
        gain = (0.22 * (vel_norm ** 1.18)) * (1.0 - 0.24 * una_norm)
        if ev.is_human:
            gain *= 1.18
        elif ev.role == "obligato":
            gain *= 1.04
        voice *= gain

        pan = max(-0.46, min(0.46, (ev.pitch - 60) / 48.0 * 0.40))
        gain_l = float(np.sqrt(0.5 * (1.0 - pan)))
        gain_r = float(np.sqrt(0.5 * (1.0 + pan)))

        take = min(voice_len, n_samples - start_idx)
        stereo[start_idx : start_idx + take, 0] += voice[:take] * gain_l
        stereo[start_idx : start_idx + take, 1] += voice[:take] * gain_r

    # Concert-hall stereo early reflections + smooth tail
    wet = np.zeros_like(stereo)
    taps = (
        (0.023, 0.21, 0),
        (0.037, 0.18, 1),
        (0.061, 0.15, 0),
        (0.089, 0.13, 1),
        (0.139, 0.09, 0),
        (0.193, 0.07, 1),
    )
    for delay_s, level, ch in taps:
        d_samp = int(delay_s * sample_rate)
        if d_samp < n_samples:
            wet[d_samp:, ch] += stereo[:-d_samp, 1 - ch] * level
            wet[d_samp:, 1 - ch] += stereo[:-d_samp, ch] * (level * 0.58)

    mixed = stereo + wet * 0.65
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.88:
        mixed = np.tanh(mixed / peak * 1.15) * 0.85
    elif peak > 0.05:
        mixed = mixed * min(1.8, 0.78 / peak)
    return mixed.astype(np.float32)


def export_midi(
    notes: list[AudioNoteEvent],
    pedal_events: list[AudioPedalEvent],
    output_path: Path,
    *,
    bpm: float = 76.0,
    include_ai: bool = True,
) -> Path:
    """Export human melody (Track 1) and optional AI accompaniment + pedals (Track 2) to SMF Type 1."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    mid = mido.MidiFile(type=1, ticks_per_beat=480)
    tempo_us = mido.bpm2tempo(max(40.0, min(180.0, bpm)))

    meta_track = mido.MidiTrack()
    meta_track.append(mido.MetaMessage("set_tempo", tempo=tempo_us, time=0))
    meta_track.append(mido.MetaMessage("end_of_track", time=0))
    mid.tracks.append(meta_track)

    def _to_ticks(sec: float) -> int:
        return max(0, round(mido.second2tick(max(0.0, sec), mid.ticks_per_beat, tempo_us)))

    def _build_track(msgs: list[tuple[int, mido.Message]], track_name: str) -> mido.MidiTrack:
        tr = mido.MidiTrack()
        tr.append(mido.MetaMessage("track_name", name=track_name, time=0))
        msgs.sort(key=lambda item: (item[0], 0 if item[1].type == "note_off" else 1))
        prev_tick = 0
        for abs_tick, msg in msgs:
            delta = max(0, abs_tick - prev_tick)
            tr.append(msg.copy(time=delta))
            prev_tick = abs_tick
        tr.append(mido.MetaMessage("end_of_track", time=240))
        return tr

    human_msgs: list[tuple[int, mido.Message]] = []
    ai_msgs: list[tuple[int, mido.Message]] = []

    for n in notes:
        t_on = _to_ticks(n.start_s)
        t_off = max(t_on + 24, _to_ticks(n.start_s + n.duration_s))
        vel = max(18, min(112, int(n.velocity)))
        pitch = max(21, min(108, int(n.pitch)))
        target = human_msgs if n.is_human else ai_msgs
        if n.is_human or include_ai:
            target.append((t_on, mido.Message("note_on", note=pitch, velocity=vel, time=0)))
            target.append((t_off, mido.Message("note_off", note=pitch, velocity=24, time=0)))

    if include_ai:
        for p in pedal_events:
            if p.cc in (64, 67):
                ai_msgs.append(
                    (
                        _to_ticks(p.time_s),
                        mido.Message("control_change", control=p.cc, value=max(0, min(127, int(p.value))), time=0),
                    )
                )

    mid.tracks.append(_build_track(human_msgs, "Human Solo Melody"))
    if include_ai and ai_msgs:
        mid.tracks.append(_build_track(ai_msgs, "AI Grand Accompaniment"))

    mid.save(str(output_path))
    return output_path


def render_midi_with_fluidsynth(midi_path: Path, sf2_path: Path, sample_rate: int = 44100) -> np.ndarray | None:
    """Attempt FluidSynth SF2 rendering to stereo float32 if fluidsynth CLI is installed."""
    fs_bin = shutil.which("fluidsynth")
    if not fs_bin or not sf2_path.is_file():
        return None
    with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
        wav_path = Path(tmp.name)
    try:
        subprocess.run(
            [fs_bin, "-ni", "-F", str(wav_path), "-r", str(sample_rate), str(sf2_path), str(midi_path)],
            check=True,
            capture_output=True,
            timeout=60,
        )
        data, sr = sf.read(str(wav_path), dtype="float32", always_2d=True)
        if sr != sample_rate:
            logger.debug("FluidSynth output sample rate %s differs from %s", sr, sample_rate)
        return data
    except (subprocess.SubprocessError, OSError, ValueError) as exc:
        logger.debug("FluidSynth render failed, falling back to physical model: %s", exc)
        return None
    finally:
        if wav_path.exists():
            wav_path.unlink()


def export_mp3(audio_stereo: np.ndarray, output_path: Path, sample_rate: int = 44100) -> Path:
    """Write stereo float32 audio buffer to MP3 via libsndfile/soundfile (or lameenc fallback)."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    clipped = np.clip(audio_stereo, -0.99, 0.99).astype(np.float32)
    try:
        sf.write(str(output_path), clipped, sample_rate, format="MP3")
    except (RuntimeError, ValueError, OSError):
        import lameenc  # type: ignore[import-untyped]

        pcm = (clipped * 32767.0).astype(np.int16)
        enc = lameenc.Encoder()
        enc.set_bit_rate(192)
        enc.set_in_sample_rate(sample_rate)
        enc.set_channels(2)
        enc.set_quality(2)
        mp3_bytes = enc.encode(pcm.tobytes()) + enc.flush()
        output_path.write_bytes(mp3_bytes)
    return output_path


def render_session_audio_and_midi(
    notes: list[AudioNoteEvent],
    pedal_events: list[AudioPedalEvent],
    *,
    midi_path: Path,
    mp3_path: Path,
    include_ai: bool = True,
    bpm: float = 76.0,
    sample_rate: int = 44100,
) -> tuple[Path, Path]:
    """Render both MIDI and MP3 for either Solo or Full mode, preferring SF2 if available."""
    filtered_notes = [n for n in notes if n.is_human or include_ai]
    filtered_pedals = pedal_events if include_ai else []

    export_midi(filtered_notes, filtered_pedals, midi_path, bpm=bpm, include_ai=include_ai)

    sf2 = find_soundfont()
    audio: np.ndarray | None = None
    if sf2 is not None:
        audio = render_midi_with_fluidsynth(midi_path, sf2, sample_rate=sample_rate)
    if audio is None:
        audio = synthesize_concert_piano(filtered_notes, filtered_pedals, sample_rate=sample_rate)
    export_mp3(audio, mp3_path, sample_rate=sample_rate)
    return midi_path, mp3_path

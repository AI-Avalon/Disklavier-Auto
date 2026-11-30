"""Concert-hall stereo piano synthesizer with continuous CC#64 damper & CC#67 una corda modeling."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import numpy as np
import soundfile as sf


@dataclass(slots=True)
class SynthNoteEvent:
    """Single note event for offline concert-hall rendering."""

    start_s: float
    duration_s: float
    pitch: int
    velocity: int
    damper_cc64: int = 50
    una_corda_cc67: int = 0
    is_human: bool = True


def _midi_to_freq(pitch: int) -> float:
    return 440.0 * (2.0 ** ((pitch - 69) / 12.0))


def synthesize_concert_piano(
    events: list[SynthNoteEvent],
    sample_rate: int = 44100,
    tail_s: float = 2.6,
) -> np.ndarray:
    """Render stereo float32 audio modeling stiff-string piano partials, CC#64 damper, and CC#67 una corda."""
    if not events:
        return np.zeros((sample_rate, 2), dtype=np.float32)

    total_end_s = max(e.start_s + e.duration_s for e in events) + tail_s
    n_samples = int(np.ceil(total_end_s * sample_rate))
    stereo = np.zeros((n_samples, 2), dtype=np.float32)

    for ev in events:
        f0 = _midi_to_freq(ev.pitch)
        vel_norm = max(0.08, min(1.0, ev.velocity / 127.0))
        damper_norm = max(0.0, min(1.0, ev.damper_cc64 / 127.0))
        una_norm = max(0.0, min(1.0, ev.una_corda_cc67 / 127.0))

        # Damper extends sustain; Una corda softens attack, cuts high harmonics, slightly lowers level
        sustain_ext = 0.25 + damper_norm * 1.95
        eff_dur = ev.duration_s + sustain_ext
        note_len = max(128, min(n_samples, int((eff_dur + 0.6) * sample_rate)))

        t = np.arange(note_len, dtype=np.float32) / float(sample_rate)
        attack_s = 0.004 + (0.006 * una_norm) + (0.002 if not ev.is_human else 0.0)
        attack_env = 1.0 - np.exp(-t / attack_s)

        # Register-dependent string decay + damper scaling
        base_decay = (3.4 - 2.1 * max(0.0, (ev.pitch - 21) / 87.0)) * (0.65 + 0.85 * damper_norm)
        decay_env = np.exp(-t / max(0.28, base_decay))

        # Release damping after key lift when damper is shallow
        gate_samples = int(ev.duration_s * sample_rate)
        if gate_samples < note_len:
            rel_t = np.maximum(0.0, t - ev.duration_s)
            rel_tau = 0.09 + 1.45 * damper_norm
            decay_env *= np.where(t > ev.duration_s, np.exp(-rel_t / rel_tau), 1.0)

        # Stiff-string inharmonicity + velocity-coupled brightness + una corda upper partial rolloff
        B_inharm = 0.00018 * (2.0 ** ((ev.pitch - 60) / 24.0))
        brightness = (0.35 + 0.65 * vel_norm) * (1.0 - 0.58 * una_norm)
        wave = np.zeros(note_len, dtype=np.float32)
        n_partials = 7 if f0 < 900 else 4
        for k in range(1, n_partials + 1):
            fk = f0 * k * np.sqrt(1.0 + B_inharm * (k * k))
            if fk >= sample_rate * 0.44:
                break
            amp = (brightness ** (k - 1)) / (k ** 1.25)
            # Extra high-partial decay speed
            p_decay = np.exp(-t * (0.35 * (k - 1)))
            wave += (amp * p_decay) * np.sin(2.0 * np.pi * fk * t)

        # Subtle felt hammer thump (softened by una corda)
        thump = (0.06 * vel_norm * (1.0 - 0.65 * una_norm)) * np.sin(2.0 * np.pi * min(190.0, f0 * 0.5) * t) * np.exp(-t / 0.018)
        voice = (wave + thump) * attack_env * decay_env

        gain = (0.24 * (vel_norm ** 1.2)) * (1.0 - 0.22 * una_norm)
        if ev.is_human:
            gain *= 1.12
        voice *= gain

        # Natural piano keyboard stereo pan (bass slightly left, treble slightly right)
        pan = max(-0.48, min(0.48, (ev.pitch - 60) / 48.0 * 0.42))
        gain_l = float(np.sqrt(0.5 * (1.0 - pan)))
        gain_r = float(np.sqrt(0.5 * (1.0 + pan)))

        start_idx = int(ev.start_s * sample_rate)
        end_idx = min(n_samples, start_idx + note_len)
        take = end_idx - start_idx
        if take > 0:
            stereo[start_idx:end_idx, 0] += voice[:take] * gain_l
            stereo[start_idx:end_idx, 1] += voice[:take] * gain_r

    # Subtle concert-hall stereo early reflections + tail reverb
    wet = np.zeros_like(stereo)
    taps = ((0.023, 0.22, 0), (0.037, 0.19, 1), (0.061, 0.15, 0), (0.089, 0.13, 1), (0.143, 0.09, 0), (0.191, 0.07, 1))
    for delay_s, level, ch in taps:
        d_samp = int(delay_s * sample_rate)
        if d_samp < n_samples:
            wet[d_samp:, ch] += stereo[:-d_samp, 1 - ch] * level
            wet[d_samp:, 1 - ch] += stereo[:-d_samp, ch] * (level * 0.6)

    mixed = stereo + wet * 0.68
    # Soft tanh limiting to avoid any digital clipping while preserving dynamics
    peak = float(np.max(np.abs(mixed)))
    if peak > 0.88:
        mixed = np.tanh(mixed / peak * 1.15) * 0.85
    return mixed.astype(np.float32)


def export_mp3(audio_stereo: np.ndarray, output_path: Path, sample_rate: int = 44100) -> Path:
    """Write stereo float32 buffer directly to MP3 via libsndfile/soundfile."""
    output_path.parent.mkdir(parents=True, exist_ok=True)
    sf.write(str(output_path), audio_stereo, sample_rate, format="MP3")
    return output_path

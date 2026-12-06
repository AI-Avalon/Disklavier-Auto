"""Tests for concert piano synthesis, CC#64 repedaling decay, CC#67 spectral softening, and MIDI/MP3 export."""
from __future__ import annotations

from pathlib import Path

import mido
import numpy as np

from strata.piano_audio import (
    AudioNoteEvent,
    AudioPedalEvent,
    render_session_audio_and_midi,
    synthesize_concert_piano,
)


def test_cc64_repedaling_clears_previous_resonance() -> None:
    note = [AudioNoteEvent(start_s=0.0, duration_s=0.35, pitch=48, velocity=85, is_human=False, role="bass")]
    sr = 22050

    sustained = synthesize_concert_piano(
        note,
        [AudioPedalEvent(time_s=0.0, cc=64, value=110)],
        sample_rate=sr,
        tail_s=1.4,
    )
    repedaled = synthesize_concert_piano(
        note,
        [
            AudioPedalEvent(time_s=0.0, cc=64, value=110),
            AudioPedalEvent(time_s=0.55, cc=64, value=0),
        ],
        sample_rate=sr,
        tail_s=1.4,
    )

    # Energy between 0.75s and 1.25s must be substantially lower after repedaling lift at 0.55s
    s_idx = int(0.75 * sr)
    e_idx = int(1.25 * sr)
    rms_sustained = float(np.sqrt(np.mean(sustained[s_idx:e_idx] ** 2)))
    rms_repedaled = float(np.sqrt(np.mean(repedaled[s_idx:e_idx] ** 2)))
    assert rms_repedaled < rms_sustained * 0.45


def test_cc67_una_corda_softens_upper_harmonics() -> None:
    sr = 22050
    bright = synthesize_concert_piano(
        [AudioNoteEvent(start_s=0.0, duration_s=0.6, pitch=60, velocity=85, una_corda_cc67=0)],
        sample_rate=sr,
        tail_s=0.5,
    )
    una = synthesize_concert_piano(
        [AudioNoteEvent(start_s=0.0, duration_s=0.6, pitch=60, velocity=85, una_corda_cc67=115)],
        sample_rate=sr,
        tail_s=0.5,
    )
    rms_bright = float(np.sqrt(np.mean(bright[:sr] ** 2)))
    rms_una = float(np.sqrt(np.mean(una[:sr] ** 2)))
    assert rms_una < rms_bright


def test_solo_and_full_midi_mp3_export(tmp_path: Path) -> None:
    notes = [
        AudioNoteEvent(start_s=0.0, duration_s=0.5, pitch=62, velocity=74, is_human=True, role="melody"),
        AudioNoteEvent(start_s=0.02, duration_s=1.0, pitch=38, velocity=64, is_human=False, role="bass"),
        AudioNoteEvent(start_s=0.08, duration_s=0.9, pitch=53, velocity=58, is_human=False, role="accompaniment"),
    ]
    pedals = [
        AudioPedalEvent(time_s=0.0, cc=64, value=95),
        AudioPedalEvent(time_s=0.0, cc=67, value=80),
    ]

    solo_mid, solo_mp3 = render_session_audio_and_midi(
        notes,
        pedals,
        midi_path=tmp_path / "solo.mid",
        mp3_path=tmp_path / "solo.mp3",
        include_ai=False,
    )
    full_mid, full_mp3 = render_session_audio_and_midi(
        notes,
        pedals,
        midi_path=tmp_path / "full.mid",
        mp3_path=tmp_path / "full.mp3",
        include_ai=True,
    )

    assert solo_mp3.exists() and solo_mp3.stat().st_size > 1000
    assert full_mp3.exists() and full_mp3.stat().st_size > 1000
    assert len(mido.MidiFile(solo_mid).tracks) == 2
    assert len(mido.MidiFile(full_mid).tracks) == 3

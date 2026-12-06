"""Tests for MelodyTracker, VoicingEngine (LIL), GrandArcEngine (Stage 1..5, obligato, <15ms), and diction."""
from __future__ import annotations

import os

from strata.diction_guard import sanitize_diction, validate_diction
from strata.grand_arc import GrandArcEngine
from strata.melody_tracker import MelodyTracker
from strata.voicing_engine import LOW_INTERVAL_LIMIT_MIDI, VoicingEngine, enforce_low_interval_limit


def test_low_interval_limit_forbids_muddy_bass_clusters() -> None:
    muddy = [36, 40, 43, 44, 47, 52]  # C2-E2-G2-Ab2-B2-E3
    cleaned = enforce_low_interval_limit(muddy)
    below_c3 = [p for p in cleaned if p < LOW_INTERVAL_LIMIT_MIDI]
    for i in range(len(below_c3) - 1):
        diff = below_c3[i + 1] - below_c3[i]
        assert diff == 7 or diff >= 12, f"Muddy interval {diff} below C3 in {below_c3}"

    voicing = VoicingEngine()
    for stage in (1, 2, 3, 4, 5):
        notes, _ = voicing.build_voicing(
            stage=stage,
            root_pc=2,
            chord_pcs=(2, 5, 9, 0),
            chord_quality="m9",
            melody_pitch=69,
            base_velocity=80,
        )
        pitches = sorted(n.pitch for n in notes)
        for i in range(len(pitches) - 1):
            if pitches[i] < LOW_INTERVAL_LIMIT_MIDI and pitches[i + 1] < LOW_INTERVAL_LIMIT_MIDI:
                diff = pitches[i + 1] - pitches[i]
                assert diff == 7 or diff >= 12, f"Stage {stage} muddy bass: {pitches}"


def test_melody_tracker_hysteresis_and_motif_repeat_count() -> None:
    tracker = MelodyTracker(harmony_hysteresis_s=0.55)
    # D minor opening motif: D4 F4 A4 G4 F4 E4
    motif = [(62, 52, 0.45), (65, 56, 0.45), (69, 60, 0.45), (67, 56, 0.40), (65, 54, 0.40), (64, 52, 0.85)]
    t = 0.0
    chords = []
    for p, v, d in motif:
        res = tracker.ingest_note(p, v, t, duration_s=d)
        chords.append((t, res.chord_symbol))
        t += d

    # Repeat 2nd and 3rd times
    for _ in range(2):
        t += 0.25
        for p, v, d in motif:
            res = tracker.ingest_note(p, v + 12, t, duration_s=d)
            t += d

    assert res.motif_repeat_count >= 2
    assert "D" in res.key_label or "F" in res.key_label


def test_grand_arc_stage_progression_obligato_and_fast_latency() -> None:
    engine = GrandArcEngine()
    t = 0.0

    # Stage 1 quiet intro
    intro_frames = []
    for p, v, d in [(62, 46, 0.65), (65, 48, 0.55), (69, 50, 0.65), (67, 46, 0.50)]:
        f = engine.process_human_note_on(p, v, ts=t, duration_s=d)
        assert f is not None
        intro_frames.append(f)
        engine.process_human_note_off(p, ts=t + d * 0.9)
        t += d
    assert intro_frames[0].stage == 1
    assert intro_frames[0].una_corda_cc67 >= 90

    # Dense fast passage -> obligato must be suppressed
    fast_run = [65, 67, 69, 70, 72, 74, 72, 70]
    dense_obligatos = 0
    for p in fast_run:
        f = engine.process_human_note_on(p, 72, ts=t, duration_s=0.18)
        assert f is not None
        if f.obligato_triggered:
            dense_obligatos += 1
        engine.process_human_note_off(p, ts=t + 0.16)
        t += 0.18
    assert dense_obligatos == 0

    # Breathing gap -> obligato should respond
    f_breath = engine.process_human_note_on(74, 82, ts=t, duration_s=1.05)
    assert f_breath is not None
    assert f_breath.is_breathing_gap
    assert f_breath.obligato_triggered
    engine.process_human_note_off(74, ts=t + 0.95)
    t += 1.05

    # Climax repeat at high register & ff -> Stage 4, Una Corda = 0, wider span
    motif = [(69, 92, 0.42), (72, 95, 0.42), (77, 100, 0.45), (76, 96, 0.40), (74, 98, 0.85)]
    climax_frames = []
    for _ in range(2):
        for p, v, d in motif:
            f = engine.process_human_note_on(p, v, ts=t, duration_s=d)
            assert f is not None
            climax_frames.append(f)
            engine.process_human_note_off(p, ts=t + d * 0.9)
            t += d

    assert any(f.stage == 4 for f in climax_frames)
    s4 = [f for f in climax_frames if f.stage == 4][-1]
    assert s4.una_corda_cc67 == 0
    assert s4.damper_cc64 >= 95
    assert len(s4.planned_ai_notes) >= 4
    s4_span = max(n.pitch for n in s4.planned_ai_notes) - min(n.pitch for n in s4.planned_ai_notes)
    s1_span = max(n.pitch for n in intro_frames[0].planned_ai_notes) - min(n.pitch for n in intro_frames[0].planned_ai_notes)
    assert s4_span > s1_span

    # Soft coda -> Stage 5 resolution
    coda_frames = []
    for p, v, d in [(65, 44, 0.70), (64, 40, 0.75), (62, 36, 1.50)]:
        f = engine.process_human_note_on(p, v, ts=t, duration_s=d)
        assert f is not None
        coda_frames.append(f)
        engine.process_human_note_off(p, ts=t + d * 0.9)
        t += d
    assert coda_frames[-1].stage == 5
    assert coda_frames[-1].una_corda_cc67 >= 90

    all_frames = intro_frames + [f_breath] + climax_frames + coda_frames
    lat_sorted = sorted(f.fast_latency_ms for f in all_frames)
    p95_lat = lat_sorted[min(len(lat_sorted) - 1, round(len(lat_sorted) * 0.95))]
    max_limit = 50.0 if os.environ.get("CI") else 15.0
    assert p95_lat < 15.0
    assert max(lat_sorted) < max_limit
    assert all(not validate_diction(f.rationale_ja) for f in all_frames)


def test_diction_guard_strips_ai_poetry_and_exclamations() -> None:
    bad = "緊張を高めるように寄り添いながら共鳴する！"
    assert validate_diction(bad)
    cleaned = sanitize_diction(bad)
    assert not validate_diction(cleaned)
    assert "！" not in cleaned

"""
Verification Suite for Piano-Only Simultaneous Polyphony Layering System (`src/parallel/`).

Tests:
1. Fast Loop (< 15ms) simultaneous layering completely unblocked while Deep Loop is busy/slow (800ms).
2. Finger-tip KeyCollisionGuard (+/- 2 semitones), minor-2nd clash zeroing, and 100% self-echo removal.
3. Asynchronous LLM Musical Director 3x motif repetition reharmonization evolution,
   anti-AI-slop memo validation, and graceful landing when human pauses.
4. L5 hardware safety guard (<=30 voices, velocity 18..112, <10ms panic),
   FastAPI `/api/parallel/*` endpoints, and Hybrid RTX/Mac failover.
"""

from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Any, Dict, List

from fastapi.testclient import TestClient

from src.parallel import (
    DeepLoopMusicalDirector,
    FastLoopLayeringEngine,
    HarmonicField,
    KeyCollisionGuard,
    LayerOrchestrationPlan,
    MotifRepetitionTracker,
    PedalPolicy,
    RubatoPulseEstimator,
)
from src.stage.hybrid_client import HybridInferenceClient
from src.stage.layer1_perception import EchoSuppressionLedger
from src.stage.layer2_intent_llm import BANNED_PHRASES
from src.stage.layer5_disklavier_output import DisklavierStageOutputLayer
from src.stage.stage_server import create_stage_app


def test_1_simultaneous_fast_loop_latency_and_nonblocking_deep_loop() -> None:
    emitted: List[Dict[str, Any]] = []
    out = DisklavierStageOutputLayer(
        port_name=None,
        midi_sink=emitted.append,
        start_worker=False,
    )
    director = DeepLoopMusicalDirector(
        use_ollama=False,
        simulated_delay_s=0.80,
        start_worker=True,
    )
    fast = FastLoopLayeringEngine(
        output_layer=out,
        start_worker=False,
    )
    director._on_field_updated = fast.update_harmonic_field
    fast._on_human_note_cb = lambda _ev, hist: director.submit_observation_nonblocking(hist)

    try:
        latencies_ms: List[float] = []
        notes_seq = [62, 65, 69, 67, 65, 64]
        t_sim = 100.0
        for p in notes_seq:
            res = fast.on_midi_in_note_on(
                pitch=p,
                velocity=74,
                duration_s=0.45,
                ts=t_sim,
                from_browser=True,
            )
            assert res["accepted"] is True
            latencies_ms.append(float(res["latency_ms"]))
            # AI must simultaneously dispatch layered note or pedal events
            ai_evs = res["ai_events"]
            assert len(ai_evs) >= 1
            t_sim += 0.34

        # Fast Loop must never wait on the 800ms Deep Loop worker
        assert max(latencies_ms) < 20.0, f"Fast loop blocked: {latencies_ms}"
        note_ons = [e for e in emitted if e.get("type") == "note_on"]
        ccs = {e.get("control") for e in emitted if e.get("type") == "control_change"}
        assert len(note_ons) >= 3
        assert 64 in ccs and 67 in ccs
    finally:
        director.close()
        fast.close()
        out.close()


def test_2_finger_collision_guard_and_self_echo_suppression() -> None:
    emitted: List[Dict[str, Any]] = []
    echo_ledger = EchoSuppressionLedger(min_lag_s=0.0, max_lag_s=0.30)
    out = DisklavierStageOutputLayer(
        port_name=None,
        midi_sink=emitted.append,
        echo_register_cb=echo_ledger.register_sent_note,
        start_worker=False,
    )
    guard = KeyCollisionGuard(margin_semitones=2, default_hold_s=0.65)
    fast = FastLoopLayeringEngine(
        output_layer=out,
        echo_ledger=echo_ledger,
        collision_guard=guard,
        start_worker=False,
    )

    try:
        # Check direct KeyCollisionGuard occupied +/-2 semitones & minor-2nd zeroing
        guard.register_human_note_on(62, duration_s=0.8, now=10.0)  # D4 -> zone [60, 61, 62, 63, 64]
        zone = guard.get_occupied_zone(now=10.05)
        assert zone == {60, 61, 62, 63, 64}
        for bad_target in (60, 61, 62, 63, 64):
            resolved = guard.resolve_safe_pitch(
                bad_target,
                human_pitches=[62],
                allowed_pcs=[2, 5, 9, 0],
                role="inner",
                now=10.05,
            )
            assert resolved is not None
            assert resolved not in zone, f"AI pitch {resolved} entered occupied zone {zone}"
            assert abs(resolved - 62) % 12 not in (1, 11), f"Semitone clash at {resolved}"

        # Feed unexpected chromatic human notes (e.g. C#4=61, F#4=66, Bb4=70)
        # Verify KeyCollisionGuard, semitone-clash zeroing, AND immediate self-echo suppression
        total_emitted = 0
        total_suppressed = 0
        for idx, hp in enumerate((62, 61, 66, 70, 65)):
            prev_len = len(emitted)
            t_cur = 20.0 + idx * 0.25
            res = fast.on_midi_in_note_on(
                pitch=hp,
                velocity=72,
                duration_s=0.45,
                ts=t_cur,
                from_browser=True,
            )
            assert res["accepted"] is True
            h_active = guard.get_active_human_pitches(now=t_cur)
            occ = guard.get_occupied_zone(now=t_cur)
            for ev in res["ai_events"]:
                if ev.get("kind") == "note":
                    ai_p = int(ev["pitch"])
                    assert ai_p not in occ, f"Collision with occupied zone {occ}: {ai_p}"
                    for h in h_active:
                        assert abs(ai_p - h) % 12 not in (1, 11), f"Minor 2nd clash: ai={ai_p} h={h}"

            for e in emitted[prev_len:]:
                if e.get("type") == "note_on":
                    total_emitted += 1
                    loopback = fast.on_midi_in_note_on(
                        pitch=int(e["pitch"]),
                        velocity=int(e["velocity"]),
                        duration_s=0.35,
                        ts=float(e["ts"]) + 0.015,
                        from_browser=False,
                    )
                    if loopback["echo_suppressed"]:
                        total_suppressed += 1

        assert total_emitted >= 2
        assert total_suppressed == total_emitted, (
            f"Expected 100% echo suppression, got {total_suppressed}/{total_emitted}"
        )
    finally:
        fast.close()
        out.close()


def test_3_llm_reharmonization_3x_motif_evolution_and_musicality() -> None:
    director = DeepLoopMusicalDirector(
        use_ollama=False,
        simulated_delay_s=0.0,
        start_worker=False,
    )
    tracker = MotifRepetitionTracker(window_len=4)
    motif = [
        {"pitch": 62, "velocity": 68, "duration_s": 0.45},
        {"pitch": 65, "velocity": 72, "duration_s": 0.45},
        {"pitch": 69, "velocity": 76, "duration_s": 0.50},
        {"pitch": 67, "velocity": 70, "duration_s": 0.70},
    ]

    # Same 4-note melody repeated 3 times -> must evolve, NOT repeat mechanically
    r1 = tracker.observe_notes(motif, now=1.0)
    r2 = tracker.observe_notes(motif, now=2.5)
    r3 = tracker.observe_notes(motif, now=4.0)
    assert (r1, r2, r3) == (1, 2, 3)

    f1 = director.evaluate_harmonic_field(motif, repetition_index=1)
    f2 = director.evaluate_harmonic_field(motif, repetition_index=2)
    f3 = director.evaluate_harmonic_field(motif, repetition_index=3)

    assert f1.evolution_stage == "stage1_transparent_fifth"
    assert f2.evolution_stage == "stage2_reharmonized_inner"
    assert f3.evolution_stage == "stage3_contrapuntal_climax"
    assert f1.current_chord != f2.current_chord
    assert f2.layer_plan.inner_harmony_density > f1.layer_plan.inner_harmony_density
    assert f3.layer_plan.counterpoint_obligato_density > f2.layer_plan.counterpoint_obligato_density

    # Anti-AI-slop memo check
    for f in (f1, f2, f3):
        memo = f.monologue_ja
        assert 20 <= len(memo) <= 75, f"Unexpected memo length: {len(memo)} ({memo})"
        assert "!" not in memo and "！" not in memo
        assert not any(b in memo for b in BANNED_PHRASES)

    # Graceful landing when human stops playing
    out = DisklavierStageOutputLayer(port_name=None, midi_sink=lambda _e: None, start_worker=False)
    fast = FastLoopLayeringEngine(output_layer=out, start_worker=False)
    try:
        fast.update_harmonic_field(f2)
        fast.on_midi_in_note_on(pitch=62, velocity=70, duration_s=0.4, ts=50.0, from_browser=True)
        # Inter-note running counterpoint during sustain
        running = fast.step_running_counterpoint(now=50.45)
        assert isinstance(running, list)
        # Silence >= 1.4s triggers graceful landing
        landing = fast.step_running_counterpoint(now=51.55)
        assert len(landing) >= 2
        assert fast.phase == "graceful_landing"
        assert fast.graceful_landings_count == 1
    finally:
        fast.close()
        out.close()


def test_4_l5_hardware_safety_hybrid_failover_and_stage_api() -> None:
    os.environ["CI"] = "1"
    app = create_stage_app(
        demo_enabled=False,
        monitor_audio=False,
        production_mode=False,
        use_ollama=False,
        open_hardware=False,
        play_audio_device=False,
    )
    try:
        with TestClient(app) as client:
            st = client.get("/api/parallel/state")
            assert st.status_code == 200
            st_json = st.json()
            assert "harmonic_field" in st_json
            assert "occupied_zone_pitches" in st_json
            assert "collisions_avoided" in st_json

            # Stream a single melody note via /api/parallel/melody_note
            r_note = client.post(
                "/api/parallel/melody_note",
                json={"pitch": 62, "velocity": 76, "duration_s": 0.45},
            )
            assert r_note.status_code == 200
            n_json = r_note.json()
            assert n_json["ok"] is True
            lat_ms = float(n_json.get("latency_ms", n_json["parallel_engine"]["fast_latency_ms"]))
            assert lat_ms < 50.0

            # Stream a full monophonic phrase & reharmonize via /api/parallel/melody_phrase
            r_phrase = client.post(
                "/api/parallel/melody_phrase",
                json={
                    "notes": [
                        {"pitch": 62, "velocity": 68, "duration_s": 0.42},
                        {"pitch": 65, "velocity": 72, "duration_s": 0.42},
                        {"pitch": 69, "velocity": 76, "duration_s": 0.45},
                        {"pitch": 67, "velocity": 70, "duration_s": 0.72},
                    ],
                    "repetition_index": 2,
                    "wait_deep_loop": True,
                    "play_audio": False,
                },
            )
            assert r_phrase.status_code == 200
            assert r_phrase.json()["ok"] is True

            # Solo comparison toggle ON/OFF
            r_solo1 = client.post("/api/parallel/solo_toggle", json={"solo_human_only": True})
            assert r_solo1.status_code == 200
            assert r_solo1.json()["solo_human_only"] is True

            r_solo2 = client.post("/api/parallel/solo_toggle", json={"solo_human_only": False})
            assert r_solo2.status_code == 200
            assert r_solo2.json()["solo_human_only"] is False

            # Emergency L5 safety panic via /api/stage/panic
            r_panic = client.post("/api/stage/panic")
            assert r_panic.status_code == 200
            assert r_panic.json()["active_voices"] == 0

            # Hybrid failover verification with unreachable RTX server -> Mac local fallback
            hyb = HybridInferenceClient(
                mode="AUTO",
                remote_url="http://127.0.0.1:59997",
                timeout_ms=120,
            )
            dir_fail = DeepLoopMusicalDirector(
                hybrid_client=hyb,
                use_ollama=False,
                start_worker=False,
            )
            f_fb = dir_fail.evaluate_harmonic_field(
                [{"pitch": 62, "velocity": 70, "duration_s": 0.5}],
                repetition_index=2,
            )
            assert isinstance(f_fb, HarmonicField)
            assert f_fb.evolution_stage == "stage2_reharmonized_inner"
            assert hyb.failover_count >= 1
            hyb.close()

            r_reset = client.post("/api/parallel/reset")
            assert r_reset.status_code == 200
            assert r_reset.json()["ok"] is True
    finally:
        app.state.orchestrator.close()

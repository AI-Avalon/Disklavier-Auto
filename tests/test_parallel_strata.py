"""Comprehensive test suite for Sync-Strata x Monophonic Real-Time Parallel Layering."""
from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from fastapi.testclient import TestClient

from strata_piano.config import SafetyCalibration, StrataConfig
from strata_piano.deep_director import DeepDirector, _strip_think_and_extract_json
from strata_piano.demo_runner import SCENARIOS
from strata_piano.fast_layerer import FastLayerer
from strata_piano.logic_validator import (
    BANNED_PHRASES,
    CONTRADICTION_PHRASES,
    MemoContext,
    detect_violations,
    validate_and_normalize,
)
from strata_piano.midi_guard import MidiGuard
from strata_piano.music_theory import resolve_dissonance, spell_pitch
from strata_piano.server import create_app


class _MockDirectorSlow:
    """Simulates a slow 1500ms Deep Loop while exposing lock-free O(1) snapshots."""

    def __init__(self) -> None:
        from strata_piano.music_theory import TheoryDirector

        self._theory = TheoryDirector()
        self._field = self._theory.build_field([62], 1, 0, 64.0, "Dm", True)
        self.submitted = 0

    def get_field_snapshot(self):
        return self._field

    def submit_observation(self, **_kwargs):
        self.submitted += 1
        # Simulate slow LLM thread sleeping 1.5s without touching Fast Loop thread
        def _slow():
            time.sleep(1.5)
        threading.Thread(target=_slow, daemon=True).start()

    def get_status(self):
        from strata_piano.schemas import DirectorStatus
        return DirectorStatus("theory_director", "http://127.0.0.1:8080/v1", False, "strata", 4)


def test_fast_loop_non_blocking_under_15ms() -> None:
    guard = MidiGuard(SafetyCalibration())
    director = _MockDirectorSlow()
    layerer = FastLayerer(director, guard, start_scheduler=False)

    latencies = []
    t0 = 100.0
    for i, pitch in enumerate([62, 65, 69, 67, 65, 64, 62, 64, 62, 65]):
        tr = layerer.handle_human_note_on(pitch, 68, ts=t0 + i * 0.45, emit_immediately=False)
        latencies.append(tr.fast_latency_ms)
        layerer.handle_human_note_off(pitch, ts=t0 + i * 0.45 + 0.35)
        for p in guard.active_ai_pitches():
            guard.release_ai_note(p, ts=t0 + i * 0.45 + 0.35, emit=False)

    assert max(latencies) < 15.0, f"Fast loop latency exceeded 15ms: {latencies}"
    assert director.submitted >= 3


def test_key_collision_guard_plus_minus_2_semitones() -> None:
    guard = MidiGuard(SafetyCalibration())
    director = DeepDirector(StrataConfig(), start_worker=False)
    layerer = FastLayerer(director, guard, start_scheduler=False)

    for i in range(60):
        hp = 48 + (i * 5) % 32
        t = 10.0 + i * 0.5
        tr = layerer.handle_human_note_on(hp, 70, ts=t, emit_immediately=False)
        for ai in tr.ai_notes:
            assert abs(int(ai["pitch"]) - hp) > 2, f"Finger collision! human={hp}, ai={ai['pitch']}"
        layerer.handle_human_note_off(hp, ts=t + 0.3)
        for p in guard.active_ai_pitches():
            guard.release_ai_note(p, ts=t + 0.3, emit=False)


def test_echo_suppression_100_percent() -> None:
    guard = MidiGuard(SafetyCalibration())
    ts = 50.0
    # Admit 10 AI notes
    for idx, p in enumerate([38, 45, 50, 57, 69, 74, 41, 48, 53, 60]):
        ok, _, _ = guard.admit_ai_note_on(p, 60, ts=ts + idx * 0.1, emit=False)
        assert ok
        # Returning MIDI IN echo within 180ms must be suppressed 100%
        assert guard.is_self_echo(p, True, ts=ts + idx * 0.1 + 0.025) is True

    # Genuine subsequent human note on same pitch (after ledger consumed) must pass
    assert guard.is_self_echo(38, True, ts=ts + 0.05) is False


def test_disklavier_safety_30_polyphony_retrigger_pedal_ttl_and_panic() -> None:
    emitted: list[dict] = []
    guard = MidiGuard(SafetyCalibration(), send_midi_fn=emitted.append)
    ts = 100.0

    # Hold 4 human keys and push 35 AI keys -> combined polyphony must never exceed 30
    for hp in (60, 62, 64, 65):
        guard.register_human_note_on(hp, ts=ts)
    for k in range(35):
        p = 21 + k
        if p in guard.locked_pitches(ts):
            continue
        guard.admit_ai_note_on(p, 127, ts=ts + k * 0.001)
        assert guard.total_polyphony() <= 30

    # Velocity clamp [18, 112]
    note_ons = [m for m in emitted if m["type"] == "note_on"]
    assert note_ons
    assert all(18 <= m["velocity"] <= 112 for m in note_ons)

    # Same-key 60ms retrigger block
    guard.release_ai_note(21, ts=ts + 0.01)
    ok_fast, _, reason = guard.admit_ai_note_on(21, 70, ts=ts + 0.02)
    assert not ok_fast and reason == "retrigger_60ms_guard"

    # Dual pedal CC#64 / CC#67 40ms + deadband 3 throttle, CC#66 blocked
    assert guard.send_pedal_cc(66, 64, ts=ts + 1.0)[0] is False
    assert guard.send_pedal_cc(64, 50, ts=ts + 1.0)[0] is True
    assert guard.send_pedal_cc(64, 60, ts=ts + 1.02)[0] is False  # < 40ms interval since ts+1.0
    assert guard.send_pedal_cc(64, 51, ts=ts + 1.10)[0] is False  # deadband < 3
    assert guard.send_pedal_cc(64, 60, ts=ts + 1.10)[0] is True
    assert guard.send_pedal_cc(67, 45, ts=ts + 1.10)[0] is True

    # TTL > 10s release
    expired = guard.sweep_ttl(ts=ts + 11.5)
    assert len(expired) > 0

    # Emergency PANIC < 10ms
    panic_ms = guard.panic()
    assert panic_ms < 10.0
    assert guard.total_polyphony() == 0
    assert guard.pedal_state() == (0, 0)


def test_3_pass_reharmonization_and_chromatic_dissonance_slide() -> None:
    guard = MidiGuard(SafetyCalibration())
    director = DeepDirector(StrataConfig(), start_worker=False)
    layerer = FastLayerer(director, guard, start_scheduler=False)
    layerer.preferred_tonality = "Dm"

    scen = SCENARIOS["d_minor_3pass"]
    passes_seen = set()
    chords_by_pass: dict[int, set[str]] = {}
    t = 0.5
    for n in scen.notes:
        tr = layerer.handle_human_note_on(n.pitch, n.velocity, ts=t, emit_immediately=False)
        passes_seen.add(tr.repetition_pass)
        chords_by_pass.setdefault(tr.repetition_pass, set()).add(tr.active_chord_symbol)
        for ai in tr.ai_notes:
            # Verify no unscheduled minor-2nd/major-7th harsh clash
            diff = abs(int(ai["pitch"]) - n.pitch)
            if not ai.get("suspension_target_pitch"):
                assert diff % 12 not in (1, 11), f"Harsh clash human={n.pitch}, ai={ai['pitch']}"
        layerer.handle_human_note_off(n.pitch, ts=t + 0.3)
        for p in guard.active_ai_pitches():
            guard.release_ai_note(p, ts=t + 0.3, emit=False)
        t += n.step_s

    assert 1 in passes_seen and 2 in passes_seen and 3 in passes_seen
    assert chords_by_pass[1] != chords_by_pass[2]

    # Direct dissonance slide test against chromatic F#4 against F-major triad
    safe_p, slid = resolve_dissonance(65, 66, [5, 9, 0], 48, 76)
    assert slid is True
    assert abs(safe_p - 66) % 12 not in (1, 11)


def test_chamber_music_diction_validator_blocks_cliches_and_contradictions() -> None:
    ctx = MemoContext(
        human_note_name="D4",
        interval_label_ja="短3度上行",
        chord_symbol="Bbmaj7",
        bass_note_name="Bb2",
        upper_note_name="A4",
        damper_cc64=64,
        una_corda_cc67=24,
        repetition_pass=2,
    )
    for bad in [
        "緊張を高めるために余白を残して解決を待つ美しい演奏！",
        "長三度の空虚五度をドビュッシー風に置きます。",
        "共鳴して寄り添うアルゴリズムの魂✨",
    ]:
        assert len(detect_violations(bad)) > 0
        clean, _, violations = validate_and_normalize(bad, bad, ctx)
        assert len(violations) > 0
        assert 40 <= len(clean) <= 65
        assert detect_violations(clean) == []
        for term in BANNED_PHRASES + CONTRADICTION_PHRASES:
            assert term not in clean


def test_enharmonic_spelling_matches_tonality() -> None:
    assert spell_pitch(70, "Dm") == ("Bb4", "bb/4")
    assert spell_pitch(61, "Dm") == ("C#4", "c#/4")
    assert spell_pitch(66, "G") == ("F#4", "f#/4")
    assert spell_pitch(63, "Cm") == ("Eb4", "eb/4")


def test_sync_strata_mock_roundtrip_and_failover_recovery() -> None:
    captured_payloads = []
    should_fail = {"flag": False}

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_args):
            pass

        def do_GET(self):
            if self.path == "/v1/models" and not should_fail["flag"]:
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.end_headers()
                self.wfile.write(json.dumps({"data": [{"id": "qwen3.8-flash-next-sync-m"}]}).encode("utf-8"))
            else:
                self.send_response(503)
                self.end_headers()

        def do_POST(self):
            ln = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(ln).decode("utf-8"))
            captured_payloads.append(body)
            if should_fail["flag"]:
                self.send_response(503)
                self.end_headers()
                return
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            content = json.dumps(
                {
                    "tonality": "Dm",
                    "progression": [
                        {"roman": "VI", "symbol": "Bbmaj7", "root_pc": 10, "chord_pcs": [10, 2, 5, 9], "bass_pitch": 46, "suspension_degree": "4-3"}
                    ],
                    "voice_allocation": {
                        "bass_anchor_density": 0.9,
                        "inner_arpeggio_density": 0.8,
                        "counterpoint_obligato_density": 0.7,
                        "upper_resonance_density": 0.4,
                        "motion_mode": "contrary",
                        "suspension_pattern": "4-3",
                    },
                    "pedal": {"damper_target": 62, "una_corda_target": 24, "repedal_on_chord_change": True, "pedal_note_ja": "和音交代でCC#64を踏み替える。"},
                    "analysis_ja": "D4→F4短3度上行にBbmaj7を配し、中域密集を棄却してBb2とA4を左24・右62で重ねる。",
                    "rejected_option_ja": "中域密集配置は主旋律と濁るため棄却。",
                },
                ensure_ascii=False,
            )
            resp = {
                "choices": [{"message": {"role": "assistant", "content": content, "reasoning_content": "checking Dm -> Bbmaj7"}}],
                "usage": {"completion_tokens": 90},
                "timings": {"predicted_per_second": 64.2},
            }
            self.wfile.write(json.dumps(resp).encode("utf-8"))

    srv = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = srv.server_address[1]
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        cfg = StrataConfig(
            sync_strata_url=f"http://127.0.0.1:{port}/v1",
            sync_strata_api_key="test-key",
            sync_strata_tail_skip=4,
            sync_strata_timeout_s=2.0,
        )
        director = DeepDirector(cfg, start_worker=False)
        field = director.process_once_sync(
            {"recent_pitches": [62, 65], "recent_velocities": [64, 68], "repetition_pass": 2, "note_count": 10}
        )
        assert field.source_backend == "sync_strata_live"
        assert field.tokens_per_sec == 64.2
        assert captured_payloads[0]["strata_tune"] == {"tail_skip": 4}

        # Induce 503 failure -> seamless zero-downtime fallback to TheoryDirector
        should_fail["flag"] = True
        fb = director.process_once_sync(
            {"recent_pitches": [62, 65], "recent_velocities": [64, 68], "repetition_pass": 2, "note_count": 12}
        )
        assert fb.source_backend == "theory_director"
        assert 40 <= len(fb.analysis_ja) <= 65

        # Recover when Sync-Strata comes back online
        should_fail["flag"] = False
        rec = director.process_once_sync(
            {"recent_pitches": [62, 65, 69], "recent_velocities": [64, 68, 72], "repetition_pass": 3, "note_count": 14}
        )
        assert rec.source_backend == "sync_strata_live"
    finally:
        srv.shutdown()

    parsed, think = _strip_think_and_extract_json("<think>harmonic plan</think>\n```json\n{\"tonality\":\"Dm\"}\n```")
    assert parsed == {"tonality": "Dm"}
    assert "harmonic plan" in think


def test_live_sync_strata_if_running_locally() -> None:
    """If Sync-Strata is active on 127.0.0.1:8080 during Windows verification, test a real 125B MoE roundtrip."""
    try:
        r = httpx.get("http://127.0.0.1:8080/v1/models", timeout=0.6)
        if r.status_code != 200:
            return
    except Exception:
        return

    cfg = StrataConfig(sync_strata_timeout_s=18.0)
    director = DeepDirector(cfg, start_worker=False)
    res = director.test_connection(run_inference_probe=True)
    assert res["ok"] is True
    assert res["tokens_per_sec"] > 0.0
    assert 40 <= len(res["sample_analysis_ja"]) <= 65


def test_fastapi_rest_and_websocket_endpoints() -> None:
    app = create_app(start_workers=False)
    with TestClient(app) as client:
        r_health = client.get("/api/health")
        assert r_health.status_code == 200
        assert r_health.json()["ok"] is True

        r_mode = client.post("/api/mode", json={"layer_enabled": False})
        assert r_mode.status_code == 200
        assert r_mode.json()["layer_enabled"] is False

        r_solo = client.post("/api/note", json={"pitch": 62, "velocity": 70, "is_note_on": True})
        assert r_solo.status_code == 200
        assert r_solo.json()["trace"]["ai_notes"] == []

        client.post("/api/mode", json={"layer_enabled": True})
        r_layer = client.post("/api/note", json={"pitch": 65, "velocity": 72, "is_note_on": True})
        assert r_layer.status_code == 200
        assert len(r_layer.json()["trace"]["ai_notes"]) >= 2

        with client.websocket_connect("/ws/live") as ws:
            hello = ws.receive_json()
            assert hello["type"] == "snapshot"
            ws.send_json({"type": "note_on", "pitch": 69, "velocity": 76})
            msg = ws.receive_json()
            assert msg["type"] in ("snapshot", "trace", "visual_note")

        r_panic = client.post("/api/panic")
        assert r_panic.status_code == 200
        assert r_panic.json()["panic_ms"] < 10.0

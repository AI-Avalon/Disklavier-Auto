"""Stdio JSON-RPC 2.0 MCP Server & simulation service for evaluating monophonic piano accompaniment."""
from __future__ import annotations

import json
import os
import sys
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from strata.grand_arc import FastLoopFrame, GrandArcEngine
from strata.hybrid_director_client import HybridDirectorClient
from strata.piano_audio import AudioNoteEvent, AudioPedalEvent, render_session_audio_and_midi
from strata.voicing_engine import LOW_INTERVAL_LIMIT_MIDI


@dataclass(frozen=True, slots=True)
class SimNote:
    """Single human melody input note in a simulation scenario."""

    pitch: int
    velocity: int
    duration_s: float
    gap_after_s: float = 0.0
    pass_index: int = 1


SCENARIOS: dict[str, dict[str, Any]] = {
    "scenario_1_grand_arch": {
        "title": "静謐な導入から壮大なクライマックスと終止",
        "description": "D minor の静かな単旋律から始まり、中間部の呼吸・対話を経て Stage 4 のオーケストラ的頂点へ到達し、Stage 5 で静かに終止する。",
        "bpm": 72.0,
        "notes": [
            # Pass 1: Stage 1 quiet opening (pp-mp)
            SimNote(62, 46, 0.72, 0.08, 1),
            SimNote(65, 50, 0.54, 0.04, 1),
            SimNote(69, 54, 0.84, 0.12, 1),
            SimNote(67, 50, 0.48, 0.04, 1),
            SimNote(65, 48, 0.50, 0.04, 1),
            SimNote(64, 46, 0.96, 0.24, 1),
            # Pass 2: Stage 2-3 flowing expansion + breathing gap
            SimNote(62, 62, 0.44, 0.04, 2),
            SimNote(65, 66, 0.42, 0.04, 2),
            SimNote(69, 72, 0.48, 0.04, 2),
            SimNote(70, 76, 0.50, 0.04, 2),
            SimNote(69, 74, 0.44, 0.04, 2),
            SimNote(67, 70, 0.44, 0.04, 2),
            SimNote(65, 68, 0.92, 0.28, 2),
            # Pass 3: Stage 4 grand climax (high register, ff)
            SimNote(69, 86, 0.36, 0.03, 3),
            SimNote(72, 90, 0.36, 0.03, 3),
            SimNote(74, 95, 0.40, 0.03, 3),
            SimNote(77, 102, 0.56, 0.06, 3),
            SimNote(79, 104, 0.52, 0.04, 3),
            SimNote(77, 98, 0.38, 0.04, 3),
            SimNote(76, 94, 0.40, 0.04, 3),
            SimNote(74, 96, 0.96, 0.24, 3),
            # Pass 4: Stage 5 gentle ritardando coda
            SimNote(69, 58, 0.68, 0.08, 4),
            SimNote(65, 50, 0.72, 0.10, 4),
            SimNote(64, 44, 0.80, 0.12, 4),
            SimNote(62, 38, 1.55, 0.35, 4),
        ],
    },
    "scenario_2_rubato_breath": {
        "title": "激しいルバートと長い呼吸による対旋律応答",
        "description": "F major にて急速な16分音符パッセージと長い呼吸隙間を交錯させ、細動中の抑制と隙間での対旋律挿入を検証する。",
        "bpm": 80.0,
        "notes": [
            # Calm opening phrase
            SimNote(65, 50, 0.65, 0.08, 1),
            SimNote(69, 54, 0.55, 0.05, 1),
            SimNote(72, 58, 0.85, 0.25, 1),
            # Fast dense accelerando passage (obligato must stay silent)
            SimNote(70, 74, 0.19, 0.01, 2),
            SimNote(69, 75, 0.18, 0.01, 2),
            SimNote(67, 76, 0.18, 0.01, 2),
            SimNote(65, 78, 0.18, 0.01, 2),
            SimNote(67, 80, 0.18, 0.01, 2),
            SimNote(69, 82, 0.19, 0.01, 2),
            SimNote(70, 84, 0.20, 0.01, 2),
            # Long sustained breathing apex -> triggers contrary obligato
            SimNote(74, 86, 1.15, 0.35, 2),
            # Second dense turn -> climax breath
            SimNote(72, 82, 0.20, 0.01, 3),
            SimNote(74, 86, 0.20, 0.01, 3),
            SimNote(76, 90, 0.21, 0.01, 3),
            SimNote(77, 96, 1.20, 0.30, 3),
            # Soft breathing cadence
            SimNote(72, 52, 0.72, 0.10, 4),
            SimNote(69, 46, 0.80, 0.12, 4),
            SimNote(65, 40, 1.45, 0.30, 4),
        ],
    },
    "scenario_3_modulation_accidentals": {
        "title": "転調と臨時記号・半音階経過音の安定追従",
        "description": "A minor から C major を経由し E major へ転調しつつ半音階的経過音を含め、ヒステリシスと短2度回避を検証する。",
        "bpm": 76.0,
        "notes": [
            # A minor section
            SimNote(69, 52, 0.56, 0.05, 1),
            SimNote(72, 56, 0.52, 0.05, 1),
            SimNote(71, 58, 0.48, 0.04, 1),
            SimNote(68, 60, 0.50, 0.04, 1),  # G# leading tone
            SimNote(69, 64, 0.84, 0.16, 1),
            # Chromatic passing tones -> C major
            SimNote(70, 68, 0.30, 0.02, 2),  # Bb passing
            SimNote(71, 72, 0.30, 0.02, 2),  # B natural
            SimNote(72, 78, 0.62, 0.06, 2),  # C5 arrival
            SimNote(76, 82, 0.56, 0.05, 2),
            SimNote(74, 78, 0.44, 0.04, 2),
            SimNote(72, 76, 0.78, 0.18, 2),
            # Modulation to E major (G#, F#, D#)
            SimNote(75, 86, 0.42, 0.04, 3),  # D#5
            SimNote(76, 92, 0.52, 0.05, 3),  # E5
            SimNote(80, 98, 0.60, 0.05, 3),  # G#5
            SimNote(78, 94, 0.44, 0.04, 3),  # F#5
            SimNote(76, 96, 0.96, 0.22, 3),  # E5
            # Soft return
            SimNote(71, 54, 0.72, 0.08, 4),
            SimNote(69, 44, 1.40, 0.25, 4),
        ],
    },
    "scenario_4_motif_reharmonize_4x": {
        "title": "同一モチーフ4回反復リハーモナイズ比較",
        "description": "同一の6音モチーフを4回反復し、1回目ダイアトニック・2回目借用和音・3回目保続音・4回目壮大クライマックスと終止への色彩変化を検証する。",
        "bpm": 74.0,
        "notes": [
            # Pass 1 (Diatonic)
            SimNote(62, 50, 0.48, 0.04, 1),
            SimNote(65, 52, 0.44, 0.04, 1),
            SimNote(69, 56, 0.48, 0.04, 1),
            SimNote(67, 52, 0.42, 0.04, 1),
            SimNote(65, 50, 0.44, 0.04, 1),
            SimNote(64, 48, 0.78, 0.22, 1),
            # Pass 2 (Modal interchange & cliche bass)
            SimNote(62, 64, 0.44, 0.04, 2),
            SimNote(65, 68, 0.42, 0.04, 2),
            SimNote(69, 72, 0.46, 0.04, 2),
            SimNote(67, 68, 0.42, 0.04, 2),
            SimNote(65, 66, 0.44, 0.04, 2),
            SimNote(64, 66, 0.80, 0.22, 2),
            # Pass 3 (Pedal point tension build)
            SimNote(62, 78, 0.40, 0.03, 3),
            SimNote(65, 82, 0.40, 0.03, 3),
            SimNote(69, 88, 0.42, 0.03, 3),
            SimNote(67, 84, 0.38, 0.03, 3),
            SimNote(65, 82, 0.40, 0.03, 3),
            SimNote(64, 84, 0.76, 0.20, 3),
            # Pass 4 (Octave-lifted Stage 4 climax + Stage 5 warm coda)
            SimNote(74, 94, 0.42, 0.04, 4),
            SimNote(77, 98, 0.42, 0.04, 4),
            SimNote(81, 104, 0.50, 0.04, 4),
            SimNote(79, 98, 0.42, 0.04, 4),
            SimNote(77, 94, 0.44, 0.04, 4),
            SimNote(76, 90, 0.82, 0.22, 4),
            SimNote(65, 52, 0.75, 0.08, 4),
            SimNote(64, 46, 0.80, 0.10, 4),
            SimNote(62, 38, 1.55, 0.35, 4),
        ],
    },
}


@dataclass(slots=True)
class SimulatedSession:
    """Captured simulation timeline and audio/MIDI event streams."""

    session_id: str
    scenario: str
    title: str
    bpm: float
    frames: list[FastLoopFrame] = field(default_factory=list)
    pass_indices: list[int] = field(default_factory=list)
    note_events: list[AudioNoteEvent] = field(default_factory=list)
    pedal_events: list[AudioPedalEvent] = field(default_factory=list)
    finger_collisions: int = 0
    unintended_m2_collisions: int = 0
    muddy_bass_violations: int = 0


class PianoSimService:
    """In-memory service backing the MCP tools and Python tuning scripts."""

    def __init__(self, output_root: Path | None = None) -> None:
        self.output_root = output_root or (Path(__file__).resolve().parents[2] / "docs" / "demos")
        self.sessions: dict[str, SimulatedSession] = {}

    def simulate_melody_session(self, scenario: str = "scenario_1_grand_arch") -> dict[str, Any]:
        if scenario not in SCENARIOS:
            raise ValueError(f"Unknown scenario '{scenario}'. Available: {sorted(SCENARIOS.keys())}")
        spec = SCENARIOS[scenario]
        engine = GrandArcEngine()
        director = HybridDirectorClient(mode="MAC_LOCAL_ONLY")

        session_id = f"{scenario}_{uuid.uuid4().hex[:8]}"
        sess = SimulatedSession(
            session_id=session_id,
            scenario=scenario,
            title=str(spec["title"]),
            bpm=float(spec["bpm"]),
        )

        t = 0.0
        for idx, sn in enumerate(spec["notes"]):
            frame = engine.process_human_note_on(
                sn.pitch,
                sn.velocity,
                ts=t,
                duration_s=sn.duration_s,
                emit_to_guard=True,
            )
            if frame is None:
                continue

            # Asynchronous Deep Loop update (reads tracker snapshot without mutating IOI/motif history)
            if idx % 2 == 1:
                latest = engine.tracker.latest_analysis()
                if latest is not None:
                    directive = director.request_direction(latest, current_stage=frame.stage, now=t)
                    engine.set_directive(directive)

            sess.frames.append(frame)
            sess.pass_indices.append(sn.pass_index)

            # Record human melody audio event
            sess.note_events.append(
                AudioNoteEvent(
                    start_s=t,
                    duration_s=sn.duration_s,
                    pitch=sn.pitch,
                    velocity=sn.velocity,
                    una_corda_cc67=0,
                    is_human=True,
                    role="melody",
                )
            )

            # Record validated AI accompaniment/obligato events & verify safety invariants
            locked = {sn.pitch + d for d in range(-2, 3)}
            ai_on_cmds = [c for c in frame.midi_commands if c.is_on]
            ai_pitches: list[int] = []
            for vn, cmd in zip(frame.planned_ai_notes, ai_on_cmds):
                ai_p = cmd.pitch
                ai_pitches.append(ai_p)
                if ai_p in locked:
                    sess.finger_collisions += 1
                abs_diff = abs(ai_p - sn.pitch)
                pc_diff = (ai_p - sn.pitch) % 12
                if abs_diff == 1 or (pc_diff in (1, 11) and abs_diff <= 13):
                    sess.unintended_m2_collisions += 1
                sess.note_events.append(
                    AudioNoteEvent(
                        start_s=t + vn.delay_s,
                        duration_s=vn.duration_s,
                        pitch=ai_p,
                        velocity=cmd.velocity,
                        una_corda_cc67=frame.una_corda_cc67,
                        is_human=False,
                        role=cmd.role,
                    )
                )

            # Check Low-Interval Limit below C3 (MIDI 48)
            ordered_ai = sorted(set(ai_pitches))
            for i in range(len(ordered_ai) - 1):
                if ordered_ai[i] < LOW_INTERVAL_LIMIT_MIDI and ordered_ai[i + 1] < LOW_INTERVAL_LIMIT_MIDI:
                    diff = ordered_ai[i + 1] - ordered_ai[i]
                    if diff != 7 and diff < 12:
                        sess.muddy_bass_violations += 1

            for pc in frame.pedal_commands:
                sess.pedal_events.append(AudioPedalEvent(time_s=pc.ts, cc=pc.cc, value=pc.value))

            engine.process_human_note_off(sn.pitch, ts=t + sn.duration_s)
            t += sn.duration_s + sn.gap_after_s

        self.sessions[session_id] = sess
        return {
            "session_id": session_id,
            "scenario": scenario,
            "title": sess.title,
            "total_frames": len(sess.frames),
            "duration_s": round(t, 2),
        }

    def analyze_session_quality(self, session_id: str) -> dict[str, Any]:
        if session_id not in self.sessions:
            raise ValueError(f"Unknown session_id: {session_id}")
        sess = self.sessions[session_id]
        frames = sess.frames
        latencies = sorted(f.fast_latency_ms for f in frames)
        p99_idx = min(len(latencies) - 1, round(len(latencies) * 0.99))

        def _stage_stats(stage_num: int) -> dict[str, Any]:
            st_frames = [f for f in frames if f.stage == stage_num]
            if not st_frames:
                return {"count": 0, "mean_span": 0.0, "mean_voices": 0.0, "mean_velocity": 0.0}
            spans = []
            voices = []
            vels = []
            for f in st_frames:
                ps = [n.pitch for n in f.planned_ai_notes]
                spans.append((max(ps) - min(ps)) if len(ps) >= 2 else 0)
                voices.append(len(ps))
                vels.extend(n.velocity for n in f.planned_ai_notes)
            return {
                "count": len(st_frames),
                "mean_span": round(sum(spans) / len(spans), 2),
                "mean_voices": round(sum(voices) / len(voices), 2),
                "mean_velocity": round(sum(vels) / max(1, len(vels)), 2),
            }

        s1 = _stage_stats(1)
        s4 = _stage_stats(4)
        s5 = _stage_stats(5)

        # Grandeur score combines span expansion, Stage 4 polyphony, dynamic contrast, and pedal modulation
        span_ratio = round(s4["mean_span"] / max(1.0, s1["mean_span"]), 2) if s4["count"] else 1.0
        voice_ratio = round(s4["mean_voices"] / max(1.0, s1["mean_voices"]), 2) if s4["count"] else 1.0
        vel_delta = max(0.0, s4["mean_velocity"] - s1["mean_velocity"]) if s4["count"] else 0.0

        # Reharmonization variety across passes
        pass_chords: dict[int, set[str]] = {}
        for f, p_idx in zip(frames, sess.pass_indices):
            pass_chords.setdefault(p_idx, set()).add(f.chord_symbol)
        distinct_signatures = {tuple(sorted(chords)) for chords in pass_chords.values()}
        reharm_rate = round(len(distinct_signatures) / max(1, len(pass_chords)), 3)

        # Breath-gap obligato response vs dense suppression
        breath_frames = [f for f in frames if f.is_breathing_gap and 2 <= f.stage <= 4]
        breath_hits = sum(1 for f in breath_frames if f.obligato_triggered)
        breath_rate = round(breath_hits / max(1, len(breath_frames)), 3) if breath_frames else 1.0

        dense_frames = [f for f in frames if not f.is_breathing_gap and f.human_duration_s <= 0.25]
        dense_clean = sum(1 for f in dense_frames if not f.obligato_triggered)
        dense_suppression_rate = round(dense_clean / max(1, len(dense_frames)), 3) if dense_frames else 1.0

        cc64_vals = [f.damper_cc64 for f in frames]
        cc67_vals = [f.una_corda_cc67 for f in frames]
        damper_drive_rate = round(sum(1 for v in cc64_vals if v > 0) / max(1, len(frames)), 3)
        una_drive_rate = round((max(cc67_vals) - min(cc67_vals)) / 127.0, 3) if cc67_vals else 0.0
        repedal_count = sum(1 for f in frames if f.repedaled)

        basses = [min(n.pitch for n in f.planned_ai_notes) for f in frames if f.planned_ai_notes]
        bass_steps = [abs(basses[i + 1] - basses[i]) for i in range(len(basses) - 1)]
        avg_bass_step = round(sum(bass_steps) / max(1, len(bass_steps)), 2)
        dup_frames = sum(
            1
            for f in frames
            if len([n.pitch for n in f.planned_ai_notes]) != len({n.pitch for n in f.planned_ai_notes})
        )

        lat_limit = 50.0 if os.environ.get("CI") else 15.0
        safety_ok = (
            sess.finger_collisions == 0
            and sess.unintended_m2_collisions == 0
            and sess.muddy_bass_violations == 0
            and latencies[p99_idx] < 15.0
            and max(latencies) < lat_limit
        )

        grandeur_score = round(
            min(
                100.0,
                (30.0 if safety_ok else 0.0)
                + min(22.0, span_ratio * 11.0)
                + min(18.0, voice_ratio * 8.0)
                + min(15.0, vel_delta * 0.45)
                + min(15.0, una_drive_rate * 18.0),
            ),
            2,
        )

        return {
            "session_id": session_id,
            "scenario": sess.scenario,
            "max_fast_latency_ms": max(latencies),
            "p99_fast_latency_ms": latencies[p99_idx],
            "finger_collisions": sess.finger_collisions,
            "unintended_m2_collisions": sess.unintended_m2_collisions,
            "muddy_bass_violations": sess.muddy_bass_violations,
            "duplicate_pitch_frames": dup_frames,
            "avg_bass_step_semitones": avg_bass_step,
            "stages_visited": sorted({f.stage for f in frames}),
            "stage_1": s1,
            "stage_4": s4,
            "stage_5": s5,
            "grandeur_expansion_ratio": span_ratio,
            "grandeur_score": grandeur_score,
            "reharmonization_variety_rate": reharm_rate,
            "obligato_breath_response_rate": breath_rate,
            "dense_passage_suppression_rate": dense_suppression_rate,
            "damper_pedal_activity_rate": damper_drive_rate,
            "una_corda_dynamic_range": una_drive_rate,
            "repedal_count": repedal_count,
            "safety_passed": safety_ok,
        }

    def export_comparison_demo(
        self,
        session_id: str,
        output_dir: Path | None = None,
        output_prefix: str | None = None,
    ) -> dict[str, Any]:
        if session_id not in self.sessions:
            raise ValueError(f"Unknown session_id: {session_id}")
        sess = self.sessions[session_id]
        out_dir = output_dir or self.output_root
        out_dir.mkdir(parents=True, exist_ok=True)
        prefix = output_prefix or sess.scenario

        solo_mid, solo_mp3 = render_session_audio_and_midi(
            sess.note_events,
            sess.pedal_events,
            midi_path=out_dir / f"{prefix}_solo.mid",
            mp3_path=out_dir / f"{prefix}_solo.mp3",
            include_ai=False,
            bpm=sess.bpm,
        )
        full_mid, full_mp3 = render_session_audio_and_midi(
            sess.note_events,
            sess.pedal_events,
            midi_path=out_dir / f"{prefix}_full.mid",
            mp3_path=out_dir / f"{prefix}_full.mp3",
            include_ai=True,
            bpm=sess.bpm,
        )

        # Build timeline JSON for web-demo / UI playback synchronization
        timeline = []
        t_cursor = 0.0
        for f, sn in zip(sess.frames, SCENARIOS[sess.scenario]["notes"]):
            timeline.append(
                {
                    "time_s": round(t_cursor, 3),
                    "duration_s": round(sn.duration_s, 3),
                    "fast_latency_ms": f.fast_latency_ms,
                    "stage": f.stage,
                    "stage_label": f.stage_label,
                    "arc_energy": f.arc_energy,
                    "key_label": f.key_label,
                    "vex_key_sig": f.vex_key_sig,
                    "chord_symbol": f.chord_symbol,
                    "roman_numeral": f.roman_numeral,
                    "motif_repeat_count": f.motif_repeat_count,
                    "estimated_bpm": f.estimated_bpm,
                    "damper_cc64": f.damper_cc64,
                    "una_corda_cc67": f.una_corda_cc67,
                    "obligato_triggered": f.obligato_triggered,
                    "repedaled": f.repedaled,
                    "rationale_ja": f.rationale_ja,
                    "human": {
                        "pitch": f.human_pitch,
                        "velocity": f.human_velocity,
                        "vex_key": f.human_vex_key,
                    },
                    "ai": [
                        {
                            "pitch": vn.pitch,
                            "velocity": vn.velocity,
                            "delay_s": vn.delay_s,
                            "duration_s": vn.duration_s,
                            "role": vn.role,
                            "vex_key": vk,
                        }
                        for vn, vk in zip(
                            f.planned_ai_notes,
                            f.ai_vex_keys + f.obligato_vex_keys,
                        )
                    ],
                }
            )
            t_cursor += sn.duration_s + sn.gap_after_s

        timeline_path = out_dir / f"{prefix}_timeline.json"
        timeline_path.write_text(
            json.dumps(
                {
                    "scenario": sess.scenario,
                    "title": sess.title,
                    "bpm": sess.bpm,
                    "duration_s": round(t_cursor + 2.0, 2),
                    "timeline": timeline,
                },
                ensure_ascii=False,
                indent=2,
            ),
            encoding="utf-8",
        )

        return {
            "solo_midi": str(solo_mid),
            "solo_mp3": str(solo_mp3),
            "full_midi": str(full_mid),
            "full_mp3": str(full_mp3),
            "timeline_json": str(timeline_path),
        }


MCP_TOOLS = [
    {
        "name": "simulate_melody_session",
        "description": "Simulate a human monophonic piano performance scenario through the real-time accompaniment engine.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "scenario": {
                    "type": "string",
                    "enum": sorted(SCENARIOS.keys()),
                }
            },
            "required": ["scenario"],
        },
    },
    {
        "name": "analyze_session_quality",
        "description": "Analyze latency, safety collisions, Low-Interval Limit compliance, Stage 1->4->5 grandeur, reharmonization variety, and dual-pedal rates.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
    },
    {
        "name": "export_comparison_demo",
        "description": "Export Solo vs Full comparison MIDI, MP3, and synchronized timeline JSON for a simulated session.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "output_prefix": {"type": "string"},
            },
            "required": ["session_id"],
        },
    },
]


def handle_mcp_request(req: dict[str, Any], service: PianoSimService) -> dict[str, Any] | None:
    """Handle one JSON-RPC 2.0 MCP message."""
    method = req.get("method")
    req_id = req.get("id")
    params = req.get("params") or {}

    if method == "notifications/initialized":
        return None
    if method == "initialize":
        return {
            "jsonrpc": "2.0",
            "id": req_id,
            "result": {
                "protocolVersion": "2024-11-05",
                "capabilities": {"tools": {}},
                "serverInfo": {"name": "strata-piano-sim-mcp", "version": "5.0.0"},
            },
        }
    if method == "tools/list":
        return {"jsonrpc": "2.0", "id": req_id, "result": {"tools": MCP_TOOLS}}
    if method == "tools/call":
        name = params.get("name")
        args = params.get("arguments") or {}
        try:
            if name == "simulate_melody_session":
                out = service.simulate_melody_session(str(args.get("scenario", "scenario_1_grand_arch")))
            elif name == "analyze_session_quality":
                out = service.analyze_session_quality(str(args["session_id"]))
            elif name == "export_comparison_demo":
                out = service.export_comparison_demo(
                    str(args["session_id"]),
                    output_prefix=args.get("output_prefix"),
                )
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Unknown tool: {name}"},
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "result": {"content": [{"type": "text", "text": json.dumps(out, ensure_ascii=False)}]},
            }
        except (KeyError, ValueError) as exc:
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32602, "message": str(exc)},
            }

    return {
        "jsonrpc": "2.0",
        "id": req_id,
        "error": {"code": -32601, "message": f"Unsupported method: {method}"},
    }


def main() -> int:
    service = PianoSimService()
    for raw_line in sys.stdin:
        line = raw_line.strip()
        if not line:
            continue
        try:
            msg = json.loads(line)
        except json.JSONDecodeError:
            continue
        resp = handle_mcp_request(msg, service)
        if resp is not None:
            sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
            sys.stdout.flush()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

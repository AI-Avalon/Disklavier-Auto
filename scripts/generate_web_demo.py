"""Generate real Sync-Strata (Sync-M 125B) + FastLayerer showcase audio (MP3) and synchronized JSON data for web-demo/."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

from strata_piano.audio_synth import SynthNoteEvent, export_mp3, synthesize_concert_piano
from strata_piano.config import load_config
from strata_piano.deep_director import DeepDirector
from strata_piano.demo_runner import SCENARIOS
from strata_piano.fast_layerer import FastLayerer
from strata_piano.midi_guard import MidiGuard
from strata_piano.music_theory import spell_pitch


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    out_dir = root / "web-demo"
    audio_dir = out_dir / "audio"
    data_dir = out_dir / "data"
    audio_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    cfg = load_config()
    cfg.sync_strata_timeout_s = 18.0
    cfg.sync_strata_tail_skip = 4

    director = DeepDirector(cfg, start_worker=False)
    probe = director.test_connection(run_inference_probe=True)
    live_strata = bool(probe.get("ok"))
    print(f"Sync-Strata live probe: ok={live_strata}, detail={probe}")

    manifest_scenarios = []

    for scenario_id, scen in SCENARIOS.items():
        guard = MidiGuard(cfg.calibration)
        layerer = FastLayerer(director, guard, start_scheduler=False)
        layerer.preferred_tonality = scen.tonality

        solo_events: list[SynthNoteEvent] = []
        layered_events: list[SynthNoteEvent] = []
        timeline: list[dict] = []

        t_cursor = 0.25
        # Query Sync-Strata at phrase boundaries (pass transitions & start) for authentic 125B MoE annotations
        phrase_indices = {0, 8, 16} if len(scen.notes) >= 18 else {0, len(scen.notes) // 2}

        for idx, note in enumerate(scen.notes):
            if idx in phrase_indices:
                recent_p = [n.pitch for n in scen.notes[max(0, idx - 6) : idx + 1]]
                recent_v = [n.velocity for n in scen.notes[max(0, idx - 6) : idx + 1]]
                rep_pass = 1 if idx < 8 else (2 if idx < 16 else 3)
                director.process_once_sync(
                    {
                        "recent_pitches": recent_p,
                        "recent_velocities": recent_v,
                        "recent_iois_ms": [round(note.step_s * 1000.0, 1)],
                        "repetition_pass": rep_pass,
                        "note_count": idx + 1,
                        "tonality_hint": scen.tonality,
                    }
                )

            trace = layerer.handle_human_note_on(note.pitch, note.velocity, ts=t_cursor, emit_immediately=False)
            layerer.handle_human_note_off(note.pitch, ts=t_cursor + note.dur_s)

            # Release AI notes in guard state cleanly for next step accounting
            for p in guard.active_ai_pitches():
                guard.release_ai_note(p, ts=t_cursor + note.dur_s, emit=False)

            solo_events.append(
                SynthNoteEvent(
                    start_s=t_cursor,
                    duration_s=note.dur_s,
                    pitch=note.pitch,
                    velocity=note.velocity,
                    damper_cc64=24,
                    una_corda_cc67=0,
                    is_human=True,
                )
            )
            layered_events.append(
                SynthNoteEvent(
                    start_s=t_cursor,
                    duration_s=note.dur_s,
                    pitch=note.pitch,
                    velocity=note.velocity,
                    damper_cc64=trace.damper_cc64,
                    una_corda_cc67=trace.una_corda_cc67,
                    is_human=True,
                )
            )
            for ai in trace.ai_notes:
                ai_start = t_cursor + (ai["delay_ms"] / 1000.0)
                ai_dur = max(0.28, ai["duration_ms"] / 1000.0)
                layered_events.append(
                    SynthNoteEvent(
                        start_s=ai_start,
                        duration_s=ai_dur,
                        pitch=int(ai["pitch"]),
                        velocity=int(ai["velocity"]),
                        damper_cc64=trace.damper_cc64,
                        una_corda_cc67=trace.una_corda_cc67,
                        is_human=False,
                    )
                )
                if ai.get("suspension_target_pitch") and ai.get("suspension_resolve_ms"):
                    res_start = ai_start + (ai["suspension_resolve_ms"] / 1000.0)
                    layered_events.append(
                        SynthNoteEvent(
                            start_s=res_start,
                            duration_s=max(0.24, ai_dur - (ai["suspension_resolve_ms"] / 1000.0)),
                            pitch=int(ai["suspension_target_pitch"]),
                            velocity=max(20, int(ai["velocity"]) - 4),
                            damper_cc64=trace.damper_cc64,
                            una_corda_cc67=trace.una_corda_cc67,
                            is_human=False,
                        )
                    )

            _, h_vex = spell_pitch(note.pitch, scen.tonality)
            field = director.get_field_snapshot()
            timeline.append(
                {
                    "seq": idx + 1,
                    "t_s": round(t_cursor, 3),
                    "dur_s": note.dur_s,
                    "human": {
                        "pitch": note.pitch,
                        "name": trace.human_name,
                        "vex_key": h_vex,
                        "velocity": note.velocity,
                    },
                    "ai": trace.ai_notes,
                    "tonality": trace.tonality,
                    "key_signature": field.key_signature,
                    "repetition_pass": trace.repetition_pass,
                    "chord_symbol": trace.active_chord_symbol,
                    "chord_roman": trace.active_chord_roman,
                    "progression": [s.to_dict() for s in field.progression],
                    "active_step_idx": field.active_step_idx,
                    "voice_allocation": field.voice_allocation.to_dict(),
                    "damper_cc64": trace.damper_cc64,
                    "una_corda_cc67": trace.una_corda_cc67,
                    "fast_latency_ms": trace.fast_latency_ms,
                    "director_backend": trace.director_backend,
                    "director_inference_ms": trace.director_inference_ms,
                    "director_tok_s": trace.director_tok_s,
                    "analysis_ja": trace.analysis_ja,
                    "rejected_option_ja": trace.rejected_option_ja,
                    "pedal_note_ja": field.pedal.pedal_note_ja,
                    "collision_detours": trace.collision_detours,
                    "dissonance_slides": trace.dissonance_slides,
                    "polyphony_total": 1 + len(trace.ai_notes),
                }
            )
            t_cursor += note.step_s

        solo_audio = synthesize_concert_piano(solo_events, sample_rate=44100, tail_s=2.0)
        layered_audio = synthesize_concert_piano(layered_events, sample_rate=44100, tail_s=2.4)

        solo_mp3_rel = f"audio/{scenario_id}_solo.mp3"
        layered_mp3_rel = f"audio/{scenario_id}_layered.mp3"
        export_mp3(solo_audio, out_dir / solo_mp3_rel)
        export_mp3(layered_audio, out_dir / layered_mp3_rel)

        duration_s = round(len(layered_audio) / 44100.0, 2)
        data_rel = f"data/{scenario_id}.json"
        payload = {
            "scenario_id": scenario_id,
            "title_ja": scen.title_ja,
            "subtitle_ja": scen.subtitle_ja,
            "tonality": scen.tonality,
            "duration_s": duration_s,
            "solo_mp3": f"./{solo_mp3_rel}",
            "layered_mp3": f"./{layered_mp3_rel}",
            "sync_strata_verified": live_strata,
            "timeline": timeline,
        }
        (out_dir / data_rel).write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

        manifest_scenarios.append(
            {
                "id": scenario_id,
                "title_ja": scen.title_ja,
                "subtitle_ja": scen.subtitle_ja,
                "tonality": scen.tonality,
                "duration_s": duration_s,
                "data_path": f"./{data_rel}",
                "solo_mp3": f"./{solo_mp3_rel}",
                "layered_mp3": f"./{layered_mp3_rel}",
                "note_count": len(timeline),
                "max_fast_ms": round(max(item["fast_latency_ms"] for item in timeline), 3),
                "director_backend": timeline[-1]["director_backend"],
                "director_tok_s": max(item["director_tok_s"] for item in timeline),
            }
        )
        print(f"Generated {scenario_id}: {len(timeline)} notes, duration={duration_s}s, backend={timeline[-1]['director_backend']}")

    manifest = {
        "generated_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "sync_strata_live_used": live_strata,
        "model": "Qwen3.8-Flash-Next 125B MoE (Sync-M)" if live_strata else "TheoryDirector",
        "scenarios": manifest_scenarios,
    }
    (data_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("web-demo manifest written successfully.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

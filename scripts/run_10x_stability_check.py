"""10-iteration end-to-end stability, latency, collision-safety, and diction verification."""
from __future__ import annotations

import json
import time
from pathlib import Path

from strata_piano.config import load_config
from strata_piano.deep_director import DeepDirector
from strata_piano.demo_runner import SCENARIOS
from strata_piano.fast_layerer import FastLayerer
from strata_piano.logic_validator import detect_violations
from strata_piano.midi_guard import MidiGuard


def main() -> int:
    cfg = load_config()
    cfg.sync_strata_timeout_s = 12.0
    director = DeepDirector(cfg, start_worker=False)

    results = []
    for run_idx in range(1, 11):
        scen_id = list(SCENARIOS.keys())[(run_idx - 1) % len(SCENARIOS)]
        scen = SCENARIOS[scen_id]
        guard = MidiGuard(cfg.calibration)
        layerer = FastLayerer(director, guard, start_scheduler=False)
        layerer.preferred_tonality = scen.tonality

        fast_times = []
        collisions = 0
        clashes = 0
        diction_errors = 0
        poly_peak = 0
        t = 10.0 + run_idx * 50.0

        for n in scen.notes:
            tr = layerer.handle_human_note_on(n.pitch, n.velocity, ts=t, emit_immediately=False)
            fast_times.append(tr.fast_latency_ms)
            poly_peak = max(poly_peak, tr.polyphony_total)

            if detect_violations(tr.analysis_ja) or not (40 <= len(tr.analysis_ja) <= 65):
                diction_errors += 1

            for ai in tr.ai_notes:
                if abs(int(ai["pitch"]) - n.pitch) <= 2:
                    collisions += 1
                if not ai.get("suspension_target_pitch") and abs(int(ai["pitch"]) - n.pitch) % 12 in (1, 11):
                    clashes += 1

            layerer.handle_human_note_off(n.pitch, ts=t + n.dur_s)
            for p in guard.active_ai_pitches():
                guard.release_ai_note(p, ts=t + n.dur_s, emit=False)
            t += n.step_s

        panic_ms = guard.panic(emit=False)
        max_fast = round(max(fast_times), 3)
        assert max_fast < 15.0, f"Run {run_idx}: Fast Loop {max_fast}ms >= 15ms"
        assert collisions == 0, f"Run {run_idx}: {collisions} key collisions"
        assert clashes == 0, f"Run {run_idx}: {clashes} dissonance clashes"
        assert diction_errors == 0, f"Run {run_idx}: {diction_errors} diction errors"
        assert poly_peak <= 30, f"Run {run_idx}: polyphony {poly_peak} > 30"
        assert panic_ms < 10.0, f"Run {run_idx}: panic {panic_ms}ms >= 10ms"

        results.append(
            {
                "iteration": run_idx,
                "scenario": scen_id,
                "max_fast_ms": max_fast,
                "poly_peak": poly_peak,
                "panic_ms": round(panic_ms, 3),
                "pass": True,
            }
        )

    out_path = Path(__file__).resolve().parents[1] / "data" / "telemetry" / "stability_10x_report.json"
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(json.dumps({"timestamp": time.time(), "runs": results}, indent=2), encoding="utf-8")
    print(f"10x stability check PASSED (max fast loop across 10 runs = {max(r['max_fast_ms'] for r in results)} ms).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

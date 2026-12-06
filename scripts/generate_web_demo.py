"""Generate static web-demo/ audio, MIDI, and timeline manifest from MCP simulation demos."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

from mcp.piano_sim_mcp import SCENARIOS, PianoSimService


def main() -> int:
    root = Path(__file__).resolve().parents[1]
    demos_dir = root / "docs" / "demos"
    web_demo_dir = root / "web-demo"
    audio_dir = web_demo_dir / "audio"
    data_dir = web_demo_dir / "data"
    audio_dir.mkdir(parents=True, exist_ok=True)
    data_dir.mkdir(parents=True, exist_ok=True)

    # Keep VexFlow Grand Staff script synchronized with live studio UI
    shutil.copy2(root / "src" / "strata" / "web" / "static" / "grand_staff.js", web_demo_dir / "grand_staff.js")

    svc = PianoSimService(output_root=demos_dir)
    manifest_scenarios = []

    for sc, meta in SCENARIOS.items():
        solo_mp3 = demos_dir / f"{sc}_solo.mp3"
        full_mp3 = demos_dir / f"{sc}_full.mp3"
        solo_mid = demos_dir / f"{sc}_solo.mid"
        full_mid = demos_dir / f"{sc}_full.mid"
        tl_json = demos_dir / f"{sc}_timeline.json"

        if not (solo_mp3.exists() and full_mp3.exists() and solo_mid.exists() and full_mid.exists() and tl_json.exists()):
            sim = svc.simulate_melody_session(sc)
            svc.export_comparison_demo(sim["session_id"], output_dir=demos_dir)

        shutil.copy2(solo_mp3, audio_dir / f"{sc}_solo.mp3")
        shutil.copy2(full_mp3, audio_dir / f"{sc}_full.mp3")
        shutil.copy2(solo_mid, audio_dir / f"{sc}_solo.mid")
        shutil.copy2(full_mid, audio_dir / f"{sc}_full.mid")
        shutil.copy2(tl_json, data_dir / f"{sc}_timeline.json")

        tl_data = json.loads((data_dir / f"{sc}_timeline.json").read_text(encoding="utf-8"))
        manifest_scenarios.append(
            {
                "id": sc,
                "title": str(meta["title"]),
                "description": str(meta["description"]),
                "bpm": tl_data["bpm"],
                "duration_s": tl_data["duration_s"],
                "data_path": f"./data/{sc}_timeline.json",
                "solo_mp3": f"./audio/{sc}_solo.mp3",
                "full_mp3": f"./audio/{sc}_full.mp3",
                "solo_midi": f"./audio/{sc}_solo.mid",
                "full_midi": f"./audio/{sc}_full.mid",
            }
        )

    manifest = {"version": "5.0.0", "scenarios": manifest_scenarios}
    (data_dir / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"Generated static web-demo bundle ({len(manifest_scenarios)} scenarios) at {web_demo_dir}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

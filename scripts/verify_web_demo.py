"""Verify static web-demo bundle integrity for GitHub Pages and CI."""
from __future__ import annotations

import json
import re
from pathlib import Path

from strata.diction_guard import validate_diction


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "web-demo"
    required = [
        "index.html",
        "style.css",
        "app.js",
        "grand_staff.js",
        "favicon.ico",
        "vendor/vexflow-bravura.js",
        "vendor/VEXFLOW_LICENSE.txt",
        "data/manifest.json",
    ]
    for rel in required:
        p = root / rel
        assert p.exists(), f"Missing required web-demo file: {rel}"

    html = (root / "index.html").read_text(encoding="utf-8")
    for ref in ("./style.css", "./app.js", "./grand_staff.js", "./vendor/vexflow-bravura.js"):
        assert ref in html, f"web-demo/index.html missing relative reference {ref}"
    assert "/static/" not in html, "web-demo must not reference FastAPI /static/ paths"
    visible_html = re.sub(r"<[^>]+>", " ", html)
    assert not validate_diction(visible_html), f"Diction violations in web-demo/index.html: {validate_diction(visible_html)}"

    (root / "style.css").read_text(encoding="utf-8")
    (root / "app.js").read_text(encoding="utf-8")

    manifest = json.loads((root / "data" / "manifest.json").read_text(encoding="utf-8"))
    scenarios = manifest.get("scenarios") or []
    assert len(scenarios) == 4, f"Expected 4 showcase scenarios, got {len(scenarios)}"

    for sc in scenarios:
        for key in ("data_path", "solo_mp3", "full_mp3", "solo_midi", "full_midi"):
            rel = sc[key].lstrip("./")
            fp = root / rel
            assert fp.exists(), f"Missing asset {rel}"
            assert fp.stat().st_size > 150, f"Asset empty: {rel}"

        sc_json = json.loads((root / sc["data_path"].lstrip("./")).read_text(encoding="utf-8"))
        timeline = sc_json.get("timeline") or []
        assert len(timeline) >= 15, f"Scenario {sc['id']} timeline too short"
        for item in timeline:
            assert item["fast_latency_ms"] < 15.0, f"Fast loop exceeded 15ms: {item['fast_latency_ms']}"
            assert not validate_diction(item.get("rationale_ja", "")), f"Diction violation in {sc['id']}"
            hp = item["human"]["pitch"]
            for ai in item["ai"]:
                assert abs(ai["pitch"] - hp) > 2, f"Finger collision in demo data: human={hp}, ai={ai['pitch']}"

    oversized = [str(p) for p in root.rglob("*") if p.is_file() and p.stat().st_size > 25 * 1024 * 1024]
    assert not oversized, f"Oversized files (>25MB): {oversized}"
    print(f"web-demo integrity verified ({len(scenarios)} scenarios, Solo+Full MP3/MIDI, 0 collisions).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

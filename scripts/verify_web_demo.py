"""Verify static web-demo bundle integrity for GitHub Pages and CI."""
from __future__ import annotations

import json
import sys
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parents[1] / "web-demo"
    required = [
        "index.html",
        "style.css",
        "app.js",
        "favicon.ico",
        "vendor/vexflow-bravura.js",
        "vendor/VEXFLOW_LICENSE.txt",
        "data/manifest.json",
    ]
    for rel in required:
        p = root / rel
        assert p.exists(), f"Missing required web-demo file: {rel}"

    html = (root / "index.html").read_text(encoding="utf-8")
    assert "./style.css" in html and "./app.js" in html and "./vendor/vexflow-bravura.js" in html, (
        "web-demo/index.html must use relative ./ asset paths"
    )
    assert "/static/" not in html, "web-demo must not reference FastAPI /static/ paths"
    (root / "style.css").read_text(encoding="utf-8")
    (root / "app.js").read_text(encoding="utf-8")

    manifest = json.loads((root / "data" / "manifest.json").read_text(encoding="utf-8"))
    scenarios = manifest.get("scenarios") or []
    assert len(scenarios) == 3, f"Expected 3 showcase scenarios, got {len(scenarios)}"

    for sc in scenarios:
        data_rel = sc["data_path"].lstrip("./")
        solo_rel = sc["solo_mp3"].lstrip("./")
        layered_rel = sc["layered_mp3"].lstrip("./")
        for rel in (data_rel, solo_rel, layered_rel):
            fp = root / rel
            assert fp.exists(), f"Missing asset {rel}"
            assert fp.stat().st_size > 1024, f"Asset too small / empty: {rel}"

        sc_json = json.loads((root / data_rel).read_text(encoding="utf-8"))
        timeline = sc_json.get("timeline") or []
        assert len(timeline) >= 12, f"Scenario {sc['id']} timeline too short"
        for item in timeline:
            assert item["fast_latency_ms"] < 15.0, f"Fast loop exceeded 15ms: {item['fast_latency_ms']}"
            hp = item["human"]["pitch"]
            for ai in item["ai"]:
                assert abs(ai["pitch"] - hp) > 2, f"Key collision in demo data: human={hp}, ai={ai['pitch']}"

    oversized = [str(p) for p in root.rglob("*") if p.is_file() and p.stat().st_size > 25 * 1024 * 1024]
    assert not oversized, f"Oversized files (>25MB): {oversized}"
    print(f"web-demo integrity verified ({len(scenarios)} scenarios, Solo+Layered MP3s, 0 collisions).")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

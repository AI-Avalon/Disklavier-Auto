"""API and WebSocket tests for FastAPI live stage server."""
from __future__ import annotations

import os
import time

from fastapi.testclient import TestClient

from strata.server import create_app


def test_server_endpoints_and_websocket() -> None:
    app = create_app(connect_midi=False)
    tc = TestClient(app)

    assert tc.get("/").status_code == 200
    assert tc.get("/favicon.ico").status_code == 200
    assert tc.get("/static/style.css").status_code == 200
    assert tc.get("/static/grand_staff.js").status_code == 200

    st = tc.get("/api/status").json()
    assert st["latest"] is not None
    assert st["audio_mode"] == "full"

    assert tc.post("/api/audio_mode", json={"audio_mode": "solo"}).json()["audio_mode"] == "solo"
    assert tc.post("/api/mode", json={"mode": "MAC_LOCAL_ONLY"}).json()["mode"] == "MAC_LOCAL_ONLY"

    note_resp = tc.post("/api/note", json={"pitch": 69, "velocity": 82, "duration_s": 0.6})
    assert note_resp.status_code == 200
    frame = note_resp.json()["frame"]
    assert frame["fast_latency_ms"] < (50.0 if os.environ.get("CI") else 15.0)
    assert "！" not in frame["rationale_ja"]

    # WebSocket live telemetry stream
    with tc.websocket_connect("/ws/live") as ws:
        msg = ws.receive_json()
        assert "guard" in msg and "director" in msg

    # Start and stop demo + panic
    assert tc.post("/api/demo/start", json={"scenario": "scenario_1_grand_arch"}).status_code == 200
    time.sleep(0.15)
    panic_resp = tc.post("/api/panic").json()
    assert panic_resp["ok"] is True
    assert panic_resp["panic_ms"] < (25.0 if os.environ.get("CI") else 10.0)

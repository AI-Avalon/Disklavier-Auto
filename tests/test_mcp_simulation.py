"""Tests for stdio JSON-RPC MCP simulation server and 4-scenario musicality & safety gates."""
from __future__ import annotations

import json
import os
from pathlib import Path

from mcp.piano_sim_mcp import SCENARIOS, PianoSimService, handle_mcp_request


def test_mcp_jsonrpc_lifecycle_and_all_4_scenarios(tmp_path: Path) -> None:
    svc = PianoSimService(output_root=tmp_path)

    init_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 1, "method": "initialize"}, svc)
    assert init_resp is not None and init_resp["result"]["serverInfo"]["name"] == "strata-piano-sim-mcp"

    tools_resp = handle_mcp_request({"jsonrpc": "2.0", "id": 2, "method": "tools/list"}, svc)
    assert tools_resp is not None
    tool_names = {t["name"] for t in tools_resp["result"]["tools"]}
    assert tool_names == {"simulate_melody_session", "analyze_session_quality", "export_comparison_demo"}

    for idx, sc in enumerate(SCENARIOS, start=10):
        sim_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": idx,
                "method": "tools/call",
                "params": {"name": "simulate_melody_session", "arguments": {"scenario": sc}},
            },
            svc,
        )
        assert sim_resp is not None
        sim_data = json.loads(sim_resp["result"]["content"][0]["text"])
        sid = sim_data["session_id"]

        qual_resp = handle_mcp_request(
            {
                "jsonrpc": "2.0",
                "id": idx + 100,
                "method": "tools/call",
                "params": {"name": "analyze_session_quality", "arguments": {"session_id": sid}},
            },
            svc,
        )
        assert qual_resp is not None
        qual = json.loads(qual_resp["result"]["content"][0]["text"])

        assert qual["safety_passed"] is True
        assert qual["p99_fast_latency_ms"] < 15.0
        assert qual["max_fast_latency_ms"] < (50.0 if os.environ.get("CI") else 15.0)
        assert qual["finger_collisions"] == 0
        assert qual["unintended_m2_collisions"] == 0
        assert qual["muddy_bass_violations"] == 0
        assert qual["duplicate_pitch_frames"] == 0
        assert qual["grandeur_expansion_ratio"] >= 2.0
        assert qual["reharmonization_variety_rate"] >= 0.75
        assert qual["obligato_breath_response_rate"] >= 0.75
        assert qual["dense_passage_suppression_rate"] == 1.0
        assert qual["damper_pedal_activity_rate"] == 1.0
        assert qual["una_corda_dynamic_range"] >= 0.5

    # Export Solo vs Full comparison for scenario 1
    first_sid = next(iter(svc.sessions.keys()))
    exp_resp = handle_mcp_request(
        {
            "jsonrpc": "2.0",
            "id": 999,
            "method": "tools/call",
            "params": {"name": "export_comparison_demo", "arguments": {"session_id": first_sid}},
        },
        svc,
    )
    assert exp_resp is not None
    exported = json.loads(exp_resp["result"]["content"][0]["text"])
    assert Path(exported["solo_mp3"]).exists()
    assert Path(exported["full_mp3"]).exists()
    assert Path(exported["solo_midi"]).exists()
    assert Path(exported["full_midi"]).exists()
    assert Path(exported["timeline_json"]).exists()

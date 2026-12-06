"""Tests for RTX 3070 remote director server, GPU single-backend detection, auth, Cloudflare fallback, and 1500ms failover."""
from __future__ import annotations

import httpx
import pytest
from fastapi.testclient import TestClient

from strata.hybrid_director_client import HybridDirectorClient
from strata.melody_tracker import MelodyTracker
from strata.remote_director_server import create_remote_director_app, detect_single_gpu_backend


def _sample_analysis():
    tr = MelodyTracker()
    tr.ingest_note(62, 70, 0.0, 0.5)
    tr.ingest_note(65, 74, 0.5, 0.5)
    return tr.ingest_note(69, 80, 1.0, 0.7)


def test_single_gpu_backend_autodection_avoids_vram_contention(monkeypatch: pytest.MonkeyPatch) -> None:
    def fake_get(url: str, timeout: float = 0.6):
        req = httpx.Request("GET", url)
        if url.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "sync-strata-125b"}]}, request=req)
        if url.endswith("/api/tags"):
            return httpx.Response(200, json={"models": [{"name": "qwen2.5:7b-instruct"}]}, request=req)
        return httpx.Response(404, request=req)

    monkeypatch.setattr(httpx, "get", fake_get)
    st = detect_single_gpu_backend("http://127.0.0.1:8080/v1", "http://127.0.0.1:11434")
    assert st.active_backend == "sync-strata"
    assert st.model_name == "sync-strata-125b"
    assert st.vram_conflict_warning is not None


def test_bearer_auth_and_reharmonize_response() -> None:
    app = create_remote_director_app(api_token="stage-secret-123", probe_backends=False)
    tc = TestClient(app)

    h = tc.get("/api/v1/health")
    assert h.status_code == 200
    assert h.json()["auth_required"] is True

    # Missing / wrong token -> 401
    r_bad = tc.post("/api/v1/direct", json={"tonic_pc": 2, "melody_pitch": 62})
    assert r_bad.status_code == 401

    r_ok = tc.post(
        "/api/v1/direct",
        headers={"Authorization": "Bearer stage-secret-123"},
        json={"tonic_pc": 2, "mode": "natural_minor", "melody_pitch": 62, "motif_repeat_count": 2, "current_stage": 3},
    )
    assert r_ok.status_code == 200
    body = r_ok.json()
    assert body["reharmonize_mode"] == "modal_interchange"
    assert "！" not in body["rationale_ja"]


def test_1500ms_failover_and_auto_recovery_and_cloudflare_route() -> None:
    app = create_remote_director_app(api_token="tok", probe_backends=False)
    tc = TestClient(app)
    analysis = _sample_analysis()

    # 1. Normal Tailscale RTX response -> timeout -> Mac local -> cooldown expires -> auto recovery
    client = HybridDirectorClient(
        remote_url="http://testserver",
        api_token="tok",
        mode="AUTO",
        timeout_ms=150,
        recovery_cooldown_s=1.0,
        http_client=tc,  # type: ignore[arg-type]
    )

    d1 = client.request_direction(analysis, current_stage=2, now=1.0)
    assert d1.source == "tailscale_rtx"

    # Simulate timeout (>150ms) on RTX; TestClient runs in-process so simulate HTTP timeout via broken client or delay check
    def _timeout_post(*args, **kwargs):
        raise httpx.ReadTimeout("Simulated >1500ms timeout")

    orig_post = tc.post
    tc.post = _timeout_post  # type: ignore[method-assign]
    d2 = client.request_direction(analysis, current_stage=3, now=2.0)
    assert d2.source == "mac_local"
    assert client.status().failover_active is True
    assert client.status().failover_count == 1

    # During cooldown, stays local immediately
    d3 = client.request_direction(analysis, current_stage=3, now=2.3)
    assert d3.source == "mac_local"

    # Restore network after cooldown -> automatic recovery back to tailscale_rtx
    tc.post = orig_post  # type: ignore[method-assign]
    d4 = client.request_direction(analysis, current_stage=4, now=3.5)
    assert d4.source == "tailscale_rtx"
    assert client.status().failover_active is False
    assert client.status().recovery_count == 1

    # 2. Cloudflare Tunnel fallback when Tailscale URL is unreachable
    cf_client = HybridDirectorClient(
        remote_url="http://127.0.0.1:9",  # Unreachable closed port
        cloudflare_url="http://testserver",
        api_token="tok",
        mode="AUTO",
        timeout_ms=300,
        http_client=tc,  # type: ignore[arg-type]
    )
    # Force primary failure and secondary success
    def _route_post(url: str, **kwargs):
        if "127.0.0.1:9" in url:
            raise httpx.ConnectError("Tailscale blocked")
        return orig_post("/api/v1/direct", **kwargs)

    tc.post = _route_post  # type: ignore[method-assign]
    d_cf = cf_client.request_direction(analysis, current_stage=2, now=4.0)
    assert d_cf.source == "cloudflare_rtx"

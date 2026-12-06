"""Pre-stage diagnostic CLI: tests Tailscale/Cloudflare RTT, Bearer auth, GPU backend, inference, and 1500ms failover."""
from __future__ import annotations

import argparse
import socket
import threading
import time

import httpx
import uvicorn

from strata.hybrid_director_client import HybridDirectorClient
from strata.melody_tracker import MelodyTracker
from strata.remote_director_server import create_remote_director_app, load_remote_env


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def run_diagnostics(
    *,
    remote_url: str,
    cloudflare_url: str,
    token: str,
    timeout_ms: int,
    self_test: bool,
) -> int:
    load_remote_env()
    server: uvicorn.Server | None = None
    if self_test:
        port = _free_port()
        app = create_remote_director_app(api_token=token or "self-test-token", probe_backends=False)
        token = token or "self-test-token"
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        threading.Thread(target=server.run, daemon=True).start()
        remote_url = f"http://127.0.0.1:{port}"
        for _ in range(30):
            try:
                if httpx.get(f"{remote_url}/api/v1/health", timeout=0.3).status_code == 200:
                    break
            except httpx.HTTPError:
                time.sleep(0.05)

    try:
        client = HybridDirectorClient(
            remote_url=remote_url,
            cloudflare_url=cloudflare_url,
            api_token=token,
            mode="AUTO",
            timeout_ms=timeout_ms,
            recovery_cooldown_s=0.25 if self_test else 4.0,
        )

        print("=== Strata M1 Mac <-> Windows RTX 3070 Diagnostics ===")
        print(f"Primary (Tailscale): {client.remote_url or '(unset)'}")
        print(f"Fallback (Cloudflare): {client.cloudflare_url or '(unset)'}")
        print(f"Failover Timeout: {client.timeout_ms} ms")

        ok, rtt_ms, health, err = client.probe_health()
        if not ok or health is None:
            print(f"[FAIL] Health check failed: {err}")
            return 1
        print(f"[PASS] Health RTT: {rtt_ms:.2f} ms | Backend: {health.get('backend')} | GPU: {health.get('gpu')}")
        if health.get("vram_conflict_warning"):
            print(f"[WARN] {health['vram_conflict_warning']}")

        # Verify Bearer authentication rejects invalid token
        if token and client.remote_url:
            unauth = httpx.post(
                f"{client.remote_url}/api/v1/direct",
                json={"tonic_pc": 2, "melody_pitch": 62},
                headers={"Authorization": "Bearer wrong-token"},
                timeout=1.5,
            )
            if unauth.status_code != 401:
                print(f"[FAIL] Expected 401 for wrong token, got {unauth.status_code}")
                return 1
            print("[PASS] Bearer auth rejected unauthorized request with HTTP 401")

        # Verify live inference roundtrip
        tracker = MelodyTracker()
        analysis = tracker.ingest_note(62, 72, 0.0, 0.5)
        analysis = tracker.ingest_note(65, 76, 0.5, 0.5)
        analysis = tracker.ingest_note(69, 82, 1.0, 0.65)
        directive = client.request_direction(analysis, current_stage=2, now=1.0)
        if directive.source not in ("tailscale_rtx", "cloudflare_rtx"):
            print(f"[FAIL] Expected remote directive source, got {directive.source}")
            return 1
        print(
            f"[PASS] Remote direction ({directive.source}) in {directive.rtt_ms:.2f} ms: "
            f"{directive.chord_symbol_override} | {directive.rationale_ja}"
        )

        # Verify simulated >timeout failover -> Mac local -> auto recovery
        if self_test:
            # Force fast timeout test with wide margin against CI VM jitter
            client.timeout_ms = 100
            failover_dir = client.request_direction(analysis, current_stage=3, simulated_delay_ms=350, now=2.0)
            if failover_dir.source != "mac_local" or not client.status().failover_active:
                print(f"[FAIL] Expected seamless mac_local failover, got {failover_dir.source}")
                return 1
            print(f"[PASS] Simulated delay triggered instant local fallback: {failover_dir.source}")

            time.sleep(0.30)
            recovered = client.request_direction(analysis, current_stage=3, simulated_delay_ms=0, now=2.5)
            if recovered.source != "tailscale_rtx" or client.status().failover_active:
                print(f"[FAIL] Expected auto-recovery to tailscale_rtx, got {recovered.source}")
                return 1
            print(f"[PASS] Auto-recovered to {recovered.source} (recovery_count={client.status().recovery_count})")

        return 0
    finally:
        if server is not None:
            server.should_exit = True


def main() -> int:
    load_remote_env()
    parser = argparse.ArgumentParser(description="Check M1 Mac <-> Home RTX 3070 connection & failover")
    parser.add_argument("--url", default="", help="Override REMOTE_DIRECTOR_URL")
    parser.add_argument("--cloudflare-url", default="", help="Override CLOUDFLARE_DIRECTOR_URL")
    parser.add_argument("--token", default="", help="Override DIRECTOR_API_TOKEN")
    parser.add_argument("--timeout-ms", type=int, default=1500)
    parser.add_argument("--self-test", action="store_true", help="Run full local loopback & simulated-outage verification")
    args = parser.parse_args()
    return run_diagnostics(
        remote_url=args.url,
        cloudflare_url=args.cloudflare_url,
        token=args.token,
        timeout_ms=args.timeout_ms,
        self_test=args.self_test,
    )


if __name__ == "__main__":
    raise SystemExit(main())

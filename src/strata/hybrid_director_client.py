"""Stage M1 Mac Hybrid Director Client with Tailscale/Cloudflare routing and 1500ms seamless failover."""
from __future__ import annotations

import os
import time
from dataclasses import dataclass
from typing import Literal

import httpx

from strata.grand_arc import DirectorDirective
from strata.melody_tracker import MelodyAnalysis
from strata.remote_director_server import DirectRequest, build_theory_directive, load_remote_env

DirectorMode = Literal["AUTO", "REMOTE_ONLY", "MAC_LOCAL_ONLY"]


@dataclass(slots=True)
class HybridClientStatus:
    """Telemetry snapshot of remote vs local Deep Loop routing."""

    mode: DirectorMode
    active_route: str  # tailscale_rtx | cloudflare_rtx | mac_local
    failover_active: bool
    remote_url: str
    cloudflare_url: str
    last_rtt_ms: float
    last_error: str | None
    remote_success_count: int
    failover_count: int
    recovery_count: int


class HybridDirectorClient:
    """Routes Deep Loop reharmonization to Home RTX (Tailscale -> Cloudflare) with <1500ms non-blocking failover."""

    def __init__(
        self,
        *,
        remote_url: str | None = None,
        cloudflare_url: str | None = None,
        api_token: str | None = None,
        mode: DirectorMode | None = None,
        timeout_ms: int | None = None,
        recovery_cooldown_s: float = 4.0,
        http_client: httpx.Client | None = None,
    ) -> None:
        load_remote_env()
        self.remote_url = (
            remote_url if remote_url is not None else os.environ.get("REMOTE_DIRECTOR_URL", "")
        ).strip().rstrip("/")
        self.cloudflare_url = (
            cloudflare_url if cloudflare_url is not None else os.environ.get("CLOUDFLARE_DIRECTOR_URL", "")
        ).strip().rstrip("/")
        self.api_token = api_token if api_token is not None else os.environ.get("DIRECTOR_API_TOKEN", "")
        env_mode = os.environ.get("DIRECTOR_MODE", "AUTO").strip().upper()
        self.mode: DirectorMode = mode or (
            env_mode if env_mode in ("AUTO", "REMOTE_ONLY", "MAC_LOCAL_ONLY") else "AUTO"
        )  # type: ignore[assignment]
        self.timeout_ms = timeout_ms if timeout_ms is not None else int(os.environ.get("DIRECTOR_TIMEOUT_MS", "1500"))
        self.recovery_cooldown_s = recovery_cooldown_s
        self._client = http_client

        self._active_route = "mac_local" if self.mode == "MAC_LOCAL_ONLY" else "tailscale_rtx"
        self._failover_active = False
        self._failover_until_ts = 0.0
        self._last_rtt_ms = 0.0
        self._last_error: str | None = None
        self._remote_success_count = 0
        self._failover_count = 0
        self._recovery_count = 0

    def set_mode(self, mode: DirectorMode) -> None:
        self.mode = mode
        if mode == "MAC_LOCAL_ONLY":
            self._active_route = "mac_local"
            self._failover_active = False
        elif mode in ("AUTO", "REMOTE_ONLY"):
            self._failover_until_ts = 0.0
            self._failover_active = False

    def _headers(self) -> dict[str, str]:
        if self.api_token:
            return {"Authorization": f"Bearer {self.api_token}"}
        return {}

    def _endpoints_in_order(self) -> list[tuple[str, str]]:
        eps: list[tuple[str, str]] = []
        if self.remote_url:
            eps.append(("tailscale_rtx", self.remote_url))
        if self.cloudflare_url:
            eps.append(("cloudflare_rtx", self.cloudflare_url))
        return eps

    def _local_direction(self, req: DirectRequest, *, rtt_ms: float = 0.0) -> DirectorDirective:
        resp = build_theory_directive(req, source="mac_local", backend="apple-silicon-theory")
        return DirectorDirective(
            source="mac_local",
            reharmonize_mode=resp.reharmonize_mode,
            chord_symbol_override=resp.chord_symbol_override,
            chord_root_pc=resp.chord_root_pc,
            chord_pcs=tuple(resp.chord_pcs),
            chord_quality=resp.chord_quality,
            preferred_bass_pc=resp.preferred_bass_pc,
            pedal_point_pc=resp.pedal_point_pc,
            target_stage_hint=resp.target_stage_hint,
            obligato_density=resp.obligato_density,
            rationale_ja=resp.rationale_ja,
            rtt_ms=round(rtt_ms, 2),
            updated_ts=time.monotonic(),
        )

    def _post_direct(self, base_url: str, req: DirectRequest) -> tuple[dict, float]:
        timeout_s = max(0.05, self.timeout_ms / 1000.0)
        payload = req.model_dump()
        t0 = time.perf_counter()
        if self._client is not None:
            r = self._client.post(
                f"{base_url}/api/v1/direct",
                json=payload,
                headers=self._headers(),
            )
        else:
            with httpx.Client(timeout=timeout_s) as client:
                r = client.post(
                    f"{base_url}/api/v1/direct",
                    json=payload,
                    headers=self._headers(),
                )
        rtt_ms = (time.perf_counter() - t0) * 1000.0
        r.raise_for_status()
        return r.json(), rtt_ms

    def probe_health(self, base_url: str | None = None) -> tuple[bool, float, dict | None, str | None]:
        """Probe /api/v1/health on remote RTX or specified URL."""
        targets = [("custom", base_url.rstrip("/"))] if base_url else self._endpoints_in_order()
        if not targets:
            return False, 0.0, None, "No remote endpoint configured"

        timeout_s = max(0.1, self.timeout_ms / 1000.0)
        last_err = "Unknown error"
        for _, url in targets:
            t0 = time.perf_counter()
            try:
                if self._client is not None:
                    r = self._client.get(f"{url}/api/v1/health", headers=self._headers())
                else:
                    with httpx.Client(timeout=timeout_s) as client:
                        r = client.get(f"{url}/api/v1/health", headers=self._headers())
                rtt_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                r.raise_for_status()
                return True, rtt_ms, r.json(), None
            except (httpx.HTTPError, ValueError) as exc:
                last_err = f"{type(exc).__name__}: {exc}"
        return False, 0.0, None, last_err

    def request_direction(
        self,
        analysis: MelodyAnalysis,
        *,
        current_stage: int,
        simulated_delay_ms: int = 0,
        now: float | None = None,
    ) -> DirectorDirective:
        """Obtain harmonic direction from RTX or seamlessly fail over to Mac local director."""
        ts = time.monotonic() if now is None else now
        req = DirectRequest(
            tonic_pc=analysis.tonic_pc,
            mode=analysis.mode,
            melody_pitch=analysis.pitch,
            recent_intervals=list(analysis.motif_fingerprint),
            motif_repeat_count=analysis.motif_repeat_count,
            current_stage=current_stage,
            roman_numeral=analysis.roman_numeral,
            estimated_bpm=analysis.estimated_bpm,
            is_breathing_gap=analysis.is_breathing_gap,
            simulated_delay_ms=simulated_delay_ms,
        )

        if self.mode == "MAC_LOCAL_ONLY":
            self._active_route = "mac_local"
            self._failover_active = False
            return self._local_direction(req)

        endpoints = self._endpoints_in_order()
        if not endpoints:
            if self.mode == "REMOTE_ONLY":
                raise RuntimeError("REMOTE_ONLY mode selected but no REMOTE_DIRECTOR_URL configured")
            self._active_route = "mac_local"
            self._failover_active = True
            self._last_error = "No remote endpoint configured"
            return self._local_direction(req)

        # During cooldown window in AUTO mode, stay on local immediately unless cooldown expired (auto-recovery probe)
        if self.mode == "AUTO" and self._failover_active and ts < self._failover_until_ts:
            self._active_route = "mac_local"
            return self._local_direction(req)

        last_err: str | None = None
        for route_name, url in endpoints:
            try:
                data, rtt_ms = self._post_direct(url, req)
                if self._failover_active:
                    self._recovery_count += 1
                self._failover_active = False
                self._active_route = route_name
                self._last_rtt_ms = round(rtt_ms, 2)
                self._last_error = None
                self._remote_success_count += 1
                return DirectorDirective(
                    source=route_name,
                    reharmonize_mode=str(data.get("reharmonize_mode", "diatonic")),
                    chord_symbol_override=data.get("chord_symbol_override"),
                    chord_root_pc=int(data["chord_root_pc"]),
                    chord_pcs=tuple(int(x) for x in data["chord_pcs"]),
                    chord_quality=str(data["chord_quality"]),
                    preferred_bass_pc=int(data["preferred_bass_pc"]) if data.get("preferred_bass_pc") is not None else None,
                    pedal_point_pc=int(data["pedal_point_pc"]) if data.get("pedal_point_pc") is not None else None,
                    target_stage_hint=int(data["target_stage_hint"]) if data.get("target_stage_hint") is not None else None,
                    obligato_density=float(data.get("obligato_density", 1.0)),
                    rationale_ja=str(data.get("rationale_ja", "")),
                    rtt_ms=round(rtt_ms, 2),
                    updated_ts=ts,
                )
            except (httpx.HTTPError, ValueError, KeyError, TypeError) as exc:
                last_err = f"{route_name}: {type(exc).__name__}"

        self._last_error = last_err
        if self.mode == "REMOTE_ONLY":
            raise RuntimeError(f"Remote RTX director unreachable in REMOTE_ONLY mode ({last_err})")

        # Seamless non-blocking failover to M1 Mac local theory director
        if not self._failover_active:
            self._failover_count += 1
        self._failover_active = True
        self._failover_until_ts = ts + self.recovery_cooldown_s
        self._active_route = "mac_local"
        return self._local_direction(req)

    def status(self) -> HybridClientStatus:
        return HybridClientStatus(
            mode=self.mode,
            active_route=self._active_route,
            failover_active=self._failover_active,
            remote_url=self.remote_url,
            cloudflare_url=self.cloudflare_url,
            last_rtt_ms=self._last_rtt_ms,
            last_error=self._last_error,
            remote_success_count=self._remote_success_count,
            failover_count=self._failover_count,
            recovery_count=self._recovery_count,
        )

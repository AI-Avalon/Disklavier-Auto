"""Configuration loader combining environment variables, config.remote.env, and hardware calibration."""
from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


def _repo_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _parse_env_file(path: Path) -> dict[str, str]:
    values: dict[str, str] = {}
    if not path.exists():
        return values
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            values[key] = val
    return values


@dataclass(slots=True)
class SafetyCalibration:
    """Physical Disklavier limits and empirical VDL compensation parameters."""

    hard_polyphony_limit: int = 30
    velocity_min: int = 18
    velocity_max: int = 112
    release_velocity_min: int = 15
    release_velocity_max: int = 85
    min_retrigger_ms: float = 60.0
    pedal_min_interval_ms: float = 40.0
    pedal_deadband: int = 3
    note_ttl_s: float = 10.0
    echo_window_ms: float = 180.0
    key_collision_radius_semitones: int = 2
    human_release_guard_ms: float = 220.0
    panic_target_ms: float = 10.0
    blocked_cc: tuple[int, ...] = (66,)
    vdl_base_min_ms: float = 37.93
    vdl_amplitude_ms: float = 136.82
    vdl_decay_rate: float = 0.015
    vdl_bass_mass_slope: float = -0.145

    def vdl_compensation_ms(self, pitch: int, velocity: int) -> float:
        """Compute empirical solenoid travel time (ms) from pitch and velocity."""
        import math

        vel = max(self.velocity_min, min(self.velocity_max, int(velocity)))
        mass_offset = max(0, 60 - int(pitch)) * abs(self.vdl_bass_mass_slope)
        return self.vdl_base_min_ms + self.vdl_amplitude_ms * math.exp(-self.vdl_decay_rate * vel) + mass_offset


@dataclass(slots=True)
class StrataConfig:
    """Runtime settings for Sync-Strata Deep Director, Fast Layerer, MIDI Guard, and Web UI."""

    sync_strata_url: str = "http://127.0.0.1:8080/v1"
    sync_strata_api_key: str = ""
    sync_strata_model: str = "strata"
    sync_strata_tail_skip: int = 4
    sync_strata_timeout_s: float = 18.0
    local_fallback_llm_url: str = ""
    local_fallback_llm_model: str = ""
    enable_una_corda: bool = True
    midi_port_hint: str = "Disklavier"
    host: str = "127.0.0.1"
    port: int = 8000
    trace_path: Path = field(default_factory=lambda: _repo_root() / "data" / "telemetry" / "strata_live_trace.jsonl")
    calibration_path: Path = field(
        default_factory=lambda: _repo_root() / "data" / "calibration" / "disklavier_vdl_calibration.json"
    )
    calibration: SafetyCalibration = field(default_factory=SafetyCalibration)

    def to_public_dict(self) -> dict[str, Any]:
        """Serialize non-secret configuration fields for UI diagnostics."""
        return {
            "sync_strata_url": self.sync_strata_url,
            "has_api_key": bool(self.sync_strata_api_key),
            "sync_strata_model": self.sync_strata_model,
            "sync_strata_tail_skip": self.sync_strata_tail_skip,
            "sync_strata_timeout_s": self.sync_strata_timeout_s,
            "local_fallback_llm_url": self.local_fallback_llm_url,
            "enable_una_corda": self.enable_una_corda,
            "midi_port_hint": self.midi_port_hint,
            "host": self.host,
            "port": self.port,
        }


def load_calibration(path: Path) -> SafetyCalibration:
    """Load verified VDL and hardware safety calibration JSON if available."""
    cal = SafetyCalibration()
    if not path.exists():
        return cal
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
        vdl = raw.get("vdl_curve", {})
        env = raw.get("safety_envelope", {})
        cal.vdl_base_min_ms = float(vdl.get("base_min_ms", cal.vdl_base_min_ms))
        cal.vdl_amplitude_ms = float(vdl.get("amplitude_ms", cal.vdl_amplitude_ms))
        cal.vdl_decay_rate = float(vdl.get("decay_rate", cal.vdl_decay_rate))
        cal.vdl_bass_mass_slope = float(vdl.get("bass_mass_slope", cal.vdl_bass_mass_slope))
        cal.hard_polyphony_limit = int(env.get("hard_polyphony_limit", cal.hard_polyphony_limit))
        cal.velocity_min = int(env.get("velocity_min", cal.velocity_min))
        cal.velocity_max = int(env.get("velocity_max", cal.velocity_max))
        cal.release_velocity_min = int(env.get("release_velocity_min", cal.release_velocity_min))
        cal.release_velocity_max = int(env.get("release_velocity_max", cal.release_velocity_max))
        cal.min_retrigger_ms = float(env.get("min_retrigger_ms", cal.min_retrigger_ms))
        cal.pedal_min_interval_ms = float(env.get("pedal_min_interval_ms", cal.pedal_min_interval_ms))
        cal.pedal_deadband = int(env.get("pedal_deadband", cal.pedal_deadband))
        cal.note_ttl_s = float(env.get("note_ttl_s", cal.note_ttl_s))
        cal.echo_window_ms = float(env.get("echo_window_ms", cal.echo_window_ms))
        cal.key_collision_radius_semitones = int(
            env.get("key_collision_radius_semitones", cal.key_collision_radius_semitones)
        )
        cal.human_release_guard_ms = float(env.get("human_release_guard_ms", cal.human_release_guard_ms))
        cal.panic_target_ms = float(env.get("panic_target_ms", cal.panic_target_ms))
        cal.blocked_cc = tuple(int(c) for c in env.get("blocked_cc", cal.blocked_cc))
    except Exception:
        return SafetyCalibration()
    return cal


def load_config(env_file: Path | None = None) -> StrataConfig:
    """Build StrataConfig giving precedence to os.environ over config.remote.env."""
    root = _repo_root()
    remote_env = _parse_env_file(env_file or (root / "config.remote.env"))

    def _get(key: str, default: str) -> str:
        return os.environ.get(key, remote_env.get(key, default))

    cal_path = root / "data" / "calibration" / "disklavier_vdl_calibration.json"
    return StrataConfig(
        sync_strata_url=_get("SYNC_STRATA_URL", "http://127.0.0.1:8080/v1").rstrip("/"),
        sync_strata_api_key=_get("SYNC_STRATA_API_KEY", ""),
        sync_strata_model=_get("SYNC_STRATA_MODEL", "strata"),
        sync_strata_tail_skip=int(_get("SYNC_STRATA_TAIL_SKIP", "4")),
        sync_strata_timeout_s=float(_get("SYNC_STRATA_TIMEOUT_S", "18.0")),
        local_fallback_llm_url=_get("LOCAL_FALLBACK_LLM_URL", "").rstrip("/"),
        local_fallback_llm_model=_get("LOCAL_FALLBACK_LLM_MODEL", ""),
        enable_una_corda=_get("ENABLE_UNA_CORDA", "1") not in {"0", "false", "False"},
        midi_port_hint=_get("MIDI_PORT_HINT", "Disklavier"),
        host=_get("HOST", "127.0.0.1"),
        port=int(_get("PORT", "8000")),
        calibration_path=cal_path,
        calibration=load_calibration(cal_path),
    )

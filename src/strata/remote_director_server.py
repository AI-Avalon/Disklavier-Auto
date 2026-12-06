"""Home Windows RTX 3070 Deep Loop director server (Sync-Strata / Ollama auto-detect + Bearer auth)."""
from __future__ import annotations

import argparse
import hmac
import json
import os
import platform
import shutil
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from strata.diction_guard import sanitize_diction
from strata.melody_tracker import FLAT_KEY_PCS, PC_NAMES_FLAT, PC_NAMES_SHARP


def load_remote_env(env_path: Path | None = None) -> dict[str, str]:
    """Load key=value pairs from config.remote.env into os.environ without overwriting explicit vars."""
    path = env_path or (Path(__file__).resolve().parents[2] / "config.remote.env")
    loaded: dict[str, str] = {}
    if not path.is_file():
        return loaded
    for raw_line in path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key:
            loaded[key] = val
            os.environ.setdefault(key, val)
    return loaded


class DirectRequest(BaseModel):
    """Payload sent asynchronously from Stage M1 Mac to Home RTX 3070 Director."""

    tonic_pc: int = Field(ge=0, le=11)
    mode: str = "natural_minor"
    melody_pitch: int = Field(ge=21, le=108)
    recent_intervals: list[int] = Field(default_factory=list)
    motif_repeat_count: int = Field(default=1, ge=1, le=32)
    current_stage: int = Field(default=1, ge=1, le=5)
    roman_numeral: str = "i"
    estimated_bpm: float = 76.0
    is_breathing_gap: bool = False
    simulated_delay_ms: int = Field(default=0, ge=0, le=5000)


class DirectResponse(BaseModel):
    """Structured musical direction JSON returned by Deep Loop."""

    source: str = "rtx_director"
    backend_used: str = "rule-engine"
    reharmonize_mode: str = "diatonic"
    chord_symbol_override: str | None = None
    chord_root_pc: int
    chord_pcs: list[int]
    chord_quality: str
    preferred_bass_pc: int | None = None
    pedal_point_pc: int | None = None
    target_stage_hint: int | None = None
    obligato_density: float = 1.0
    rationale_ja: str
    inference_ms: float = 0.0


@dataclass(slots=True)
class BackendStatus:
    """Detected single-GPU LLM backend status on the Windows RTX host."""

    active_backend: str  # sync-strata | ollama | rule-engine
    model_name: str
    vram_conflict_warning: str | None
    gpu_summary: str


def _query_gpu_summary() -> str:
    nvsmi = shutil.which("nvidia-smi")
    if not nvsmi:
        return f"CPU/CI host ({platform.system()})"
    try:
        out = subprocess.check_output(
            [nvsmi, "--query-gpu=name,memory.used,memory.total", "--format=csv,noheader"],
            text=True,
            timeout=1.5,
        ).strip()
        return out or "NVIDIA GPU"
    except (subprocess.SubprocessError, OSError):
        return "NVIDIA GPU (unavailable)"


def detect_single_gpu_backend(
    sync_strata_url: str | None = None,
    ollama_url: str | None = None,
    *,
    probe_timeout_s: float = 0.6,
) -> BackendStatus:
    """Auto-detect Sync-Strata or Ollama and avoid dual-loading both onto 8GB VRAM."""
    s_url = (sync_strata_url or os.environ.get("SYNC_STRATA_URL", "http://127.0.0.1:8080/v1")).rstrip("/")
    o_url = (ollama_url or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")).rstrip("/")

    sync_up = False
    sync_model = os.environ.get("SYNC_STRATA_MODEL", "strata")
    ollama_up = False
    ollama_model = os.environ.get("OLLAMA_MODEL", "qwen2.5:7b-instruct")

    try:
        r = httpx.get(f"{s_url}/models", timeout=probe_timeout_s)
        if r.status_code == 200:
            sync_up = True
            data = r.json().get("data") or []
            if data and isinstance(data[0], dict) and data[0].get("id"):
                sync_model = str(data[0]["id"])
    except (httpx.HTTPError, ValueError):
        pass

    try:
        r = httpx.get(f"{o_url}/api/tags", timeout=probe_timeout_s)
        if r.status_code == 200:
            ollama_up = True
            models = r.json().get("models") or []
            if models and isinstance(models[0], dict) and models[0].get("name"):
                ollama_model = str(models[0]["name"])
    except (httpx.HTTPError, ValueError):
        pass

    gpu_summary = _query_gpu_summary()
    if sync_up and ollama_up:
        return BackendStatus(
            active_backend="sync-strata",
            model_name=sync_model,
            vram_conflict_warning="Ollama and Sync-Strata both running; pinning Sync-Strata only to avoid 8GB VRAM contention.",
            gpu_summary=gpu_summary,
        )
    if sync_up:
        return BackendStatus(
            active_backend="sync-strata",
            model_name=sync_model,
            vram_conflict_warning=None,
            gpu_summary=gpu_summary,
        )
    if ollama_up:
        return BackendStatus(
            active_backend="ollama",
            model_name=ollama_model,
            vram_conflict_warning=None,
            gpu_summary=gpu_summary,
        )
    return BackendStatus(
        active_backend="rule-engine",
        model_name="deterministic-theory-v5",
        vram_conflict_warning=None,
        gpu_summary=gpu_summary,
    )


def build_theory_directive(req: DirectRequest, *, source: str = "mac_local", backend: str = "rule-engine") -> DirectResponse:
    """High-precision deterministic music theory & reharmonization engine (used locally and as RTX fallback)."""
    t0 = time.perf_counter()
    tonic = req.tonic_pc % 12
    mel_pc = req.melody_pitch % 12
    is_minor = "minor" in req.mode or req.mode == "dorian"
    prefer_flat = tonic in FLAT_KEY_PCS or is_minor
    pc_names = PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP

    rep = req.motif_repeat_count
    third = (tonic + (3 if is_minor else 4)) % 12
    fifth = (tonic + 7) % 12
    ninth = (tonic + 2) % 12
    b6 = (tonic + 8) % 12
    b7 = (tonic + 10) % 12

    if rep == 1:
        reharm_mode = "diatonic"
        root_pc = tonic
        chord_pcs = [tonic, third, fifth, ninth]
        quality = "m9" if is_minor else "maj9"
        pref_bass = third if req.current_stage >= 2 else tonic
        pedal_pt = None
        stage_hint = None
        sym = f"{pc_names[root_pc]}{quality}"
        rationale = f"{pc_names[tonic]}調の初回提示として {sym} の開離ボイシングで主旋律を支える。"
    elif rep == 2:
        reharm_mode = "modal_interchange"
        # Pick non-clashing modal interchange chord (bVImaj7, bVIIadd9, or iv9)
        if all((mel_pc - cp) % 12 not in (1, 11) for cp in (b6, tonic, (b6 + 7) % 12)):
            root_pc = b6
            chord_pcs = [b6, tonic, (b6 + 7) % 12, (b6 + 11) % 12]
            quality = "maj7"
            pref_bass = b6
        elif all((mel_pc - cp) % 12 not in (1, 11) for cp in (b7, (b7 + 4) % 12, (b7 + 7) % 12)):
            root_pc = b7
            chord_pcs = [b7, (b7 + 4) % 12, (b7 + 7) % 12, (b7 + 2) % 12]
            quality = "add9"
            pref_bass = b7
        else:
            root_pc = (tonic + 5) % 12
            chord_pcs = [root_pc, (root_pc + 3) % 12, tonic, (root_pc + 2) % 12]
            quality = "m9"
            pref_bass = (tonic + 8) % 12
        pedal_pt = None
        stage_hint = 3
        sym = f"{pc_names[root_pc]}{quality}"
        rationale = f"モチーフ2回目反復を検出し、借用和音 {sym} へ再和声化して和声色彩を更新する。"
    else:
        reharm_mode = "pedal_point"
        dom = fifth
        pedal_pt = dom if req.roman_numeral in ("V", "VII", "ii0", "iv", "IV") else tonic
        if req.roman_numeral in ("V", "VII"):
            root_pc = dom
            chord_pcs = [dom, (dom + 4) % 12, (dom + 7) % 12, (dom + 10) % 12]
            quality = "13sus4" if mel_pc == tonic else "9"
        else:
            root_pc = tonic
            chord_pcs = [tonic, third, fifth, ninth]
            quality = "m11" if is_minor else "maj9"
        # Ensure melody pitch has no minor-2nd clash against chord tones
        if any((mel_pc - cp) % 12 in (1, 11) for cp in chord_pcs[:3]):
            root_pc = tonic
            chord_pcs = [tonic, third, fifth, ninth]
            quality = "m9" if is_minor else "add9"
        pref_bass = pedal_pt
        stage_hint = 4
        sym = f"{pc_names[root_pc]}{quality}/{pc_names[pedal_pt]}"
        rationale = f"モチーフ反復{rep}回目に対し、{pc_names[pedal_pt]}保続音上の {sym} で頂点へ導く。"

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
    return DirectResponse(
        source=source,
        backend_used=backend,
        reharmonize_mode=reharm_mode,
        chord_symbol_override=sym,
        chord_root_pc=root_pc,
        chord_pcs=chord_pcs,
        chord_quality=quality,
        preferred_bass_pc=pref_bass,
        pedal_point_pc=pedal_pt,
        target_stage_hint=stage_hint,
        obligato_density=1.15 if req.is_breathing_gap else 0.9,
        rationale_ja=sanitize_diction(rationale),
        inference_ms=elapsed_ms,
    )


def _call_llm_reharmonizer(
    req: DirectRequest,
    status: BackendStatus,
    sync_strata_url: str,
    ollama_url: str,
) -> DirectResponse | None:
    """Query Sync-Strata or Ollama for JSON reharmonization directive with strict validation."""
    prompt = (
        "You are a classical concert pianist harmonist. Return ONLY compact JSON with keys: "
        "reharmonize_mode (diatonic|modal_interchange|pedal_point|cadential_resolve), "
        "chord_root_pc (0-11), chord_pcs (list of 4 ints 0-11), chord_quality (str), "
        "preferred_bass_pc (int|null), pedal_point_pc (int|null), target_stage_hint (int 1-5|null), "
        "rationale_ja (concise practical Japanese <= 60 chars, no exclamation marks or poetry). "
        f"Context: tonic_pc={req.tonic_pc}, mode={req.mode}, melody_pitch={req.melody_pitch}, "
        f"repeat_count={req.motif_repeat_count}, stage={req.current_stage}, roman={req.roman_numeral}."
    )
    t0 = time.perf_counter()
    raw_text = ""
    try:
        if status.active_backend == "sync-strata":
            api_key = os.environ.get("SYNC_STRATA_API_KEY", "strata-stage-key")
            r = httpx.post(
                f"{sync_strata_url.rstrip('/')}/chat/completions",
                headers={"Authorization": f"Bearer {api_key}"},
                json={
                    "model": status.model_name,
                    "messages": [{"role": "user", "content": prompt}],
                    "temperature": 0.35,
                    "max_tokens": 180,
                },
                timeout=1.1,
            )
            r.raise_for_status()
            raw_text = r.json()["choices"][0]["message"]["content"]
        elif status.active_backend == "ollama":
            r = httpx.post(
                f"{ollama_url.rstrip('/')}/api/generate",
                json={
                    "model": status.model_name,
                    "prompt": prompt,
                    "format": "json",
                    "stream": False,
                    "options": {"temperature": 0.35, "num_predict": 180},
                },
                timeout=1.1,
            )
            r.raise_for_status()
            raw_text = r.json().get("response", "")
        else:
            return None

        start_i = raw_text.find("{")
        end_i = raw_text.rfind("}")
        if start_i < 0 or end_i <= start_i:
            return None
        parsed: dict[str, Any] = json.loads(raw_text[start_i : end_i + 1])
        root_pc = int(parsed["chord_root_pc"]) % 12
        pcs = [int(x) % 12 for x in parsed["chord_pcs"]][:4]
        if len(pcs) < 3:
            return None
        mel_pc = req.melody_pitch % 12
        if any((mel_pc - cp) % 12 in (1, 11) for cp in pcs[:3]):
            return None
        qual = str(parsed.get("chord_quality") or "maj7")[:12]
        prefer_flat = req.tonic_pc in FLAT_KEY_PCS or "minor" in req.mode
        pc_names = PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP
        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        return DirectResponse(
            source="rtx_director",
            backend_used=status.active_backend,
            reharmonize_mode=str(parsed.get("reharmonize_mode") or "modal_interchange"),
            chord_symbol_override=f"{pc_names[root_pc]}{qual}",
            chord_root_pc=root_pc,
            chord_pcs=pcs,
            chord_quality=qual,
            preferred_bass_pc=int(parsed["preferred_bass_pc"]) % 12 if parsed.get("preferred_bass_pc") is not None else None,
            pedal_point_pc=int(parsed["pedal_point_pc"]) % 12 if parsed.get("pedal_point_pc") is not None else None,
            target_stage_hint=int(parsed["target_stage_hint"]) if parsed.get("target_stage_hint") in (1, 2, 3, 4, 5) else None,
            obligato_density=1.1 if req.is_breathing_gap else 0.9,
            rationale_ja=sanitize_diction(str(parsed.get("rationale_ja") or "")),
            inference_ms=elapsed_ms,
        )
    except (httpx.HTTPError, ValueError, KeyError, TypeError):
        return None


def create_remote_director_app(
    *,
    api_token: str | None = None,
    sync_strata_url: str | None = None,
    ollama_url: str | None = None,
    probe_backends: bool = True,
) -> FastAPI:
    """Create the Home Windows RTX 3070 Director FastAPI server."""
    load_remote_env()
    expected_token = api_token if api_token is not None else os.environ.get("DIRECTOR_API_TOKEN", "")
    s_url = sync_strata_url or os.environ.get("SYNC_STRATA_URL", "http://127.0.0.1:8080/v1")
    o_url = ollama_url or os.environ.get("OLLAMA_URL", "http://127.0.0.1:11434")

    started_at = time.monotonic()
    backend_state = (
        detect_single_gpu_backend(s_url, o_url)
        if probe_backends
        else BackendStatus("rule-engine", "deterministic-theory-v5", None, "Simulated/CI host")
    )

    app = FastAPI(title="Strata Home RTX 3070 Director", version="5.0.0")
    app.state.started_at = started_at
    app.state.backend_state = backend_state

    def _verify_auth(authorization: str | None) -> bool:
        if not expected_token:
            return True
        if not authorization or not authorization.startswith("Bearer "):
            return False
        provided = authorization[7:].strip()
        return hmac.compare_digest(provided, expected_token)

    @app.get("/api/v1/health")
    def health(authorization: str | None = Header(default=None)) -> dict[str, Any]:
        st: BackendStatus = app.state.backend_state
        return {
            "ok": True,
            "backend": st.active_backend,
            "model": st.model_name,
            "gpu": st.gpu_summary,
            "vram_conflict_warning": st.vram_conflict_warning,
            "auth_required": bool(expected_token),
            "auth_valid": _verify_auth(authorization),
            "uptime_s": round(time.monotonic() - started_at, 2),
        }

    @app.post("/api/v1/direct", response_model=DirectResponse)
    def direct(req: DirectRequest, authorization: str | None = Header(default=None)) -> DirectResponse:
        if not _verify_auth(authorization):
            raise HTTPException(status_code=401, detail="Invalid or missing Bearer token")

        if req.simulated_delay_ms > 0:
            time.sleep(req.simulated_delay_ms / 1000.0)

        st: BackendStatus = app.state.backend_state
        if st.active_backend in ("sync-strata", "ollama"):
            llm_resp = _call_llm_reharmonizer(req, st, s_url, o_url)
            if llm_resp is not None:
                return llm_resp

        return build_theory_directive(req, source="rtx_director", backend=st.active_backend)

    return app


def main() -> int:
    load_remote_env()
    parser = argparse.ArgumentParser(description="Strata Home RTX 3070 Director Server")
    parser.add_argument("--host", default="0.0.0.0")
    parser.add_argument("--port", type=int, default=8090)
    args = parser.parse_args()
    app = create_remote_director_app()
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

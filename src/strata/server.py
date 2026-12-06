"""FastAPI live stage server, WebSocket telemetry stream, demo playback runner, and REST controls."""
from __future__ import annotations

import argparse
import asyncio
import os
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any

import uvicorn
from fastapi import FastAPI, HTTPException, WebSocket
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from mcp.piano_sim_mcp import SCENARIOS
from strata.grand_arc import FastLoopFrame, GrandArcEngine
from strata.hybrid_director_client import DirectorMode, HybridDirectorClient
from strata.midi_io import LiveMidiBridge, MidiPortInfo
from strata.remote_director_server import load_remote_env

WEB_DIR = Path(__file__).resolve().parent / "web"
STATIC_DIR = WEB_DIR / "static"


class ModeUpdateRequest(BaseModel):
    mode: DirectorMode


class AudioModeRequest(BaseModel):
    audio_mode: str = Field(pattern="^(solo|full)$")


class DemoStartRequest(BaseModel):
    scenario: str = "scenario_1_grand_arch"


class ManualNoteRequest(BaseModel):
    pitch: int = Field(ge=21, le=108)
    velocity: int = Field(default=72, ge=1, le=127)
    duration_s: float = Field(default=0.55, ge=0.08, le=6.0)


class StageSessionRuntime:
    """Thread-safe live runtime tying GrandArcEngine, HybridDirectorClient, and LiveMidiBridge together."""

    def __init__(self, *, connect_midi: bool = False) -> None:
        load_remote_env()
        self.engine = GrandArcEngine()
        self.director = HybridDirectorClient()
        self.midi_bridge = LiveMidiBridge()
        self.midi_info = MidiPortInfo(False, None, None, "virtual")
        if connect_midi:
            self.midi_info = self.midi_bridge.connect(
                self._on_hardware_note_on,
                self._on_hardware_note_off,
            )

        self._lock = threading.Lock()
        self.audio_mode: str = "full"  # solo | full
        self.demo_running: bool = False
        self.demo_scenario: str = "scenario_1_grand_arch"
        self._demo_thread: threading.Thread | None = None
        self._demo_stop = threading.Event()

        self.recent_frames: deque[dict[str, Any]] = deque(maxlen=24)
        self._latest_frame: dict[str, Any] | None = None
        self._last_director_ts: float = -999.0
        self._active_ai_display: set[int] = set()
        self._active_human_display: set[int] = set()

        # Seed initial calm frame so UI renders a valid Grand Staff immediately at launch
        self.trigger_human_note(62, 52, duration_s=0.6, record_active=False)

    def _on_hardware_note_on(self, pitch: int, velocity: int, ts: float) -> None:
        self.trigger_human_note(pitch, velocity, duration_s=0.5, ts=ts)

    def _on_hardware_note_off(self, pitch: int, ts: float) -> None:
        with self._lock:
            self.engine.process_human_note_off(pitch, ts=ts)
            self._active_human_display.discard(pitch)

    def _frame_to_dict(self, f: FastLoopFrame) -> dict[str, Any]:
        return {
            "ts": round(f.ts, 3),
            "fast_latency_ms": f.fast_latency_ms,
            "stage": f.stage,
            "stage_label": f.stage_label,
            "arc_energy": f.arc_energy,
            "key_label": f.key_label,
            "vex_key_sig": f.vex_key_sig,
            "chord_symbol": f.chord_symbol,
            "roman_numeral": f.roman_numeral,
            "motif_repeat_count": f.motif_repeat_count,
            "estimated_bpm": f.estimated_bpm,
            "rubato_ratio": f.rubato_ratio,
            "is_breathing_gap": f.is_breathing_gap,
            "obligato_triggered": f.obligato_triggered,
            "repedaled": f.repedaled,
            "damper_cc64": f.damper_cc64,
            "una_corda_cc67": f.una_corda_cc67,
            "director_source": f.director_source,
            "rationale_ja": f.rationale_ja,
            "texture_name": f.texture_name,
            "human": {
                "pitch": f.human_pitch,
                "velocity": f.human_velocity,
                "duration_s": f.human_duration_s,
                "vex_key": f.human_vex_key,
            },
            "ai": [
                {
                    "pitch": vn.pitch,
                    "velocity": vn.velocity,
                    "delay_s": vn.delay_s,
                    "duration_s": vn.duration_s,
                    "role": vn.role,
                    "vex_key": vk,
                }
                for vn, vk in zip(
                    f.planned_ai_notes,
                    f.ai_vex_keys + f.obligato_vex_keys,
                )
            ],
        }

    def trigger_human_note(
        self,
        pitch: int,
        velocity: int,
        *,
        duration_s: float = 0.55,
        ts: float | None = None,
        record_active: bool = True,
    ) -> dict[str, Any] | None:
        with self._lock:
            now = time.monotonic() if ts is None else ts
            frame = self.engine.process_human_note_on(
                pitch,
                velocity,
                ts=now,
                duration_s=duration_s,
                emit_to_guard=True,
            )
            if frame is None:
                return None

            if self.audio_mode == "full":
                self.midi_bridge.send_commands(frame.midi_commands, frame.pedal_commands)

            if record_active:
                self._active_human_display = {pitch}
                self._active_ai_display = {n.pitch for n in frame.planned_ai_notes}
            else:
                self._active_human_display.clear()
                self._active_ai_display.clear()

            # Trigger non-blocking background Deep Loop update every >= 0.45s
            if (now - self._last_director_ts) >= 0.45:
                latest = self.engine.tracker.latest_analysis()
                if latest is not None:
                    self._last_director_ts = now
                    threading.Thread(
                        target=self._async_director_refresh,
                        args=(latest, frame.stage, now),
                        daemon=True,
                    ).start()

            fdict = self._frame_to_dict(frame)
            self._latest_frame = fdict
            self.recent_frames.append(fdict)
            return fdict

    def _async_director_refresh(self, analysis: Any, stage: int, ts: float) -> None:
        try:
            directive = self.director.request_direction(analysis, current_stage=stage, now=ts)
            with self._lock:
                self.engine.set_directive(directive)
        except RuntimeError:
            pass

    def start_demo(self, scenario: str = "scenario_1_grand_arch") -> None:
        if scenario not in SCENARIOS:
            raise ValueError(f"Unknown scenario: {scenario}")
        self.stop_demo()
        with self._lock:
            self.engine.reset()
            self.recent_frames.clear()
            self._active_ai_display.clear()
            self._active_human_display.clear()
            self.demo_scenario = scenario
            self.demo_running = True
            self._demo_stop.clear()

        self._demo_thread = threading.Thread(target=self._run_demo_loop, args=(scenario,), daemon=True)
        self._demo_thread.start()

    def _run_demo_loop(self, scenario: str) -> None:
        notes = SCENARIOS[scenario]["notes"]
        t_sim = time.monotonic()
        for sn in notes:
            if self._demo_stop.is_set():
                break
            self.trigger_human_note(sn.pitch, sn.velocity, duration_s=sn.duration_s, ts=t_sim)
            step_s = sn.duration_s + sn.gap_after_s
            end_wait = time.monotonic() + min(1.8, step_s)
            while time.monotonic() < end_wait:
                if self._demo_stop.is_set():
                    break
                time.sleep(0.03)
            with self._lock:
                self.engine.process_human_note_off(sn.pitch, ts=t_sim + sn.duration_s)
            t_sim += step_s

        with self._lock:
            self.demo_running = False
            self._active_human_display.clear()
            self._active_ai_display.clear()

    def stop_demo(self) -> None:
        self._demo_stop.set()
        if self._demo_thread is not None and self._demo_thread.is_alive():
            self._demo_thread.join(timeout=0.5)
        with self._lock:
            self.demo_running = False
            self._active_human_display.clear()
            self._active_ai_display.clear()

    def panic(self) -> dict[str, Any]:
        self.stop_demo()
        with self._lock:
            note_offs, pedal_offs = self.engine.guard.panic()
            self.midi_bridge.send_panic(note_offs, pedal_offs)
            self._active_ai_display.clear()
            self._active_human_display.clear()
            return {
                "ok": True,
                "released_notes": len(note_offs),
                "panic_ms": self.engine.guard.last_panic_ms,
            }

    def snapshot(self) -> dict[str, Any]:
        with self._lock:
            guard_tel = self.engine.guard.telemetry()
            dir_st = self.director.status()
            return {
                "audio_mode": self.audio_mode,
                "demo_running": self.demo_running,
                "demo_scenario": self.demo_scenario,
                "midi": {
                    "connected": self.midi_info.available,
                    "input_port": self.midi_info.input_port,
                    "output_port": self.midi_info.output_port,
                    "backend": self.midi_info.backend,
                },
                "director": {
                    "mode": dir_st.mode,
                    "active_route": dir_st.active_route,
                    "failover_active": dir_st.failover_active,
                    "last_rtt_ms": dir_st.last_rtt_ms,
                    "last_error": dir_st.last_error,
                },
                "guard": {
                    "human_held": sorted(self._active_human_display),
                    "ai_held": sorted(self._active_ai_display),
                    "locked_keys": guard_tel.locked_keys,
                    "total_polyphony": guard_tel.total_polyphony,
                    "finger_collisions_prevented": guard_tel.finger_collisions_prevented,
                    "m2_collisions_slid": guard_tel.m2_collisions_slid,
                    "echo_suppressed_count": guard_tel.echo_suppressed_count,
                    "last_panic_ms": guard_tel.last_panic_ms,
                },
                "latest": self._latest_frame,
                "frames": list(self.recent_frames),
                "scenarios": [
                    {"id": k, "title": str(v["title"])}
                    for k, v in SCENARIOS.items()
                ],
            }


def create_app(*, connect_midi: bool = False) -> FastAPI:
    """Build the FastAPI live stage & studio UI server."""
    runtime = StageSessionRuntime(connect_midi=connect_midi)
    app = FastAPI(title="Strata Stage Piano Studio", version="5.0.0")
    app.state.runtime = runtime

    @app.get("/")
    def index() -> FileResponse:
        return FileResponse(WEB_DIR / "index.html")

    @app.get("/favicon.ico")
    def favicon() -> FileResponse:
        return FileResponse(STATIC_DIR / "favicon.ico")

    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")

    @app.get("/api/status")
    def get_status() -> dict[str, Any]:
        return runtime.snapshot()

    @app.post("/api/demo/start")
    def start_demo(req: DemoStartRequest | None = None) -> dict[str, Any]:
        sc = req.scenario if req else "scenario_1_grand_arch"
        if sc not in SCENARIOS:
            raise HTTPException(status_code=400, detail=f"Unknown scenario: {sc}")
        runtime.start_demo(sc)
        return {"ok": True, "scenario": sc}

    @app.post("/api/demo/stop")
    def stop_demo() -> dict[str, Any]:
        runtime.stop_demo()
        return {"ok": True}

    @app.post("/api/mode")
    def set_mode(req: ModeUpdateRequest) -> dict[str, Any]:
        runtime.director.set_mode(req.mode)
        return {"ok": True, "mode": req.mode}

    @app.post("/api/audio_mode")
    def set_audio_mode(req: AudioModeRequest) -> dict[str, Any]:
        runtime.audio_mode = req.audio_mode
        return {"ok": True, "audio_mode": req.audio_mode}

    @app.post("/api/note")
    def trigger_note(req: ManualNoteRequest) -> dict[str, Any]:
        frame = runtime.trigger_human_note(req.pitch, req.velocity, duration_s=req.duration_s)
        return {"ok": True, "frame": frame}

    @app.post("/api/panic")
    def panic() -> dict[str, Any]:
        return runtime.panic()

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket) -> None:
        await websocket.accept()
        try:
            while True:
                await websocket.send_json(runtime.snapshot())
                try:
                    await asyncio.wait_for(websocket.receive_text(), timeout=0.12)
                except TimeoutError:
                    continue
        except Exception:  # noqa: BLE001
            return

    return app


def main() -> int:
    load_remote_env()
    parser = argparse.ArgumentParser(description="Strata Stage & Studio UI Server")
    parser.add_argument("--host", default=os.environ.get("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PORT", "8000")))
    parser.add_argument("--live-midi", action="store_true", help="Enable USB-MIDI / CoreMIDI hardware bridge")
    args = parser.parse_args()
    app = create_app(connect_midi=args.live_midi)
    uvicorn.run(app, host=args.host, port=args.port, log_level="info")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

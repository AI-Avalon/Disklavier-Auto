"""FastAPI & WebSocket stage studio server for Sync-Strata x Monophonic Real-Time Parallel Layering."""
from __future__ import annotations

import asyncio
import threading
import time
from collections import deque
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from strata_piano.config import StrataConfig, load_config
from strata_piano.deep_director import DeepDirector
from strata_piano.demo_runner import DemoRunner
from strata_piano.fast_layerer import FastLayerer
from strata_piano.midi_guard import MidiGuard
from strata_piano.midi_io import DisklavierMidiIO
from strata_piano.music_theory import spell_pitch
from strata_piano.trace_recorder import TraceRecorder


class ModeRequest(BaseModel):
    layer_enabled: bool | None = None
    density_scale: float | None = Field(default=None, ge=0.3, le=1.4)
    breath_sensitivity: float | None = Field(default=None, ge=0.5, le=1.5)
    tonality: str | None = None


class NoteInputRequest(BaseModel):
    pitch: int = Field(ge=21, le=108)
    velocity: int = Field(default=68, ge=1, le=127)
    is_note_on: bool = True


class DemoStartRequest(BaseModel):
    scenario_id: str = "d_minor_3pass"
    loop: bool = True


class DirectorConfigRequest(BaseModel):
    sync_strata_url: str | None = None
    api_key: str | None = None
    tail_skip: int | None = Field(default=None, ge=0, le=16)
    timeout_s: float | None = Field(default=None, ge=0.5, le=30.0)
    local_fallback_llm_url: str | None = None


class DirectorTestRequest(BaseModel):
    url: str | None = None
    api_key: str | None = None
    tail_skip: int | None = Field(default=None, ge=0, le=16)
    run_inference_probe: bool = True


class MidiConnectRequest(BaseModel):
    port_hint: str = "Disklavier"


class StrataRuntime:
    """Coordinated runtime binding DeepDirector, FastLayerer, MidiGuard, MidiIO, and DemoRunner."""

    def __init__(self, config: StrataConfig | None = None, start_workers: bool = True) -> None:
        self.config = config or load_config()
        self.trace_recorder = TraceRecorder(trace_path=self.config.trace_path)
        self.guard = MidiGuard(calibration=self.config.calibration)
        self.director = DeepDirector(config=self.config, start_worker=start_workers)

        self._score_lock = threading.Lock()
        self._score_events: deque[dict[str, Any]] = deque(maxlen=16)
        self._ws_clients: set[WebSocket] = set()
        self._loop: asyncio.AbstractEventLoop | None = None

        self.layerer = FastLayerer(
            deep_director=self.director,
            midi_guard=self.guard,
            on_trace_event=self._on_trace,
            on_visual_note=self._on_visual,
            start_scheduler=start_workers,
        )
        self.midi_io = DisklavierMidiIO(
            guard=self.guard,
            on_human_note_on=lambda p, v, ts: self.layerer.handle_human_note_on(p, v, ts),
            on_human_note_off=lambda p, ts: self.layerer.handle_human_note_off(p, ts),
            port_hint=self.config.midi_port_hint,
        )
        self.guard.set_sender(self.midi_io.send_message)
        self.demo_runner = DemoRunner(self.layerer)

        # Seed initial score preview so the Grand Staff is meaningful even before first note
        self._seed_initial_preview()

    def _seed_initial_preview(self) -> None:
        h_name, h_vex = spell_pitch(62, "Dm")
        b_name, b_vex = spell_pitch(38, "Dm")
        i_name, i_vex = spell_pitch(57, "Dm")
        self._score_events.append(
            {
                "seq": 0,
                "human": {"pitch": 62, "name": h_name, "vex_key": h_vex, "velocity": 62},
                "ai": [
                    {"pitch": 38, "name": b_name, "vex_key": b_vex, "clef": "bass", "role": "bass_anchor", "velocity": 48},
                    {"pitch": 57, "name": i_name, "vex_key": i_vex, "clef": "bass", "role": "inner_harmony", "velocity": 44},
                ],
                "chord_symbol": "Dm(no3)",
                "damper_cc64": 44,
                "una_corda_cc67": 0,
            }
        )

    def bind_loop(self, loop: asyncio.AbstractEventLoop) -> None:
        self._loop = loop

    def shutdown(self) -> None:
        self.demo_runner.stop()
        self.midi_io.disconnect()
        self.layerer.stop()
        self.director.stop()

    def _on_trace(self, ev) -> None:
        rec = self.trace_recorder.record(ev)
        tonality = ev.tonality
        _, h_vex = spell_pitch(ev.human_pitch, tonality)
        ai_items = [
            {
                "pitch": n["pitch"],
                "name": n["note_name"],
                "vex_key": n["vex_key"],
                "clef": n["clef"],
                "role": n["role"],
                "velocity": n["velocity"],
                "collision_detoured": n["collision_detoured"],
                "dissonance_adjusted": n["dissonance_adjusted"],
            }
            for n in ev.ai_notes
        ]
        with self._score_lock:
            self._score_events.append(
                {
                    "seq": ev.seq,
                    "human": {
                        "pitch": ev.human_pitch,
                        "name": ev.human_name,
                        "vex_key": h_vex,
                        "velocity": ev.human_velocity,
                    },
                    "ai": ai_items,
                    "chord_symbol": ev.active_chord_symbol,
                    "damper_cc64": ev.damper_cc64,
                    "una_corda_cc67": ev.una_corda_cc67,
                }
            )
        self._push_ws_async({"type": "trace", "trace": rec, "snapshot": self.snapshot()})

    def _on_visual(self, msg: dict[str, Any]) -> None:
        self._push_ws_async({"type": "visual_note", "event": msg})

    def _push_ws_async(self, payload: dict[str, Any]) -> None:
        loop = self._loop
        if loop is None or not self._ws_clients or loop.is_closed():
            return
        try:
            asyncio.run_coroutine_threadsafe(self._broadcast(payload), loop)
        except Exception:
            pass

    async def _broadcast(self, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        for ws in list(self._ws_clients):
            try:
                await ws.send_json(payload)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._ws_clients.discard(ws)

    def snapshot(self) -> dict[str, Any]:
        field = self.director.get_field_snapshot()
        status = self.director.get_status()
        damper, una = self.guard.pedal_state()
        human_held = self.guard.human_held_pitches()
        ai_active = self.guard.active_ai_pitches()
        locked = sorted(self.guard.locked_pitches())
        with self._score_lock:
            score_frames = list(self._score_events)

        return {
            "timestamp": round(time.time(), 3),
            "layer_enabled": self.layerer.layer_enabled,
            "density_scale": self.layerer.density_scale,
            "breath_sensitivity": self.layerer.breath_sensitivity,
            "fast_latency_ms": self.layerer._last_fast_latency_ms,
            "midi_jitter_ms": self.layerer._last_midi_jitter_ms,
            "director": status.to_dict(),
            "harmonic_field": field.to_dict(),
            "keyboard": {
                "human_held": human_held,
                "ai_active": ai_active,
                "locked_zone": locked,
                "polyphony_total": self.guard.total_polyphony(),
                "polyphony_limit": self.config.calibration.hard_polyphony_limit,
            },
            "pedals": {
                "damper_cc64": damper,
                "una_corda_cc67": una,
            },
            "guard_audit": self.guard.audit.to_dict(),
            "midi_io": {
                "connected": bool(self.midi_io.connected_in_name or self.midi_io.connected_out_name),
                "in_port": self.midi_io.connected_in_name,
                "out_port": self.midi_io.connected_out_name,
            },
            "demo": self.demo_runner.status(),
            "score_frames": score_frames[-8:],
            "recent_traces": self.trace_recorder.recent(6),
            "config": self.config.to_public_dict(),
        }


def create_app(config: StrataConfig | None = None, start_workers: bool = True) -> FastAPI:
    runtime = StrataRuntime(config=config, start_workers=start_workers)
    web_dir = Path(__file__).resolve().parent / "web"
    static_dir = web_dir / "static"

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        runtime.bind_loop(asyncio.get_running_loop())
        # Probe Sync-Strata asynchronously on boot so status updates quickly
        if start_workers:
            threading.Thread(target=lambda: runtime.director.test_connection(run_inference_probe=False), daemon=True).start()
        try:
            yield
        finally:
            runtime.shutdown()

    app = FastAPI(title="Sync-Strata x Monophonic Piano Layering Studio", version="4.0.0", lifespan=lifespan)
    app.state.runtime = runtime

    if static_dir.exists():
        app.mount("/static", StaticFiles(directory=str(static_dir)), name="static")

    @app.get("/")
    async def index():
        return FileResponse(web_dir / "index.html")

    @app.get("/favicon.ico")
    async def favicon():
        ico = static_dir / "favicon.ico"
        if ico.exists():
            return FileResponse(ico)
        return JSONResponse({"ok": True})

    @app.get("/api/health")
    async def health():
        snap = runtime.snapshot()
        return {
            "ok": True,
            "version": "4.0.0",
            "director_backend": snap["director"]["active_backend"],
            "sync_strata_reachable": snap["director"]["sync_strata_reachable"],
            "fast_latency_ms": snap["fast_latency_ms"],
        }

    @app.get("/api/state")
    async def get_state():
        return runtime.snapshot()

    @app.post("/api/mode")
    async def update_mode(req: ModeRequest):
        if req.layer_enabled is not None:
            runtime.layerer.set_layer_enabled(req.layer_enabled)
        if req.density_scale is not None:
            runtime.layerer.density_scale = float(req.density_scale)
        if req.breath_sensitivity is not None:
            runtime.layerer.breath_sensitivity = float(req.breath_sensitivity)
        if req.tonality is not None:
            runtime.layerer.preferred_tonality = req.tonality or None
        return runtime.snapshot()

    @app.post("/api/note")
    async def inject_note(req: NoteInputRequest):
        if req.is_note_on:
            trace = runtime.layerer.handle_human_note_on(req.pitch, req.velocity)
            return {"ok": True, "trace": trace.to_dict(), "snapshot": runtime.snapshot()}
        runtime.layerer.handle_human_note_off(req.pitch)
        return {"ok": True, "snapshot": runtime.snapshot()}

    @app.post("/api/demo/start")
    async def start_demo(req: DemoStartRequest):
        info = runtime.demo_runner.start(req.scenario_id, loop=req.loop)
        return {"ok": True, "demo": info, "snapshot": runtime.snapshot()}

    @app.post("/api/demo/stop")
    async def stop_demo():
        runtime.demo_runner.stop()
        runtime.guard.panic()
        return {"ok": True, "snapshot": runtime.snapshot()}

    @app.post("/api/director/configure")
    async def configure_director(req: DirectorConfigRequest):
        cfg = runtime.director.configure(
            sync_strata_url=req.sync_strata_url,
            api_key=req.api_key,
            tail_skip=req.tail_skip,
            timeout_s=req.timeout_s,
            local_fallback_llm_url=req.local_fallback_llm_url,
        )
        return {"ok": True, "config": cfg, "director": runtime.director.get_status().to_dict()}

    @app.post("/api/director/test")
    async def test_director(req: DirectorTestRequest):
        res = await asyncio.to_thread(
            runtime.director.test_connection,
            req.url,
            req.api_key,
            req.tail_skip,
            req.run_inference_probe,
        )
        return {"ok": bool(res.get("ok")), "result": res, "director": runtime.director.get_status().to_dict()}

    @app.get("/api/midi/ports")
    async def midi_ports():
        return runtime.midi_io.list_ports()

    @app.post("/api/midi/connect")
    async def midi_connect(req: MidiConnectRequest):
        res = runtime.midi_io.connect(req.port_hint)
        return {"ok": bool(res.get("connected")), "midi": res}

    @app.post("/api/panic")
    async def trigger_panic():
        runtime.demo_runner.stop()
        elapsed_ms = runtime.guard.panic()
        return {"ok": True, "panic_ms": round(elapsed_ms, 3), "snapshot": runtime.snapshot()}

    @app.get("/api/trace/recent")
    async def recent_traces(limit: int = 20):
        return {"items": runtime.trace_recorder.recent(limit)}

    @app.websocket("/ws/live")
    async def ws_live(websocket: WebSocket):
        await websocket.accept()
        runtime._ws_clients.add(websocket)
        try:
            await websocket.send_json({"type": "snapshot", "snapshot": runtime.snapshot()})
            while True:
                try:
                    raw = await asyncio.wait_for(websocket.receive_json(), timeout=0.4)
                    kind = raw.get("type")
                    if kind == "note_on":
                        runtime.layerer.handle_human_note_on(int(raw["pitch"]), int(raw.get("velocity", 68)))
                    elif kind == "note_off":
                        runtime.layerer.handle_human_note_off(int(raw["pitch"]))
                    elif kind == "panic":
                        runtime.demo_runner.stop()
                        runtime.guard.panic()
                        await websocket.send_json({"type": "snapshot", "snapshot": runtime.snapshot()})
                except asyncio.TimeoutError:
                    await websocket.send_json({"type": "snapshot", "snapshot": runtime.snapshot()})
        except WebSocketDisconnect:
            pass
        except Exception:
            pass
        finally:
            runtime._ws_clients.discard(websocket)

    return app


app = create_app()

if __name__ == "__main__":
    import uvicorn

    cfg = load_config()
    uvicorn.run("strata_piano.server:app", host=cfg.host, port=cfg.port, log_level="info")

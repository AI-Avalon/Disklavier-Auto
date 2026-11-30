"""Single-cable USB-MIDI I/O adapter for Yamaha Disklavier with self-strike echo filtering."""
from __future__ import annotations

import threading
import time
from typing import Callable

import mido

from strata_piano.midi_guard import MidiGuard


class DisklavierMidiIO:
    """Manages optional single-cable USB-MIDI input/output cleanly on Windows, macOS, and headless CI."""

    def __init__(
        self,
        guard: MidiGuard,
        on_human_note_on: Callable[[int, int, float], None],
        on_human_note_off: Callable[[int, float], None],
        port_hint: str = "Disklavier",
    ) -> None:
        self.guard = guard
        self._on_human_note_on = on_human_note_on
        self._on_human_note_off = on_human_note_off
        self.port_hint = port_hint

        self._lock = threading.Lock()
        self._in_port = None
        self._out_port = None
        self.connected_in_name: str = ""
        self.connected_out_name: str = ""
        self._stop = threading.Event()
        self._poll_thread: threading.Thread | None = None

    def list_ports(self) -> dict[str, list[str]]:
        try:
            inputs = list(mido.get_input_names())
        except Exception:
            inputs = []
        try:
            outputs = list(mido.get_output_names())
        except Exception:
            outputs = []
        return {"inputs": inputs, "outputs": outputs}

    def connect(self, port_hint: str | None = None) -> dict[str, str | bool]:
        hint = (port_hint or self.port_hint or "Disklavier").lower()
        ports = self.list_ports()
        self.disconnect()

        in_match = next((n for n in ports["inputs"] if hint in n.lower()), None)
        out_match = next((n for n in ports["outputs"] if hint in n.lower()), None)

        try:
            if in_match:
                self._in_port = mido.open_input(in_match)
                self.connected_in_name = in_match
            if out_match:
                self._out_port = mido.open_output(out_match)
                self.connected_out_name = out_match
        except Exception as exc:
            self.disconnect()
            return {"connected": False, "error": str(exc), "in_port": "", "out_port": ""}

        if self._in_port is not None:
            self._stop.clear()
            self._poll_thread = threading.Thread(target=self._poll_input, name="DisklavierMidiIn", daemon=True)
            self._poll_thread.start()

        return {
            "connected": bool(self._in_port or self._out_port),
            "in_port": self.connected_in_name,
            "out_port": self.connected_out_name,
        }

    def disconnect(self) -> None:
        self._stop.set()
        if self._poll_thread and self._poll_thread.is_alive():
            self._poll_thread.join(timeout=1.0)
        self._poll_thread = None
        with self._lock:
            if self._in_port is not None:
                try:
                    self._in_port.close()
                except Exception:
                    pass
                self._in_port = None
            if self._out_port is not None:
                try:
                    self._out_port.close()
                except Exception:
                    pass
                self._out_port = None
        self.connected_in_name = ""
        self.connected_out_name = ""

    def send_message(self, payload: dict) -> None:
        """Send Note-On, Note-Off, or Pedal CC to the connected Disklavier output port."""
        with self._lock:
            out = self._out_port
        if out is None:
            return
        try:
            kind = payload.get("type")
            if kind == "note_on":
                out.send(mido.Message("note_on", note=int(payload["pitch"]), velocity=int(payload["velocity"])))
            elif kind == "note_off":
                out.send(mido.Message("note_off", note=int(payload["pitch"]), velocity=int(payload.get("velocity", 24))))
            elif kind == "cc":
                out.send(mido.Message("control_change", control=int(payload["cc"]), value=int(payload["value"])))
        except Exception:
            pass

    def _poll_input(self) -> None:
        while not self._stop.is_set():
            with self._lock:
                inp = self._in_port
            if inp is None:
                break
            try:
                for msg in inp.iter_pending():
                    now = time.monotonic()
                    if msg.type == "note_on" and msg.velocity > 0:
                        if self.guard.is_self_echo(msg.note, True, now):
                            continue
                        self._on_human_note_on(msg.note, msg.velocity, now)
                    elif msg.type in ("note_off", "note_on") and getattr(msg, "velocity", 0) == 0:
                        if self.guard.is_self_echo(msg.note, False, now):
                            continue
                        self._on_human_note_off(msg.note, now)
            except Exception:
                pass
            time.sleep(0.002)

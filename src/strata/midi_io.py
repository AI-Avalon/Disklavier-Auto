"""CoreMIDI / USB-MIDI live bridge with automatic Disklavier discovery and virtual fallback."""
from __future__ import annotations

import logging
import os
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass

from strata.disklavier_guard import MidiNoteCmd, PedalCmd

logger = logging.getLogger(__name__)


@dataclass(slots=True)
class MidiPortInfo:
    """Discovered MIDI port summary."""

    available: bool
    input_port: str | None
    output_port: str | None
    backend: str


class LiveMidiBridge:
    """Manages bidirectional USB-MIDI / CoreMIDI connection to Yamaha Disklavier."""

    def __init__(self, port_hint: str | None = None) -> None:
        self.port_hint = (port_hint or os.environ.get("MIDI_PORT_HINT", "Disklavier")).strip().lower()
        self._in_port = None
        self._out_port = None
        self._backend = "virtual"
        self._stop_event = threading.Event()
        self._listener_thread: threading.Thread | None = None
        self._note_on_cb: Callable[[int, int, float], None] | None = None
        self._note_off_cb: Callable[[int, float], None] | None = None

    def connect(
        self,
        on_note_on: Callable[[int, int, float], None],
        on_note_off: Callable[[int, float], None],
    ) -> MidiPortInfo:
        """Attempt to open matching MIDI IN/OUT ports via mido + python-rtmidi."""
        self._note_on_cb = on_note_on
        self._note_off_cb = on_note_off
        try:
            import mido

            in_names = mido.get_input_names()
            out_names = mido.get_output_names()
            matched_in = next((n for n in in_names if self.port_hint in n.lower()), in_names[0] if in_names else None)
            matched_out = next(
                (n for n in out_names if self.port_hint in n.lower()),
                out_names[0] if out_names else None,
            )
            if matched_in and matched_out:
                self._in_port = mido.open_input(matched_in)
                self._out_port = mido.open_output(matched_out)
                self._backend = "coremidi/rtmidi"
                self._stop_event.clear()
                self._listener_thread = threading.Thread(target=self._poll_loop, daemon=True)
                self._listener_thread.start()
                return MidiPortInfo(True, matched_in, matched_out, self._backend)
        except (ImportError, OSError, RuntimeError) as exc:
            logger.info("MIDI hardware unavailable (%s); running in virtual studio mode.", exc)
        return MidiPortInfo(False, None, None, "virtual")

    def _poll_loop(self) -> None:
        while not self._stop_event.is_set() and self._in_port is not None:
            for msg in self._in_port.iter_pending():
                now = time.monotonic()
                if msg.type == "note_on" and msg.velocity > 0 and self._note_on_cb:
                    self._note_on_cb(int(msg.note), int(msg.velocity), now)
                elif (msg.type == "note_off" or (msg.type == "note_on" and msg.velocity == 0)) and self._note_off_cb:
                    self._note_off_cb(int(msg.note), now)
            time.sleep(0.002)

    def send_commands(self, note_cmds: list[MidiNoteCmd], pedal_cmds: list[PedalCmd]) -> None:
        """Dispatch validated notes and pedals to the hardware MIDI output port."""
        if self._out_port is None:
            return
        try:
            import mido

            for cmd in note_cmds:
                msg_type = "note_on" if cmd.is_on else "note_off"
                self._out_port.send(
                    mido.Message(
                        msg_type,
                        channel=cmd.channel,
                        note=int(cmd.pitch),
                        velocity=int(cmd.velocity if cmd.is_on else 24),
                    )
                )
            for pcmd in pedal_cmds:
                self._out_port.send(
                    mido.Message("control_change", channel=0, control=int(pcmd.cc), value=int(pcmd.value))
                )
        except (OSError, RuntimeError) as exc:
            logger.warning("MIDI output send error: %s", exc)

    def send_panic(self, note_cmds: list[MidiNoteCmd], pedal_cmds: list[PedalCmd]) -> None:
        """Send immediate hardware All-Notes-Off + pedal release."""
        self.send_commands(note_cmds, pedal_cmds)
        if self._out_port is None:
            return
        try:
            import mido

            self._out_port.send(mido.Message("control_change", channel=0, control=123, value=0))
        except (OSError, RuntimeError):
            pass

    def close(self) -> None:
        self._stop_event.set()
        if self._in_port is not None:
            try:
                self._in_port.close()
            except OSError:
                pass
            self._in_port = None
        if self._out_port is not None:
            try:
                self._out_port.close()
            except OSError:
                pass
            self._out_port = None

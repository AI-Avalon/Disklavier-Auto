"""L5 Physical Disklavier Safety Guard: 30-voice cap, +/-2 key collision guard, echo suppression, dual-pedal throttling, <10ms panic."""
from __future__ import annotations

import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

from strata_piano.config import SafetyCalibration
from strata_piano.schemas import GuardAuditRecord


@dataclass(slots=True)
class EchoEntry:
    pitch: int
    is_note_on: bool
    sent_ts: float


class MidiGuard:
    """Thread-safe hardware gate protecting both the Yamaha Disklavier and the human performer's fingers."""

    def __init__(
        self,
        calibration: SafetyCalibration,
        send_midi_fn: Callable[[dict], None] | None = None,
    ) -> None:
        self.cal = calibration
        self._send_fn = send_midi_fn
        self._lock = threading.RLock()

        # Active note tracking
        self._human_held: dict[int, float] = {}
        self._human_release_guard: dict[int, float] = {}
        self._ai_active: dict[int, float] = {}  # pitch -> started_ts
        self._last_ai_note_on_ts: dict[int, float] = {}

        # Self-strike echo suppression ledger
        self._echo_ledger: deque[EchoEntry] = deque(maxlen=256)

        # Dual pedal throttler (CC#64 Damper, CC#67 Una Corda)
        self._last_cc_ts: dict[int, float] = {}
        self._last_cc_val: dict[int, int] = {}

        self.audit = GuardAuditRecord()

    def set_sender(self, send_midi_fn: Callable[[dict], None] | None) -> None:
        with self._lock:
            self._send_fn = send_midi_fn

    def _emit(self, msg: dict) -> None:
        if self._send_fn is not None:
            self._send_fn(msg)

    # ------------------------------------------------------------------
    # Human finger tracking & +/-2 semitone key collision guard
    # ------------------------------------------------------------------
    def register_human_note_on(self, pitch: int, ts: float | None = None) -> None:
        now = time.monotonic() if ts is None else ts
        p = max(21, min(108, int(pitch)))
        with self._lock:
            self._human_held[p] = now
            self._human_release_guard.pop(p, None)

    def register_human_note_off(self, pitch: int, ts: float | None = None) -> None:
        now = time.monotonic() if ts is None else ts
        p = int(pitch)
        with self._lock:
            self._human_held.pop(p, None)
            self._human_release_guard[p] = now + (self.cal.human_release_guard_ms / 1000.0)

    def locked_pitches(self, ts: float | None = None) -> set[int]:
        """Return all keys occupied by human fingers plus +/- key_collision_radius_semitones."""
        now = time.monotonic() if ts is None else ts
        radius = self.cal.key_collision_radius_semitones
        with self._lock:
            expired = [p for p, exp in self._human_release_guard.items() if now > exp]
            for p in expired:
                self._human_release_guard.pop(p, None)
            centers = set(self._human_held.keys()) | set(self._human_release_guard.keys())
        locked: set[int] = set()
        for c in centers:
            for delta in range(-radius, radius + 1):
                k = c + delta
                if 21 <= k <= 108:
                    locked.add(k)
        return locked

    def detour_if_colliding(
        self,
        pitch: int,
        allowed_pcs: list[int],
        min_pitch: int,
        max_pitch: int,
        ts: float | None = None,
    ) -> tuple[int | None, bool]:
        """Ensure AI never strikes within +/-2 semitones of any human key."""
        locked = self.locked_pitches(ts)
        p = max(min_pitch, min(max_pitch, int(pitch)))
        if p not in locked:
            return p, False

        pcs = set(allowed_pcs) if allowed_pcs else {p % 12}
        # First try exact octave shifts preserving pitch class
        candidates: list[int] = []
        for oct_shift in (-12, 12, -24, 24):
            cand = p + oct_shift
            if min_pitch <= cand <= max_pitch and cand not in locked:
                candidates.append(cand)
        if candidates:
            best = min(candidates, key=lambda c: abs(c - p))
            with self._lock:
                self.audit.collision_avoids += 1
            return best, True

        # Next search nearest allowed chord tone outside the locked region
        best_chord_p: int | None = None
        best_dist = 999
        for cand in range(min_pitch, max_pitch + 1):
            if cand in locked:
                continue
            if (cand % 12) in pcs:
                dist = abs(cand - p)
                if dist < best_dist:
                    best_dist = dist
                    best_chord_p = cand
        if best_chord_p is not None:
            with self._lock:
                self.audit.collision_avoids += 1
            return best_chord_p, True

        with self._lock:
            self.audit.collision_avoids += 1
        return None, True

    # ------------------------------------------------------------------
    # Self-strike echo cancellation ledger (MIDI IN filtering)
    # ------------------------------------------------------------------
    def record_ai_send(self, pitch: int, is_note_on: bool, ts: float | None = None) -> None:
        now = time.monotonic() if ts is None else ts
        with self._lock:
            self._echo_ledger.append(EchoEntry(pitch=int(pitch), is_note_on=bool(is_note_on), sent_ts=now))

    def is_self_echo(self, pitch: int, is_note_on: bool, ts: float | None = None) -> bool:
        """Return True and consume matching entry if this MIDI IN message is AI's own physical echo."""
        now = time.monotonic() if ts is None else ts
        window_s = self.cal.echo_window_ms / 1000.0
        with self._lock:
            # Prune stale entries first
            while self._echo_ledger and (now - self._echo_ledger[0].sent_ts) > window_s:
                self._echo_ledger.popleft()
            for idx, entry in enumerate(self._echo_ledger):
                if entry.pitch == int(pitch) and entry.is_note_on == bool(is_note_on):
                    del self._echo_ledger[idx]
                    self.audit.echoes_suppressed += 1
                    return True
        return False

    # ------------------------------------------------------------------
    # Disklavier Note Admission, Retrigger Lock, 30-Voice Cap & TTL
    # ------------------------------------------------------------------
    def total_polyphony(self) -> int:
        with self._lock:
            return len(self._human_held) + len(self._ai_active)

    def active_ai_pitches(self) -> list[int]:
        with self._lock:
            return sorted(self._ai_active.keys())

    def human_held_pitches(self) -> list[int]:
        with self._lock:
            return sorted(self._human_held.keys())

    def clamp_velocity(self, velocity: int) -> int:
        return max(self.cal.velocity_min, min(self.cal.velocity_max, int(velocity)))

    def admit_ai_note_on(
        self,
        pitch: int,
        velocity: int,
        ts: float | None = None,
        emit: bool = True,
    ) -> tuple[bool, int, str]:
        """Gate an AI Note-On against collision, 60ms retrigger, vel clamp, and 30-voice hard cap."""
        now = time.monotonic() if ts is None else ts
        p = max(21, min(108, int(pitch)))
        vel = self.clamp_velocity(velocity)

        if p in self.locked_pitches(now):
            return False, vel, "collision_locked"

        with self._lock:
            last_on = self._last_ai_note_on_ts.get(p)
            if last_on is not None and (now - last_on) * 1000.0 < self.cal.min_retrigger_ms:
                self.audit.retrigger_blocks += 1
                return False, vel, "retrigger_60ms_guard"

            # If already active on AI side, release cleanly first if retrigger window passed
            if p in self._ai_active:
                self._ai_active.pop(p, None)
                self.record_ai_send(p, False, now)
                if emit:
                    self._emit({"type": "note_off", "pitch": p, "velocity": 24, "ts": now})

            # Hard combined polyphony limit (Human + AI <= 30)
            while (len(self._human_held) + len(self._ai_active)) >= self.cal.hard_polyphony_limit:
                if not self._ai_active:
                    return False, vel, "human_polyphony_full"
                oldest_pitch = min(self._ai_active, key=lambda k: self._ai_active[k])
                self._ai_active.pop(oldest_pitch, None)
                self.audit.polyphony_evictions += 1
                self.record_ai_send(oldest_pitch, False, now)
                if emit:
                    self._emit({"type": "note_off", "pitch": oldest_pitch, "velocity": 22, "ts": now})

            self._ai_active[p] = now
            self._last_ai_note_on_ts[p] = now
            self.record_ai_send(p, True, now)
            if emit:
                self._emit({"type": "note_on", "pitch": p, "velocity": vel, "ts": now})
            return True, vel, "admitted"

    def release_ai_note(self, pitch: int, release_velocity: int = 24, ts: float | None = None, emit: bool = True) -> bool:
        now = time.monotonic() if ts is None else ts
        p = int(pitch)
        rvel = max(self.cal.release_velocity_min, min(self.cal.release_velocity_max, int(release_velocity)))
        with self._lock:
            if p not in self._ai_active:
                return False
            self._ai_active.pop(p, None)
            self.record_ai_send(p, False, now)
            if emit:
                self._emit({"type": "note_off", "pitch": p, "velocity": rvel, "ts": now})
            return True

    def sweep_ttl(self, ts: float | None = None, emit: bool = True) -> list[int]:
        """Force Note-Off for any AI note held longer than 10.0s."""
        now = time.monotonic() if ts is None else ts
        expired: list[int] = []
        with self._lock:
            for p, started in list(self._ai_active.items()):
                if (now - started) >= self.cal.note_ttl_s:
                    expired.append(p)
            for p in expired:
                self._ai_active.pop(p, None)
                self.audit.ttl_releases += 1
                self.record_ai_send(p, False, now)
                if emit:
                    self._emit({"type": "note_off", "pitch": p, "velocity": 22, "ts": now})
        return expired

    # ------------------------------------------------------------------
    # Dual Pedal Throttler (CC#64 Damper + CC#67 Una Corda)
    # ------------------------------------------------------------------
    def send_pedal_cc(self, cc: int, value: int, ts: float | None = None, emit: bool = True) -> tuple[bool, int]:
        """Throttle CC#64 / CC#67 to >=40ms & >=3 deadband; bypass deadband on crisp zero release."""
        cc_num = int(cc)
        if cc_num in self.cal.blocked_cc or cc_num not in (64, 67):
            with self._lock:
                self.audit.pedal_throttles += 1
            return False, 0

        now = time.monotonic() if ts is None else ts
        val = max(0, min(127, int(value)))

        with self._lock:
            last_t = self._last_cc_ts.get(cc_num)
            last_v = self._last_cc_val.get(cc_num)

            if last_t is not None and (now - last_t) * 1000.0 < self.cal.pedal_min_interval_ms:
                # Allow immediate zeroing on panic/clean release only if value changed noticeably
                if not (val == 0 and last_v is not None and last_v > 0 and (now - last_t) * 1000.0 >= 15.0):
                    self.audit.pedal_throttles += 1
                    return False, last_v if last_v is not None else val

            if last_v is not None and abs(val - last_v) < self.cal.pedal_deadband and val != 0:
                self.audit.pedal_throttles += 1
                return False, last_v

            if last_v is not None and val == last_v:
                return False, last_v

            self._last_cc_ts[cc_num] = now
            self._last_cc_val[cc_num] = val
            if emit:
                self._emit({"type": "cc", "cc": cc_num, "value": val, "ts": now})
            return True, val

    def pedal_state(self) -> tuple[int, int]:
        with self._lock:
            return self._last_cc_val.get(64, 0), self._last_cc_val.get(67, 0)

    # ------------------------------------------------------------------
    # < 10ms Emergency PANIC
    # ------------------------------------------------------------------
    def panic(self, emit: bool = True) -> float:
        """Immediately silence all active AI notes and reset CC#64 & CC#67 (<10ms)."""
        t0 = time.perf_counter()
        with self._lock:
            active = list(self._ai_active.keys())
            self._ai_active.clear()
            self._human_held.clear()
            self._human_release_guard.clear()
            self._last_cc_val[64] = 0
            self._last_cc_val[67] = 0
            now = time.monotonic()
            if emit:
                for p in active:
                    self._emit({"type": "note_off", "pitch": p, "velocity": 20, "ts": now})
                self._emit({"type": "cc", "cc": 64, "value": 0, "ts": now})
                self._emit({"type": "cc", "cc": 67, "value": 0, "ts": now})
                self._emit({"type": "cc", "cc": 123, "value": 0, "ts": now})
                self._emit({"type": "cc", "cc": 120, "value": 0, "ts": now})
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self.audit.panic_count += 1
            self.audit.last_panic_ms = round(elapsed_ms, 3)
            return elapsed_ms

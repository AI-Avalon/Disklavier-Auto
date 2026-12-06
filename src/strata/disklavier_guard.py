"""Hardware safety guard, finger collision prevention, m2 avoidance, echo cancellation, and <10ms panic."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass, field

MIN_PIANO_PITCH = 21  # A0
MAX_PIANO_PITCH = 108  # C8
MIN_VELOCITY = 18
MAX_VELOCITY = 112
MAX_TOTAL_POLYPHONY = 30
FINGER_LOCK_SEMITONES = 2
MIN_KEY_REPEAT_S = 0.060
PEDAL_MIN_INTERVAL_S = 0.040
PEDAL_MIN_DELTA = 3
NOTE_TTL_S = 10.0
ECHO_WINDOW_S = 0.320


@dataclass(slots=True)
class MidiNoteCmd:
    """Validated MIDI note output command ready for Disklavier dispatch or timeline recording."""

    pitch: int
    velocity: int
    is_on: bool
    channel: int = 0
    role: str = "accompaniment"  # accompaniment | bass | obligato | panic
    ts: float = 0.0
    adjusted_from: int | None = None


@dataclass(slots=True)
class PedalCmd:
    """Validated continuous pedal CC command (CC#64 damper or CC#67 una corda)."""

    cc: int  # 64 or 67
    value: int
    ts: float = 0.0


@dataclass(slots=True)
class ActiveAiNote:
    """Tracks an active AI-held solenoid key for polyphony cap and 10s TTL."""

    pitch: int
    velocity: int
    started_ts: float
    role: str = "accompaniment"


@dataclass(slots=True)
class GuardTelemetry:
    """Live counters exposed to HUD and MCP quality analysis."""

    human_held_count: int = 0
    ai_active_count: int = 0
    total_polyphony: int = 0
    locked_keys: list[int] = field(default_factory=list)
    finger_collisions_prevented: int = 0
    m2_collisions_slid: int = 0
    echo_suppressed_count: int = 0
    polyphony_pruned_count: int = 0
    repeat_blocked_count: int = 0
    pedal_throttled_count: int = 0
    ttl_expired_count: int = 0
    last_panic_ms: float = 0.0
    damper_cc64: int = 0
    una_corda_cc67: int = 0


class DisklavierGuard:
    """Real-time safety filter protecting both human pianist fingers and Yamaha Disklavier solenoids."""

    def __init__(
        self,
        *,
        max_polyphony: int = MAX_TOTAL_POLYPHONY,
        finger_lock_semitones: int = FINGER_LOCK_SEMITONES,
        min_repeat_s: float = MIN_KEY_REPEAT_S,
        pedal_min_interval_s: float = PEDAL_MIN_INTERVAL_S,
        pedal_min_delta: int = PEDAL_MIN_DELTA,
        note_ttl_s: float = NOTE_TTL_S,
        echo_window_s: float = ECHO_WINDOW_S,
    ) -> None:
        self.max_polyphony = max_polyphony
        self.finger_lock_semitones = finger_lock_semitones
        self.min_repeat_s = min_repeat_s
        self.pedal_min_interval_s = pedal_min_interval_s
        self.pedal_min_delta = pedal_min_delta
        self.note_ttl_s = note_ttl_s
        self.echo_window_s = echo_window_s

        self.human_held: dict[int, float] = {}
        self.last_human_pitch: int | None = None
        self.last_human_ts: float = -999.0

        self.ai_active: dict[int, ActiveAiNote] = {}
        self._last_ai_note_on_ts: dict[int, float] = {}
        self._sent_echo_window: deque[tuple[int, float]] = deque(maxlen=512)

        self._last_cc64_ts: float = -999.0
        self._last_cc64_val: int = 0
        self._last_cc67_ts: float = -999.0
        self._last_cc67_val: int = 0

        self.finger_collisions_prevented = 0
        self.m2_collisions_slid = 0
        self.echo_suppressed_count = 0
        self.polyphony_pruned_count = 0
        self.repeat_blocked_count = 0
        self.pedal_throttled_count = 0
        self.ttl_expired_count = 0
        self.last_panic_ms = 0.0

    def reset(self) -> None:
        """Reset all held notes, pedal states, and echo history."""
        self.human_held.clear()
        self.last_human_pitch = None
        self.last_human_ts = -999.0
        self.ai_active.clear()
        self._last_ai_note_on_ts.clear()
        self._sent_echo_window.clear()
        self._last_cc64_ts = -999.0
        self._last_cc64_val = 0
        self._last_cc67_ts = -999.0
        self._last_cc67_val = 0

    def _prune_echo_window(self, now: float) -> None:
        cutoff = now - self.echo_window_s
        while self._sent_echo_window and self._sent_echo_window[0][1] < cutoff:
            self._sent_echo_window.popleft()

    def is_echo_from_self(self, pitch: int, now: float | None = None) -> bool:
        """Return True if an incoming MIDI event matches a recent AI note-on within the echo window."""
        ts = time.monotonic() if now is None else now
        self._prune_echo_window(ts)
        for sent_pitch, sent_ts in self._sent_echo_window:
            if sent_pitch == pitch and 0.0 <= (ts - sent_ts) <= self.echo_window_s:
                self.echo_suppressed_count += 1
                return True
        return False

    def ingest_human_midi(self, pitch: int, velocity: int, is_note_on: bool, now: float | None = None) -> bool:
        """Process incoming MIDI from Disklavier/keyboard. Returns False if discarded as self-echo."""
        ts = time.monotonic() if now is None else now
        if self.is_echo_from_self(pitch, ts):
            return False

        if is_note_on and velocity > 0:
            self.human_held[pitch] = ts
            self.last_human_pitch = pitch
            self.last_human_ts = ts
        else:
            self.human_held.pop(pitch, None)
        return True

    def locked_key_set(self) -> set[int]:
        """Return all MIDI keys physically locked around currently depressed human fingers (+-2 semitones)."""
        locked: set[int] = set()
        for hp in self.human_held:
            for delta in range(-self.finger_lock_semitones, self.finger_lock_semitones + 1):
                k = hp + delta
                if MIN_PIANO_PITCH <= k <= MAX_PIANO_PITCH:
                    locked.add(k)
        return locked

    def _human_reference_pitches(self, now: float) -> list[int]:
        refs = list(self.human_held.keys())
        if (
            self.last_human_pitch is not None
            and (now - self.last_human_ts) <= 0.250
            and self.last_human_pitch not in refs
        ):
            refs.append(self.last_human_pitch)
        return refs

    def _has_dissonant_clash(self, pitch: int, refs: list[int], *, allow_wide_maj7: bool) -> bool:
        for h in refs:
            abs_diff = abs(pitch - h)
            if abs_diff <= 2:
                return True
            pc_diff = (pitch - h) % 12
            if pc_diff in (1, 11):
                if allow_wide_maj7 and pc_diff == 11 and abs_diff >= 14 and pitch < h:
                    # Wide lower-register maj7 support (>= 14 semitones below melody) can be deliberate
                    continue
                if abs_diff == 1 or abs_diff <= 13 or not allow_wide_maj7:
                    return True
        return False

    def _find_safe_pitch(
        self,
        desired_pitch: int,
        refs: list[int],
        locked: set[int],
        *,
        allow_wide_maj7: bool,
    ) -> tuple[int | None, bool, bool]:
        """Resolve finger lock (+-2) and m2/M7 collision by sliding to nearest consonant pitch.

        Returns (safe_pitch, was_finger_locked, was_m2_slid).
        """
        clamped = max(MIN_PIANO_PITCH, min(MAX_PIANO_PITCH, int(desired_pitch)))
        was_locked = clamped in locked
        was_clashed = self._has_dissonant_clash(clamped, refs, allow_wide_maj7=allow_wide_maj7)
        if not was_locked and not was_clashed:
            return clamped, False, False

        # Candidate offsets ordered by musical consonance & minimal voice-leading displacement.
        # Below C3 (MIDI 48), prefer octave/fifth shifts over tight +-3/+-4 slides to preserve Low-Interval Limit.
        if clamped < 48:
            offsets = (12, 7, 19, 15, 16, 24, -12, -7, 5, -5, 4, 3, -3, -4)
        else:
            offsets = (
                -3, 3, -4, 4, -5, 5, -7, 7, -8, 8, -9, 9, -2, 2, -12, 12,
                -15, 15, -16, 16, -19, 19, -24, 24,
            )
        for off in offsets:
            cand = clamped + off
            if not (MIN_PIANO_PITCH <= cand <= MAX_PIANO_PITCH):
                continue
            if cand in locked:
                continue
            if self._has_dissonant_clash(cand, refs, allow_wide_maj7=allow_wide_maj7):
                continue
            return cand, was_locked, was_clashed

        # Fallback scan across safe register
        for dist in range(1, 36):
            for sign in (-1, 1):
                cand = clamped + sign * dist
                if not (MIN_PIANO_PITCH <= cand <= MAX_PIANO_PITCH):
                    continue
                if cand in locked:
                    continue
                if not self._has_dissonant_clash(cand, refs, allow_wide_maj7=allow_wide_maj7):
                    return cand, was_locked, was_clashed
        return None, was_locked, was_clashed

    def filter_ai_note_on(
        self,
        pitch: int,
        velocity: int,
        *,
        role: str = "accompaniment",
        now: float | None = None,
        allow_wide_maj7: bool = False,
    ) -> list[MidiNoteCmd]:
        """Validate a single AI Note-On request and return safe MIDI commands (including any pruned Note-Offs)."""
        ts = time.monotonic() if now is None else now
        locked = self.locked_key_set()
        refs = self._human_reference_pitches(ts)

        safe_pitch, was_locked, was_clashed = self._find_safe_pitch(
            pitch, refs, locked, allow_wide_maj7=allow_wide_maj7
        )
        if safe_pitch is None:
            if was_locked:
                self.finger_collisions_prevented += 1
            return []

        if was_locked:
            self.finger_collisions_prevented += 1
        if was_clashed and (not was_locked or safe_pitch != pitch):
            self.m2_collisions_slid += 1

        # Same-key 60ms repetition protection
        last_on = self._last_ai_note_on_ts.get(safe_pitch, -999.0)
        if (ts - last_on) < self.min_repeat_s:
            self.repeat_blocked_count += 1
            return []

        cmds: list[MidiNoteCmd] = []
        # Retrigger clean Note-Off if key already sounding by AI
        if safe_pitch in self.ai_active:
            self.ai_active.pop(safe_pitch, None)
            cmds.append(MidiNoteCmd(pitch=safe_pitch, velocity=0, is_on=False, role=role, ts=ts))

        # Enforce 30-note combined polyphony cap (human + AI <= max_polyphony)
        while (len(self.human_held) + len(self.ai_active)) >= self.max_polyphony and self.ai_active:
            # Prune lowest-priority (non-bass, oldest, softest) active AI note first
            victim_pitch = min(
                self.ai_active.keys(),
                key=lambda p: (
                    1 if self.ai_active[p].role == "bass" else 0,
                    self.ai_active[p].started_ts,
                    self.ai_active[p].velocity,
                ),
            )
            self.ai_active.pop(victim_pitch, None)
            self.polyphony_pruned_count += 1
            cmds.append(MidiNoteCmd(pitch=victim_pitch, velocity=0, is_on=False, role="prune", ts=ts))

        if (len(self.human_held) + len(self.ai_active)) >= self.max_polyphony:
            # Human alone fills >= 30 keys; do not add AI note
            return cmds

        safe_vel = max(MIN_VELOCITY, min(MAX_VELOCITY, int(velocity)))
        self.ai_active[safe_pitch] = ActiveAiNote(
            pitch=safe_pitch,
            velocity=safe_vel,
            started_ts=ts,
            role=role,
        )
        self._last_ai_note_on_ts[safe_pitch] = ts
        self._sent_echo_window.append((safe_pitch, ts))
        cmds.append(
            MidiNoteCmd(
                pitch=safe_pitch,
                velocity=safe_vel,
                is_on=True,
                role=role,
                ts=ts,
                adjusted_from=pitch if safe_pitch != pitch else None,
            )
        )
        return cmds

    def release_ai_note(self, pitch: int, now: float | None = None) -> list[MidiNoteCmd]:
        """Release an active AI note cleanly."""
        ts = time.monotonic() if now is None else now
        if pitch not in self.ai_active:
            return []
        note = self.ai_active.pop(pitch)
        self._sent_echo_window.append((pitch, ts))
        return [MidiNoteCmd(pitch=pitch, velocity=0, is_on=False, role=note.role, ts=ts)]

    def expire_ttl_notes(self, now: float | None = None) -> list[MidiNoteCmd]:
        """Auto-release any AI notes held longer than 10s TTL."""
        ts = time.monotonic() if now is None else now
        expired = [p for p, info in self.ai_active.items() if (ts - info.started_ts) >= self.note_ttl_s]
        cmds: list[MidiNoteCmd] = []
        for p in expired:
            info = self.ai_active.pop(p)
            self.ttl_expired_count += 1
            self._sent_echo_window.append((p, ts))
            cmds.append(MidiNoteCmd(pitch=p, velocity=0, is_on=False, role=info.role, ts=ts))
        return cmds

    def filter_pedal(self, cc: int, value: int, now: float | None = None, *, force: bool = False) -> PedalCmd | None:
        """Throttle CC#64 (damper) and CC#67 (una corda) with 40ms / +-3 deadband."""
        if cc not in (64, 67):
            return None
        ts = time.monotonic() if now is None else now
        clamped_val = max(0, min(127, int(value)))

        last_ts = self._last_cc64_ts if cc == 64 else self._last_cc67_ts
        last_val = self._last_cc64_val if cc == 64 else self._last_cc67_val

        if not force:
            if (ts - last_ts) < self.pedal_min_interval_s:
                self.pedal_throttled_count += 1
                return None
            # Allow explicit zero reset (repedaling lift) if delta >= 1 and interval satisfied
            if clamped_val != 0 and abs(clamped_val - last_val) < self.pedal_min_delta:
                self.pedal_throttled_count += 1
                return None
            if clamped_val == 0 and last_val == 0:
                return None

        if cc == 64:
            self._last_cc64_ts = ts
            self._last_cc64_val = clamped_val
        else:
            self._last_cc67_ts = ts
            self._last_cc67_val = clamped_val
        return PedalCmd(cc=cc, value=clamped_val, ts=ts)

    def panic(self, now: float | None = None) -> tuple[list[MidiNoteCmd], list[PedalCmd]]:
        """Immediate <10ms emergency release of all AI solenoids and pedals."""
        t0 = time.perf_counter()
        ts = time.monotonic() if now is None else now
        note_cmds: list[MidiNoteCmd] = []
        for p in sorted(self.ai_active.keys()):
            note_cmds.append(MidiNoteCmd(pitch=p, velocity=0, is_on=False, role="panic", ts=ts))
        self.ai_active.clear()
        self.human_held.clear()

        self._last_cc64_ts = ts
        self._last_cc64_val = 0
        self._last_cc67_ts = ts
        self._last_cc67_val = 0
        pedal_cmds = [
            PedalCmd(cc=64, value=0, ts=ts),
            PedalCmd(cc=67, value=0, ts=ts),
        ]
        self.last_panic_ms = (time.perf_counter() - t0) * 1000.0
        return note_cmds, pedal_cmds

    def telemetry(self) -> GuardTelemetry:
        """Snapshot of safety counters and locked key state."""
        return GuardTelemetry(
            human_held_count=len(self.human_held),
            ai_active_count=len(self.ai_active),
            total_polyphony=len(self.human_held) + len(self.ai_active),
            locked_keys=sorted(self.locked_key_set()),
            finger_collisions_prevented=self.finger_collisions_prevented,
            m2_collisions_slid=self.m2_collisions_slid,
            echo_suppressed_count=self.echo_suppressed_count,
            polyphony_pruned_count=self.polyphony_pruned_count,
            repeat_blocked_count=self.repeat_blocked_count,
            pedal_throttled_count=self.pedal_throttled_count,
            ttl_expired_count=self.ttl_expired_count,
            last_panic_ms=round(self.last_panic_ms, 4),
            damper_cc64=self._last_cc64_val,
            una_corda_cc67=self._last_cc67_val,
        )

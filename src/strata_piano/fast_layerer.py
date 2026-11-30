"""Fast Loop (<15ms) Monophonic Real-Time Simultaneous Polyphonic Layering Engine."""
from __future__ import annotations

import heapq
import threading
import time
from collections import deque
from dataclasses import dataclass, field
from typing import Callable

from strata_piano.deep_director import DeepDirector
from strata_piano.midi_guard import MidiGuard
from strata_piano.music_theory import MotifRepetitionTracker, resolve_dissonance, spell_pitch
from strata_piano.schemas import HarmonicField, HumanNoteEvent, LayerNoteOutput, TraceEvent


@dataclass(order=True, slots=True)
class _ScheduledAction:
    due_ts: float
    seq: int
    kind: str = field(compare=False)  # ai_note_on | ai_note_off | pedal_cc
    pitch: int = field(default=0, compare=False)
    velocity: int = field(default=60, compare=False)
    cc: int = field(default=64, compare=False)
    value: int = field(default=0, compare=False)
    role: str = field(default="", compare=False)


class FastLayerer:
    """Sub-15ms CPU-bound engine layering 4 musical piano voices concurrently with live human monophony."""

    def __init__(
        self,
        deep_director: DeepDirector,
        midi_guard: MidiGuard,
        on_trace_event: Callable[[TraceEvent], None] | None = None,
        on_visual_note: Callable[[dict], None] | None = None,
        start_scheduler: bool = True,
    ) -> None:
        self.director = deep_director
        self.guard = midi_guard
        self._on_trace = on_trace_event
        self._on_visual = on_visual_note

        self.layer_enabled: bool = True
        self.density_scale: float = 1.0  # 0.3 .. 1.4
        self.breath_sensitivity: float = 1.0  # 0.5 .. 1.5
        self.preferred_tonality: str | None = None

        self._lock = threading.RLock()
        self._motif_tracker = MotifRepetitionTracker()
        self._recent_pitches: deque[int] = deque(maxlen=24)
        self._recent_velocities: deque[int] = deque(maxlen=24)
        self._recent_iois_ms: deque[float] = deque(maxlen=16)

        self._last_human_ts: float | None = None
        self._prev_human_pitch: int | None = None
        self._note_count: int = 0
        self._trace_seq: int = 0
        self._last_chord_symbol: str = ""
        self._last_counterpoint_pitch: int = 69
        self._last_fast_latency_ms: float = 0.0
        self._last_midi_jitter_ms: float = 0.0
        self._settled_idle: bool = True

        # Priority queue for staggered arpeggios, suspension resolutions, and note-offs
        self._sched_heap: list[_ScheduledAction] = []
        self._sched_seq: int = 0
        self._stop_event = threading.Event()
        self._scheduler_thread: threading.Thread | None = None
        if start_scheduler:
            self._scheduler_thread = threading.Thread(target=self._scheduler_loop, name="FastLayerScheduler", daemon=True)
            self._scheduler_thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._scheduler_thread and self._scheduler_thread.is_alive():
            self._scheduler_thread.join(timeout=1.5)

    def reset_musical_memory(self) -> None:
        with self._lock:
            self._motif_tracker.reset()
            self._recent_pitches.clear()
            self._recent_velocities.clear()
            self._recent_iois_ms.clear()
            self._last_human_ts = None
            self._prev_human_pitch = None
            self._note_count = 0
            self._last_chord_symbol = ""
            self._sched_heap.clear()
        self.guard.panic()

    def set_layer_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.layer_enabled = bool(enabled)
            if not self.layer_enabled:
                # Immediately drop pending AI scheduled notes & release active AI voices cleanly
                self._sched_heap = [a for a in self._sched_heap if a.kind == "pedal_cc"]
                heapq.heapify(self._sched_heap)
                for p in self.guard.active_ai_pitches():
                    self.guard.release_ai_note(p, release_velocity=24)
                self.guard.send_pedal_cc(64, 0)
                self.guard.send_pedal_cc(67, 0)

    def _schedule(self, delay_ms: float, kind: str, **kwargs) -> None:
        due = time.monotonic() + max(0.0, delay_ms) / 1000.0
        self._sched_seq += 1
        heapq.heappush(self._sched_heap, _ScheduledAction(due_ts=due, seq=self._sched_seq, kind=kind, **kwargs))

    def handle_human_note_off(self, pitch: int, ts: float | None = None) -> None:
        self.guard.register_human_note_off(pitch, ts)
        if self._on_visual:
            self._on_visual({"kind": "human_off", "pitch": int(pitch), "ts": time.monotonic()})

    def handle_human_note_on(
        self,
        pitch: int,
        velocity: int,
        ts: float | None = None,
        emit_immediately: bool = True,
    ) -> TraceEvent:
        """Process a monophonic human strike and dispatch simultaneous polyphonic layers in <15ms."""
        t_start = time.perf_counter()
        now = time.monotonic() if ts is None else ts
        hp = max(21, min(108, int(pitch)))
        hvel = max(1, min(127, int(velocity)))

        # Register human finger position first for +/-2 key collision protection
        self.guard.register_human_note_on(hp, now)

        with self._lock:
            self._settled_idle = False
            ioi_ms = 480.0
            if self._last_human_ts is not None:
                dt_ms = (now - self._last_human_ts) * 1000.0
                if 45.0 <= dt_ms <= 3500.0:
                    ioi_ms = dt_ms
                    self._recent_iois_ms.append(ioi_ms)
            self._last_human_ts = now

            mean_ioi = sum(self._recent_iois_ms) / max(1, len(self._recent_iois_ms))
            bpm_est = round(60000.0 / max(180.0, min(2000.0, mean_ioi)), 1)
            beat_ms = max(260.0, min(1150.0, mean_ioi))

            self._note_count += 1
            self._recent_pitches.append(hp)
            self._recent_velocities.append(hvel)
            rep_pass = self._motif_tracker.push_pitch(hp)

            # Read latest Deep Loop harmonic field in O(1) without ever blocking
            field = self.director.get_field_snapshot()
            chord = field.progression[(self._note_count // 2) % len(field.progression)] if field.progression else field.active_chord()
            tonality = self.preferred_tonality or field.tonality

            human_name, human_vex = spell_pitch(hp, tonality)
            if self._on_visual:
                self._on_visual(
                    {
                        "kind": "human_on",
                        "pitch": hp,
                        "velocity": hvel,
                        "note_name": human_name,
                        "vex_key": human_vex,
                        "ts": now,
                    }
                )

            planned_outputs: list[LayerNoteOutput] = []
            collision_detours = 0
            dissonance_slides = 0

            if self.layer_enabled:
                planned_outputs, collision_detours, dissonance_slides = self._build_polyphonic_layer(
                    hp=hp,
                    hvel=hvel,
                    beat_ms=beat_ms,
                    field=field,
                    chord_pcs=chord.chord_pcs,
                    bass_pitch=chord.bass_pitch,
                    root_pc=chord.root_pc,
                    suspension_degree=chord.suspension_degree or field.voice_allocation.suspension_pattern,
                    tonality=tonality,
                    now=now,
                    emit_immediately=emit_immediately,
                )

                # Dual-pedal choreography on chord transition
                damper_val = field.pedal.damper_target
                una_val = field.pedal.una_corda_target
                if hvel < 45 and una_val < 48:
                    una_val = 48
                if chord.symbol != self._last_chord_symbol and field.pedal.repedal_on_chord_change:
                    self._last_chord_symbol = chord.symbol
                    self.guard.send_pedal_cc(64, 0, ts=now, emit=emit_immediately)
                    self._schedule(46.0, "pedal_cc", cc=64, value=damper_val)
                else:
                    self.guard.send_pedal_cc(64, damper_val, ts=now, emit=emit_immediately)
                self.guard.send_pedal_cc(67, una_val, ts=now, emit=emit_immediately)

            self._prev_human_pitch = hp

            # Trigger Deep Loop update asynchronously (never waits)
            if self._note_count == 1 or self._note_count % 2 == 0 or rep_pass != field.repetition_pass:
                self.director.submit_observation(
                    recent_pitches=list(self._recent_pitches),
                    recent_velocities=list(self._recent_velocities),
                    recent_iois_ms=list(self._recent_iois_ms) or [ioi_ms],
                    repetition_pass=rep_pass,
                    note_count=self._note_count,
                    tonality_hint=self.preferred_tonality,
                )

            fast_ms = (time.perf_counter() - t_start) * 1000.0
            self._last_fast_latency_ms = round(fast_ms, 3)

            damper_now, una_now = self.guard.pedal_state()
            self._trace_seq += 1
            trace = TraceEvent(
                seq=self._trace_seq,
                timestamp_s=now,
                human_pitch=hp,
                human_name=human_name,
                human_velocity=hvel,
                ioi_ms=round(ioi_ms, 1),
                bpm_est=bpm_est,
                layer_enabled=self.layer_enabled,
                repetition_pass=rep_pass,
                tonality=tonality,
                active_chord_symbol=chord.symbol,
                active_chord_roman=chord.roman,
                fast_latency_ms=round(fast_ms, 3),
                midi_jitter_ms=round(self._last_midi_jitter_ms, 3),
                director_backend=field.source_backend,
                director_inference_ms=round(field.inference_ms, 2),
                director_tok_s=round(field.tokens_per_sec, 1),
                analysis_ja=field.analysis_ja,
                rejected_option_ja=field.rejected_option_ja,
                damper_cc64=damper_now,
                una_corda_cc67=una_now,
                polyphony_total=self.guard.total_polyphony(),
                ai_notes=[n.to_dict() for n in planned_outputs],
                collision_detours=collision_detours,
                dissonance_slides=dissonance_slides,
                echo_blocked_recent=self.guard.audit.echoes_suppressed,
            )

        if self._on_trace:
            self._on_trace(trace)
        return trace

    def _build_polyphonic_layer(
        self,
        hp: int,
        hvel: int,
        beat_ms: float,
        field: HarmonicField,
        chord_pcs: list[int],
        bass_pitch: int,
        root_pc: int,
        suspension_degree: str,
        tonality: str,
        now: float,
        emit_immediately: bool,
    ) -> tuple[list[LayerNoteOutput], int, int]:
        alloc = field.voice_allocation
        scale = self.density_scale
        outputs: list[LayerNoteOutput] = []
        collision_detours = 0
        dissonance_slides = 0

        # 1. Bass Anchor (MIDI 34..54): grounded foundation, strong beat or every 2nd note
        if (self._note_count % 2 == 1) or (alloc.bass_anchor_density * scale >= 0.78):
            raw_bass = bass_pitch
            if self._prev_human_pitch is not None and hp > self._prev_human_pitch and alloc.motion_mode == "contrary":
                # Gentle contrary anchor step when human leaps up
                raw_bass = max(34, bass_pitch - 0)
            safe_bass, diss_b = resolve_dissonance(raw_bass, hp, chord_pcs, 33, 54)
            det_bass, col_b = self.guard.detour_if_colliding(safe_bass, chord_pcs, 33, 54, now)
            if det_bass is not None:
                bvel = self.guard.clamp_velocity(hvel - 14)
                admitted, bvel, _ = self.guard.admit_ai_note_on(det_bass, bvel, ts=now, emit=emit_immediately)
                if admitted:
                    dur = min(2200.0, beat_ms * 1.8)
                    self._schedule(dur, "ai_note_off", pitch=det_bass, velocity=22)
                    bname, bvex = spell_pitch(det_bass, tonality)
                    if self._on_visual:
                        self._on_visual(
                            {
                                "kind": "ai_on",
                                "pitch": det_bass,
                                "velocity": bvel,
                                "role": "bass_anchor",
                                "note_name": bname,
                                "vex_key": bvex,
                                "ts": now,
                            }
                        )
                    outputs.append(
                        LayerNoteOutput(
                            pitch=det_bass,
                            velocity=bvel,
                            role="bass_anchor",
                            delay_ms=0.0,
                            duration_ms=round(dur, 1),
                            note_name=bname,
                            vex_key=bvex,
                            clef="bass",
                            collision_detoured=col_b,
                            dissonance_adjusted=diss_b,
                        )
                    )
                    collision_detours += int(col_b)
                    dissonance_slides += int(diss_b)

        # 2. Inner Harmony / Arpeggio (MIDI 46..65): avoid low muddy 3rds below E3 (52)
        if alloc.inner_arpeggio_density * scale >= 0.42:
            fifth_pc = (root_pc + 7) % 12
            third_pc = chord_pcs[1] if len(chord_pcs) > 1 else fifth_pc
            inner_target_pc = third_pc if (self._note_count % 2 == 0) else fifth_pc
            inner_p = 48 + inner_target_pc
            if inner_p < 52 and inner_target_pc == third_pc:
                inner_p += 12  # Open-position cushion above E3
            while abs(inner_p - hp) <= 2 and inner_p >= 48:
                inner_p -= 12
            safe_in, diss_i = resolve_dissonance(inner_p, hp, chord_pcs, 45, 67)
            det_in, col_i = self.guard.detour_if_colliding(safe_in, chord_pcs, 45, 67, now)
            if det_in is not None:
                ivel = self.guard.clamp_velocity(hvel - 20)
                delay_i = 16.0
                dur_i = min(1400.0, beat_ms * 1.1)
                self._schedule(delay_i, "ai_note_on", pitch=det_in, velocity=ivel, role="inner_harmony")
                self._schedule(delay_i + dur_i, "ai_note_off", pitch=det_in, velocity=20)
                iname, ivex = spell_pitch(det_in, tonality)
                outputs.append(
                    LayerNoteOutput(
                        pitch=det_in,
                        velocity=ivel,
                        role="inner_harmony",
                        delay_ms=delay_i,
                        duration_ms=round(dur_i, 1),
                        note_name=iname,
                        vex_key=ivex,
                        clef="bass" if det_in < 60 else "treble",
                        collision_detoured=col_i,
                        dissonance_adjusted=diss_i,
                    )
                )
                collision_detours += int(col_i)
                dissonance_slides += int(diss_i)

        # 3. Counterpoint Obligato with 4-3 / 9-8 / 7-6 Suspension & Stepwise Resolution
        if alloc.counterpoint_obligato_density * scale >= 0.45:
            # Choose register away from human melody: above if human < C4, below/contrary if human >= C4
            if hp >= 62:
                cp_target = 60 + chord_pcs[min(1, len(chord_pcs) - 1)]
                if cp_target >= hp - 2:
                    cp_target -= 12
                cp_min, cp_max = 48, 74
            else:
                cp_target = 72 + chord_pcs[min(2, len(chord_pcs) - 1)]
                cp_min, cp_max = 62, 81

            # Prepare suspension on pass >= 2 every 3rd note
            susp_target: int | None = None
            susp_resolve_ms = 0.0
            allow_susp = False
            if suspension_degree in ("4-3", "9-8", "7-6") and (self._note_count % 3 == 1):
                if suspension_degree == "4-3":
                    susp_base = cp_target + 1
                    res_target = cp_target
                elif suspension_degree == "9-8":
                    susp_base = cp_target + 2
                    res_target = cp_target
                else:
                    susp_base = cp_target + 2
                    res_target = cp_target
                cp_target = susp_base
                susp_target = res_target
                susp_resolve_ms = round(beat_ms * 0.48, 1)
                allow_susp = True

            safe_cp, diss_c = resolve_dissonance(
                cp_target, hp, chord_pcs, cp_min, cp_max, allow_prepared_suspension=allow_susp
            )
            det_cp, col_c = self.guard.detour_if_colliding(safe_cp, chord_pcs, cp_min, cp_max, now)
            if det_cp is not None:
                cvel = self.guard.clamp_velocity(hvel - 16)
                delay_c = 24.0
                dur_c = min(1300.0, beat_ms * 1.05)
                self._schedule(delay_c, "ai_note_on", pitch=det_cp, velocity=cvel, role="counterpoint_obligato")
                if susp_target is not None and not col_c and not diss_c:
                    res_p, _ = self.guard.detour_if_colliding(susp_target, chord_pcs, cp_min, cp_max, now)
                    if res_p is not None and res_p != det_cp:
                        self._schedule(delay_c + susp_resolve_ms - 10.0, "ai_note_off", pitch=det_cp, velocity=18)
                        self._schedule(delay_c + susp_resolve_ms, "ai_note_on", pitch=res_p, velocity=max(20, cvel - 4), role="counterpoint_obligato")
                        self._schedule(delay_c + dur_c + 120.0, "ai_note_off", pitch=res_p, velocity=18)
                        susp_target = res_p
                    else:
                        susp_target = None
                        self._schedule(delay_c + dur_c, "ai_note_off", pitch=det_cp, velocity=18)
                else:
                    susp_target = None
                    self._schedule(delay_c + dur_c, "ai_note_off", pitch=det_cp, velocity=18)

                self._last_counterpoint_pitch = det_cp
                cname, cvex = spell_pitch(det_cp, tonality)
                outputs.append(
                    LayerNoteOutput(
                        pitch=det_cp,
                        velocity=cvel,
                        role="counterpoint_obligato",
                        delay_ms=delay_c,
                        duration_ms=round(dur_c, 1),
                        note_name=cname,
                        vex_key=cvex,
                        clef="treble" if det_cp >= 60 else "bass",
                        collision_detoured=col_c,
                        dissonance_adjusted=diss_c,
                        suspension_target_pitch=susp_target,
                        suspension_resolve_ms=susp_resolve_ms if susp_target else 0.0,
                    )
                )
                collision_detours += int(col_c)
                dissonance_slides += int(diss_c)

        # 4. Upper Resonance (MIDI 72..86): airy color voice on higher density / pass >= 2
        if alloc.upper_resonance_density * scale >= 0.55 and (self._note_count % 2 == 0):
            top_pc = chord_pcs[-1]
            upper_p = 72 + top_pc
            if upper_p <= hp + 5:
                upper_p += 12
            safe_up, diss_u = resolve_dissonance(upper_p, hp, chord_pcs, 70, 88)
            det_up, col_u = self.guard.detour_if_colliding(safe_up, chord_pcs, 70, 88, now)
            if det_up is not None:
                uvel = self.guard.clamp_velocity(min(68, hvel - 22))
                delay_u = 34.0
                dur_u = min(1500.0, beat_ms * 1.2)
                self._schedule(delay_u, "ai_note_on", pitch=det_up, velocity=uvel, role="upper_resonance")
                self._schedule(delay_u + dur_u, "ai_note_off", pitch=det_up, velocity=18)
                uname, uvex = spell_pitch(det_up, tonality)
                outputs.append(
                    LayerNoteOutput(
                        pitch=det_up,
                        velocity=uvel,
                        role="upper_resonance",
                        delay_ms=delay_u,
                        duration_ms=round(dur_u, 1),
                        note_name=uname,
                        vex_key=uvex,
                        clef="treble",
                        collision_detoured=col_u,
                        dissonance_adjusted=diss_u,
                    )
                )
                collision_detours += int(col_u)
                dissonance_slides += int(diss_u)

        return outputs, collision_detours, dissonance_slides

    def _scheduler_loop(self) -> None:
        while not self._stop_event.is_set():
            now = time.monotonic()
            due_actions: list[_ScheduledAction] = []
            with self._lock:
                while self._sched_heap and self._sched_heap[0].due_ts <= now:
                    due_actions.append(heapq.heappop(self._sched_heap))

                # Idle breath settling: if human stops playing for >2.6s, settle smoothly
                if (
                    not self._settled_idle
                    and self._last_human_ts is not None
                    and (now - self._last_human_ts) > (2.6 / max(0.5, self.breath_sensitivity))
                ):
                    self._settled_idle = True
                    for p in self.guard.active_ai_pitches():
                        self.guard.release_ai_note(p, release_velocity=20, ts=now)
                        if self._on_visual:
                            self._on_visual({"kind": "ai_off", "pitch": p, "ts": now})
                    self.guard.send_pedal_cc(64, 0, ts=now)
                    self.guard.send_pedal_cc(67, 0, ts=now)

            for act in due_actions:
                jitter_ms = max(0.0, (now - act.due_ts) * 1000.0)
                self._last_midi_jitter_ms = round(jitter_ms, 3)
                if act.kind == "ai_note_on":
                    admitted, vel, _ = self.guard.admit_ai_note_on(act.pitch, act.velocity, ts=now, emit=True)
                    if admitted and self._on_visual:
                        field = self.director.get_field_snapshot()
                        name, vex = spell_pitch(act.pitch, self.preferred_tonality or field.tonality)
                        self._on_visual(
                            {
                                "kind": "ai_on",
                                "pitch": act.pitch,
                                "velocity": vel,
                                "role": act.role,
                                "note_name": name,
                                "vex_key": vex,
                                "ts": now,
                            }
                        )
                elif act.kind == "ai_note_off":
                    if self.guard.release_ai_note(act.pitch, release_velocity=act.velocity, ts=now, emit=True):
                        if self._on_visual:
                            self._on_visual({"kind": "ai_off", "pitch": act.pitch, "ts": now})
                elif act.kind == "pedal_cc":
                    self.guard.send_pedal_cc(act.cc, act.value, ts=now, emit=True)

            self.guard.sweep_ttl(ts=now, emit=True)
            time.sleep(0.008)

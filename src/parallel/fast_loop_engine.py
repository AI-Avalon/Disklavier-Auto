"""
Fast Loop: Ultra-Low-Latency Simultaneous Polyphony Layering Engine (`src/parallel/fast_loop_engine.py`).

Runs independently on a high-priority CPU thread (< 15ms response budget) without
ever waiting for LLM / network I/O:
1. Extracts pure human monophonic melody via `EchoSuppressionLedger` (100% self-echo removal).
2. Tracks live rubato tempo, beat phase, and velocity envelope via `RubatoPulseEstimator`.
3. Immediately layers Bass Anchor, Inner Harmony / Open Arpeggio, Contrary Obligato, and
   Dual Pedals (CC#64 + CC#67) on every human onset according to the latest `HarmonicField`.
4. Runs continuous rubato-synchronized texture & contrary counterpoint between notes,
   enforcing zero finger collision (+/-2 semitones) and zero minor-2nd clashes via `KeyCollisionGuard`.
5. Lands gracefully with suspension resolution & soft Una Corda resonance when the human stops.
"""

from __future__ import annotations

from collections import deque
import queue
import threading
import time
from typing import Any, Callable, Deque, Dict, List, Optional

from src.parallel.harmonic_field import HarmonicField, build_pitch_gravity_map
from src.parallel.key_collision_guard import KeyCollisionGuard
from src.stage.layer1_perception import EchoSuppressionLedger, midi_to_note_name
from src.stage.layer5_disklavier_output import DisklavierStageOutputLayer


class RubatoPulseEstimator:
    """Estimates instantaneous tempo (BPM), rubato stretch, and phrase phrasing from IOIs."""

    def __init__(self) -> None:
        self._note_times: Deque[float] = deque(maxlen=16)
        self._velocities: Deque[int] = deque(maxlen=16)
        self._pitches: Deque[int] = deque(maxlen=16)
        self.bpm: float = 76.0
        self.beat_duration_s: float = 60.0 / 76.0
        self.rubato_ratio: float = 1.0
        self.avg_velocity: float = 72.0
        self.last_onset_ts: float = 0.0
        self.note_count: int = 0

    def push_note(self, pitch: int, velocity: int, ts: float) -> None:
        self._note_times.append(ts)
        self._velocities.append(int(velocity))
        self._pitches.append(int(pitch))
        self.last_onset_ts = ts
        self.note_count += 1
        self.avg_velocity = sum(self._velocities) / len(self._velocities)

        if len(self._note_times) >= 2:
            iois = [
                self._note_times[i] - self._note_times[i - 1]
                for i in range(1, len(self._note_times))
                if 0.08 <= (self._note_times[i] - self._note_times[i - 1]) <= 2.2
            ]
            if iois:
                recent = iois[-1]
                baseline = sum(iois[:-1]) / len(iois[:-1]) if len(iois) > 1 else recent
                raw_beat = max(0.28, min(1.35, recent * (2.0 if recent < 0.34 else 1.0)))
                self.beat_duration_s = round(0.65 * self.beat_duration_s + 0.35 * raw_beat, 4)
                self.bpm = round(max(44.0, min(144.0, 60.0 / self.beat_duration_s)), 1)
                self.rubato_ratio = round(max(0.65, min(1.55, recent / max(0.08, baseline))), 3)

    def reset(self) -> None:
        self._note_times.clear()
        self._velocities.clear()
        self._pitches.clear()
        self.bpm = 76.0
        self.beat_duration_s = 60.0 / 76.0
        self.rubato_ratio = 1.0
        self.avg_velocity = 72.0
        self.last_onset_ts = 0.0
        self.note_count = 0


class FastLoopLayeringEngine:
    """
    Real-time simultaneous polyphony layering engine (< 15ms latency).
    """

    def __init__(
        self,
        output_layer: Optional[DisklavierStageOutputLayer] = None,
        echo_ledger: Optional[EchoSuppressionLedger] = None,
        collision_guard: Optional[KeyCollisionGuard] = None,
        on_human_note_cb: Optional[Callable[[Dict[str, Any], List[Dict[str, Any]]], None]] = None,
        on_ai_events_cb: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        start_worker: bool = True,
    ) -> None:
        self.output_layer = output_layer
        self.echo_ledger = echo_ledger or EchoSuppressionLedger(min_lag_s=0.0, max_lag_s=0.280)
        self.collision_guard = collision_guard or KeyCollisionGuard(margin_semitones=2)
        self._on_human_note_cb = on_human_note_cb
        self._on_ai_events_cb = on_ai_events_cb

        # Atomic reference replaced by Deep Loop without locking Fast Loop reads
        self._harmonic_field: HarmonicField = HarmonicField.create_default()
        self.rubato = RubatoPulseEstimator()

        self._state_lock = threading.Lock()
        self.phase: str = "idle_waiting"  # idle_waiting | layering | running_texture | graceful_landing
        self.human_melody_history: Deque[Dict[str, Any]] = deque(maxlen=64)
        self.ai_layered_history: Deque[Dict[str, Any]] = deque(maxlen=128)
        self.last_latency_ms: float = 0.0
        self.max_latency_ms: float = 0.0
        self.total_human_notes: int = 0
        self.total_ai_notes_layered: int = 0
        self.graceful_landings_count: int = 0

        self._last_bass_ts: float = 0.0
        self._last_bass_pitch: int = 38
        self._last_obligato_pitch: int = 76
        self._last_texture_step_ts: float = 0.0
        self._texture_step_idx: int = 0
        self._graceful_landed: bool = True
        self._session_t0: float = time.perf_counter()
        self._human_pedal_cc64: int = 0

        self._midi_queue: queue.Queue[Dict[str, Any]] = queue.Queue(maxsize=512)
        self._running: bool = True
        self._worker: Optional[threading.Thread] = None
        if start_worker:
            self._worker = threading.Thread(
                target=self._fast_loop_worker,
                name="FastLoopLayeringThread",
                daemon=True,
            )
            self._worker.start()

    def get_harmonic_field(self) -> HarmonicField:
        return self._harmonic_field

    def update_harmonic_field(self, field: HarmonicField) -> None:
        if not field.pitch_gravity_map:
            field = field.model_copy(
                update={
                    "pitch_gravity_map": build_pitch_gravity_map(
                        field.current_chord, field.tonal_center, field.evolution_stage
                    )
                }
            )
        self._harmonic_field = field

    def push_midi_event_async(self, event: Dict[str, Any]) -> None:
        try:
            self._midi_queue.put_nowait(event)
        except queue.Full:
            try:
                _ = self._midi_queue.get_nowait()
                self._midi_queue.put_nowait(event)
            except Exception:
                pass

    def _dispatch_note(
        self,
        pitch: int,
        velocity: int,
        duration_s: float,
        role: str,
        hand: str,
        now: float,
        delay_s: float = 0.0,
    ) -> Dict[str, Any]:
        p = max(21, min(108, int(pitch)))
        v = max(18, min(112, int(velocity)))
        dur = max(0.04, min(4.0, float(duration_s)))
        ev = {
            "pitch": p,
            "note_name": midi_to_note_name(p),
            "velocity": v,
            "duration_s": round(dur, 3),
            "onset_s": round(max(0.0, (now - self._session_t0) + delay_s), 4),
            "ts": now + delay_s,
            "role": role,
            "hand": hand,
            "source": "ai_parallel",
        }
        if self.output_layer is not None:
            if delay_s <= 0.002:
                self.output_layer.send_note_on_immediate(p, v, duration_s=dur, now=now)
            else:
                self.output_layer.schedule_phrase(
                    [{"pitch": p, "velocity": v, "onset_s": delay_s, "duration_s": dur}],
                    base_sound_ts=now,
                    use_vdl_lookahead=False,
                )
        else:
            # Register in echo ledger even when output_layer is detached (unit tests)
            self.echo_ledger.register_sent_note(p, now + delay_s)

        with self._state_lock:
            self.ai_layered_history.append(ev)
            self.total_ai_notes_layered += 1
        return ev

    def _dispatch_pedal(self, control: int, value: int, now: float) -> Dict[str, Any]:
        val = max(0, min(127, int(value)))
        if self.output_layer is not None:
            if control == 64:
                self.output_layer.send_pedal_cc64(val, now=now)
            elif control == 67:
                self.output_layer.send_pedal_cc67(val, now=now)
        return {
            "pitch": 0,
            "control": control,
            "value": val,
            "onset_s": round(max(0.0, now - self._session_t0), 4),
            "ts": now,
            "role": "pedal",
        }

    def on_midi_in_note_on(
        self,
        pitch: int,
        velocity: int,
        ts: Optional[float] = None,
        duration_s: float = 0.45,
        from_browser: bool = False,
    ) -> Dict[str, Any]:
        """
        Ultra-low-latency (< 15ms) simultaneous layering handler for each incoming human note.
        Never blocks on LLM or network calls.
        """
        t0 = time.perf_counter()
        now = float(ts) if ts is not None else t0
        p = max(21, min(108, int(pitch)))
        vel = max(1, min(127, int(velocity)))

        if not from_browser:
            accepted = self.echo_ledger.filter_incoming_note(p, vel, recv_ts=now)
            if accepted is None:
                return {
                    "accepted": False,
                    "echo_suppressed": True,
                    "ai_events": [],
                    "latency_ms": round((time.perf_counter() - t0) * 1000.0, 3),
                }
        else:
            self.echo_ledger.human_accepted_count += 1

        # 1. Register human finger occupation zone BEFORE generating any AI notes
        self.collision_guard.register_human_note_on(p, duration_s=duration_s, now=now)
        self.rubato.push_note(p, vel, now)

        human_ev = {
            "pitch": p,
            "note_name": midi_to_note_name(p),
            "velocity": vel,
            "duration_s": round(float(duration_s), 3),
            "onset_s": round(max(0.0, now - self._session_t0), 4),
            "ts": now,
            "hand": "rh" if p >= 60 else "lh",
            "role": "human_melody",
            "source": "browser" if from_browser else "disklavier_midi",
        }
        with self._state_lock:
            self.human_melody_history.append(human_ev)
            self.total_human_notes += 1
            self.phase = "layering"
            self._graceful_landed = False
            recent_human_snapshot = list(self.human_melody_history)[-16:]

        # 2. Lock-free read of latest HarmonicField
        field = self._harmonic_field
        gravity = field.pitch_gravity_map or build_pitch_gravity_map(
            field.current_chord, field.tonal_center, field.evolution_stage
        )
        g_entry = gravity.get(p % 12) or {"bass_pcs": [2], "inner_pcs": [9, 5], "obligato_pcs": [4, 7]}
        bass_pcs = g_entry["bass_pcs"]
        inner_pcs = g_entry["inner_pcs"]
        obligato_pcs = g_entry["obligato_pcs"]

        lp = field.layer_plan
        pp = field.pedal_policy
        beat_s = self.rubato.beat_duration_s
        note_idx = self.rubato.note_count
        ai_events: List[Dict[str, Any]] = []
        active_h = self.collision_guard.get_active_human_pitches(now=now)
        if p not in active_h:
            active_h = sorted({*active_h, p})

        # 3. [Bass Anchor]: breathe naturally on phrase start, strong beats, or harmonic shift
        should_play_bass = (
            lp.bass_anchor_density >= 0.25
            and (
                note_idx == 1
                or (now - self._last_bass_ts) >= max(0.32, beat_s * (1.2 - 0.55 * lp.bass_anchor_density))
                or note_idx % 2 == 1
            )
        )
        if should_play_bass:
            b_pc = bass_pcs[0]
            raw_bass = 36 + ((b_pc - 36) % 12)
            if raw_bass < 28:
                raw_bass += 12
            if raw_bass > 48:
                raw_bass -= 12
            safe_bass = self.collision_guard.resolve_safe_pitch(
                raw_bass,
                human_pitches=active_h,
                allowed_pcs=bass_pcs,
                role="bass",
                lo=26,
                hi=52,
                now=now,
            )
            if safe_bass is not None:
                b_vel = max(24, min(88, int(round(vel * 0.76))))
                ai_events.append(
                    self._dispatch_note(
                        safe_bass,
                        b_vel,
                        duration_s=min(1.6, beat_s * 1.45),
                        role="bass_anchor",
                        hand="lh",
                        now=now,
                        delay_s=0.0,
                    )
                )
                self._last_bass_ts = now
                self._last_bass_pitch = safe_bass

                # Stage 1+ transparent open 5th above bass when inner density is low or bass anchor is strong
                if lp.voicing_spread == "open_5th_10th" or lp.inner_harmony_density >= 0.35:
                    fifth_above = safe_bass + 7
                    safe_fifth = self.collision_guard.resolve_safe_pitch(
                        fifth_above,
                        human_pitches=active_h,
                        allowed_pcs=inner_pcs or bass_pcs,
                        role="inner",
                        lo=36,
                        hi=62,
                        now=now,
                    )
                    if safe_fifth is not None and safe_fifth != safe_bass:
                        ai_events.append(
                            self._dispatch_note(
                                safe_fifth,
                                max(22, b_vel - 8),
                                duration_s=min(1.3, beat_s * 1.15),
                                role="bass_fifth",
                                hand="lh",
                                now=now,
                                delay_s=0.012,
                            )
                        )

        # 4. [Inner Arpeggio & Harmony]: open 3rd/6th/9th voicing avoiding finger zone
        if lp.inner_harmony_density >= 0.20 and (note_idx == 1 or lp.inner_harmony_density >= 0.48 or note_idx % 2 == 0):
            target_inner_pc = inner_pcs[note_idx % len(inner_pcs)]
            base_inner = 48 + ((target_inner_pc - 48) % 12)
            if abs(base_inner - p) < 4:
                base_inner = base_inner - 12 if base_inner - 12 >= 44 else base_inner + 12
            safe_inner = self.collision_guard.resolve_safe_pitch(
                base_inner,
                human_pitches=active_h,
                allowed_pcs=inner_pcs,
                role="inner",
                lo=44,
                hi=70,
                now=now,
            )
            if safe_inner is not None:
                i_vel = max(22, min(78, int(round(vel * 0.65))))
                ai_events.append(
                    self._dispatch_note(
                        safe_inner,
                        i_vel,
                        duration_s=min(1.1, beat_s * 0.95),
                        role="inner_harmony",
                        hand="lh",
                        now=now,
                        delay_s=0.014,
                    )
                )

        # 5. [Counterpoint Obligato / Upper Resonance Harmonics]: contrary motion against melody
        if lp.counterpoint_obligato_density >= 0.28 or lp.upper_resonance_density >= 0.35:
            prev_p = self.rubato._pitches[-2] if len(self.rubato._pitches) >= 2 else p
            melody_dir = p - prev_p
            # Contrary motion: if melody rises, obligato steps gently down (and vice-versa)
            step_dir = -3 if melody_dir > 0 else (3 if melody_dir < 0 else 4)
            ob_pc = obligato_pcs[note_idx % len(obligato_pcs)]
            raw_ob = self._last_obligato_pitch + step_dir
            raw_ob = raw_ob - ((raw_ob - ob_pc) % 12)
            if raw_ob < max(64, p + 4):
                raw_ob = max(67, p + 7)
            if raw_ob > 92:
                raw_ob -= 12
            safe_ob = self.collision_guard.resolve_safe_pitch(
                raw_ob,
                human_pitches=active_h,
                allowed_pcs=obligato_pcs,
                role="obligato",
                lo=62,
                hi=94,
                now=now,
            )
            if safe_ob is not None:
                o_vel = max(22, min(80, int(round(vel * 0.68))))
                ai_events.append(
                    self._dispatch_note(
                        safe_ob,
                        o_vel,
                        duration_s=min(1.1, beat_s * 0.90),
                        role="counterpoint_obligato",
                        hand="rh",
                        now=now,
                        delay_s=0.018,
                    )
                )
                self._last_obligato_pitch = safe_ob

        # 6. Dynamic Dual Pedals (CC#64 Damper + CC#67 Una Corda)
        una_val = pp.una_corda_cc67_depth
        if vel < 58:
            una_val = max(una_val, 82)
        elif vel > 88 and field.evolution_stage == "stage3_contrapuntal_climax":
            una_val = min(una_val, 18)
        ai_events.append(self._dispatch_pedal(67, una_val, now=now))

        damper_val = pp.damper_cc64_depth
        if note_idx % 4 == 1 and pp.repedal_on_chord_change:
            # Clean harmonic change repedal: brief dip then bloom
            ai_events.append(self._dispatch_pedal(64, 18, now=now))
            ai_events.append(self._dispatch_pedal(64, damper_val, now=now + 0.045))
        else:
            ai_events.append(self._dispatch_pedal(64, damper_val, now=now))

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)
        with self._state_lock:
            self.last_latency_ms = elapsed_ms
            if elapsed_ms > self.max_latency_ms:
                self.max_latency_ms = elapsed_ms

        if self._on_ai_events_cb is not None:
            try:
                self._on_ai_events_cb(ai_events)
            except Exception:
                pass

        # Notify Deep Loop asynchronously (never blocks Fast Loop)
        if self._on_human_note_cb is not None:
            try:
                self._on_human_note_cb(human_ev, recent_human_snapshot)
            except Exception:
                pass

        return {
            "accepted": True,
            "echo_suppressed": False,
            "human_note": human_ev,
            "ai_events": ai_events,
            "latency_ms": elapsed_ms,
            "occupied_zone": sorted(self.collision_guard.get_occupied_zone(now=now)),
            "harmonic_field": field.model_dump(exclude={"pitch_gravity_map"}),
        }

    def on_midi_in_note_off(self, pitch: int, ts: Optional[float] = None) -> None:
        now = float(ts) if ts is not None else time.perf_counter()
        self.collision_guard.register_human_note_off(pitch, now=now)

    def on_midi_in_cc(self, control: int, value: int, ts: Optional[float] = None) -> None:
        if int(control) == 64:
            self._human_pedal_cc64 = int(value)

    def step_running_counterpoint(self, now: Optional[float] = None) -> List[Dict[str, Any]]:
        """
        Weaves continuous rubato-synchronized inner arpeggios and contrary counterpoint
        between human melody notes, and lands gracefully when the human stops playing.
        """
        ts = float(now) if now is not None else time.perf_counter()
        if self.rubato.last_onset_ts <= 0.0:
            return []

        silence_s = ts - self.rubato.last_onset_ts
        beat_s = self.rubato.beat_duration_s
        sub_period = max(0.16, min(0.48, beat_s * 0.5))

        # Natural graceful cadence landing when the human pauses >= 1.35s
        if silence_s >= 1.35:
            if not self._graceful_landed:
                return self._trigger_graceful_landing(ts)
            return []

        if silence_s < 0.18 or (ts - self._last_texture_step_ts) < sub_period:
            return []

        self._last_texture_step_ts = ts
        self._texture_step_idx += 1
        field = self._harmonic_field
        lp = field.layer_plan
        if lp.inner_harmony_density < 0.18 and lp.counterpoint_obligato_density < 0.18:
            return []

        active_h = self.collision_guard.get_active_human_pitches(now=ts)
        with self._state_lock:
            last_h = self.human_melody_history[-1]["pitch"] if self.human_melody_history else 62
            self.phase = "running_texture"

        ref_p = active_h[-1] if active_h else last_h
        gravity = field.pitch_gravity_map or build_pitch_gravity_map(
            field.current_chord, field.tonal_center, field.evolution_stage
        )
        g_entry = gravity.get(ref_p % 12) or {"bass_pcs": [2], "inner_pcs": [9, 5], "obligato_pcs": [4, 7]}

        emitted: List[Dict[str, Any]] = []
        # Alternating open arpeggio / inner voice wave synchronized to rubato beat
        inner_pcs = g_entry["inner_pcs"]
        arp_pc = inner_pcs[self._texture_step_idx % len(inner_pcs)]
        cand_inner = 48 + ((arp_pc - 48) % 12) + (12 if (self._texture_step_idx % 2 == 1) else 0)
        safe_inner = self.collision_guard.resolve_safe_pitch(
            cand_inner,
            human_pitches=active_h or [ref_p],
            allowed_pcs=inner_pcs,
            role="inner",
            lo=40,
            hi=72,
            now=ts,
        )
        if safe_inner is not None:
            vel = max(24, min(72, int(round(self.rubato.avg_velocity * 0.58))))
            emitted.append(
                self._dispatch_note(
                    safe_inner,
                    vel,
                    duration_s=sub_period * 1.15,
                    role="running_arpeggio",
                    hand="lh",
                    now=ts,
                )
            )

        if lp.counterpoint_obligato_density >= 0.40 and self._texture_step_idx % 2 == 0:
            ob_pcs = g_entry["obligato_pcs"]
            ob_pc = ob_pcs[self._texture_step_idx % len(ob_pcs)]
            cand_ob = max(66, ref_p + 7)
            cand_ob = cand_ob - ((cand_ob - ob_pc) % 12)
            safe_ob = self.collision_guard.resolve_safe_pitch(
                cand_ob,
                human_pitches=active_h or [ref_p],
                allowed_pcs=ob_pcs,
                role="obligato",
                lo=64,
                hi=92,
                now=ts,
            )
            if safe_ob is not None:
                emitted.append(
                    self._dispatch_note(
                        safe_ob,
                        max(24, min(70, int(round(self.rubato.avg_velocity * 0.60)))),
                        duration_s=sub_period * 1.2,
                        role="running_obligato",
                        hand="rh",
                        now=ts,
                        delay_s=0.015,
                    )
                )

        if emitted and self._on_ai_events_cb is not None:
            try:
                self._on_ai_events_cb(emitted)
            except Exception:
                pass
        return emitted

    def _trigger_graceful_landing(self, now: float) -> List[Dict[str, Any]]:
        """Resolves lingering harmonic tensions into a soft, resonant 1-2 beat cadence."""
        self._graceful_landed = True
        with self._state_lock:
            self.phase = "graceful_landing"
            self.graceful_landings_count += 1
            last_h = self.human_melody_history[-1]["pitch"] if self.human_melody_history else 62

        field = self._harmonic_field
        gravity = field.pitch_gravity_map or build_pitch_gravity_map(
            field.current_chord, field.tonal_center, field.evolution_stage
        )
        g_entry = gravity.get(last_h % 12) or {"bass_pcs": [2], "inner_pcs": [9, 5], "obligato_pcs": [4, 7]}
        active_h = self.collision_guard.get_active_human_pitches(now=now)

        landing_events: List[Dict[str, Any]] = []
        # Soft Una Corda veil + gentle resolution chord (3rd/5th/root)
        landing_events.append(self._dispatch_pedal(67, 94, now=now))
        landing_events.append(self._dispatch_pedal(64, 68, now=now))

        res_bass = self.collision_guard.resolve_safe_pitch(
            36 + (g_entry["bass_pcs"][0] % 12),
            human_pitches=active_h or [last_h],
            allowed_pcs=g_entry["bass_pcs"],
            role="bass",
            lo=28,
            hi=48,
            now=now,
        )
        if res_bass is not None:
            landing_events.append(
                self._dispatch_note(
                    res_bass, 38, duration_s=1.25, role="cadence_landing", hand="lh", now=now
                )
            )
        res_inner = self.collision_guard.resolve_safe_pitch(
            52 + (g_entry["inner_pcs"][0] % 12),
            human_pitches=active_h or [last_h],
            allowed_pcs=g_entry["inner_pcs"],
            role="inner",
            lo=48,
            hi=68,
            now=now,
        )
        if res_inner is not None:
            landing_events.append(
                self._dispatch_note(
                    res_inner, 34, duration_s=1.15, role="cadence_landing", hand="lh", now=now, delay_s=0.025
                )
            )

        if self._on_ai_events_cb is not None:
            try:
                self._on_ai_events_cb(landing_events)
            except Exception:
                pass
        return landing_events

    def _fast_loop_worker(self) -> None:
        while self._running:
            processed = False
            for _ in range(32):
                try:
                    ev = self._midi_queue.get_nowait()
                except queue.Empty:
                    break
                processed = True
                etype = str(ev.get("type") or "note_on")
                ts = float(ev.get("ts") or time.perf_counter())
                if etype == "note_on" and int(ev.get("velocity", 0)) > 0:
                    self.on_midi_in_note_on(
                        pitch=int(ev.get("pitch", ev.get("note", 60))),
                        velocity=int(ev.get("velocity", 72)),
                        ts=ts,
                        duration_s=float(ev.get("duration_s", 0.45)),
                        from_browser=bool(ev.get("from_browser", False)),
                    )
                elif etype == "note_off" or (etype == "note_on" and int(ev.get("velocity", 0)) == 0):
                    self.on_midi_in_note_off(int(ev.get("pitch", ev.get("note", 60))), ts=ts)
                elif etype == "control_change":
                    self.on_midi_in_cc(int(ev.get("control", 0)), int(ev.get("value", 0)), ts=ts)

            self.step_running_counterpoint()
            time.sleep(0.005 if processed else 0.012)

    def reset(self) -> None:
        with self._state_lock:
            self.human_melody_history.clear()
            self.ai_layered_history.clear()
            self.phase = "idle_waiting"
            self.last_latency_ms = 0.0
            self.max_latency_ms = 0.0
            self.total_human_notes = 0
            self.total_ai_notes_layered = 0
            self.graceful_landings_count = 0
            self._last_bass_ts = 0.0
            self._last_texture_step_ts = 0.0
            self._texture_step_idx = 0
            self._graceful_landed = True
            self._session_t0 = time.perf_counter()
        self.rubato.reset()
        self.collision_guard.clear()
        self._harmonic_field = HarmonicField.create_default()

    def get_snapshot(self) -> Dict[str, Any]:
        now = time.perf_counter()
        guard_stats = self.collision_guard.get_stats(now=now)
        field = self._harmonic_field
        with self._state_lock:
            return {
                "phase": self.phase,
                "bpm": self.rubato.bpm,
                "rubato_ratio": self.rubato.rubato_ratio,
                "avg_velocity": round(self.rubato.avg_velocity, 1),
                "fast_latency_ms": self.last_latency_ms,
                "fast_max_latency_ms": self.max_latency_ms,
                "total_human_notes": self.total_human_notes,
                "total_ai_notes_layered": self.total_ai_notes_layered,
                "graceful_landings_count": self.graceful_landings_count,
                "echo_suppressed_count": self.echo_ledger.suppressed_count,
                "human_accepted_count": self.echo_ledger.human_accepted_count,
                "occupied_zone_pitches": guard_stats["occupied_zone_pitches"],
                "active_human_pitches": guard_stats["active_human_pitches"],
                "collisions_avoided": guard_stats["finger_collisions_avoided"],
                "semitone_clashes_slid": guard_stats["semitone_clashes_slid"],
                "human_melody_notes": list(self.human_melody_history)[-24:],
                "ai_layered_notes": list(self.ai_layered_history)[-48:],
                "harmonic_field": field.model_dump(exclude={"pitch_gravity_map"}),
            }

    def close(self) -> None:
        self._running = False
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=0.5)

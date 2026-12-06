"""5-stage Grand Arc composer, breath-gap obligato counterpoint, dual-pedal curves, and Fast Loop orchestrator."""
from __future__ import annotations

import time
from dataclasses import dataclass, field

from strata.diction_guard import sanitize_diction
from strata.disklavier_guard import DisklavierGuard, MidiNoteCmd, PedalCmd
from strata.melody_tracker import (
    FLAT_KEY_PCS,
    PC_NAMES_FLAT,
    PC_NAMES_SHARP,
    MelodyAnalysis,
    MelodyTracker,
    pitch_to_vex_key,
)
from strata.voicing_engine import VoicedNote, VoicingEngine

STAGE_NAMES: dict[int, str] = {
    1: "Stage 1: 静謐な導入",
    2: "Stage 2: 伴奏のうねり",
    3: "Stage 3: 反応と対話",
    4: "Stage 4: 壮大なクライマックス",
    5: "Stage 5: 余韻と美しい終止",
}


@dataclass(slots=True)
class DirectorDirective:
    """Asynchronous Deep Loop harmonic and architectural guidance from RTX 3070 or Mac Local Director."""

    source: str = "mac_local"  # tailscale_rtx | cloudflare_rtx | mac_local
    reharmonize_mode: str = "diatonic"  # diatonic | modal_interchange | pedal_point | cadential_resolve
    chord_symbol_override: str | None = None
    chord_root_pc: int | None = None
    chord_pcs: tuple[int, ...] | None = None
    chord_quality: str | None = None
    preferred_bass_pc: int | None = None
    pedal_point_pc: int | None = None
    target_stage_hint: int | None = None
    obligato_density: float = 1.0
    rationale_ja: str = "単旋律の調性と拍節に合わせて、低音バスと開離ボイシングを構成する。"
    rtt_ms: float = 0.0
    updated_ts: float = 0.0


@dataclass(slots=True)
class FastLoopFrame:
    """Single real-time frame produced in <15ms for Disklavier output, UI HUD, and simulation telemetry."""

    ts: float
    fast_latency_ms: float
    stage: int
    stage_label: str
    arc_energy: float
    human_pitch: int
    human_velocity: int
    human_duration_s: float
    human_vex_key: str
    key_label: str
    vex_key_sig: str
    chord_symbol: str
    roman_numeral: str
    motif_repeat_count: int
    estimated_bpm: float
    rubato_ratio: float
    is_breathing_gap: bool
    obligato_triggered: bool
    repedaled: bool
    damper_cc64: int
    una_corda_cc67: int
    director_source: str
    rationale_ja: str
    planned_ai_notes: list[VoicedNote] = field(default_factory=list)
    midi_commands: list[MidiNoteCmd] = field(default_factory=list)
    pedal_commands: list[PedalCmd] = field(default_factory=list)
    ai_vex_keys: list[str] = field(default_factory=list)
    obligato_vex_keys: list[str] = field(default_factory=list)
    texture_name: str = ""


class GrandArcEngine:
    """Combines MelodyTracker, VoicingEngine, DirectorDirective, and DisklavierGuard in <15ms Fast Loop."""

    def __init__(
        self,
        guard: DisklavierGuard | None = None,
        tracker: MelodyTracker | None = None,
        voicing: VoicingEngine | None = None,
    ) -> None:
        self.guard = guard or DisklavierGuard()
        self.tracker = tracker or MelodyTracker()
        self.voicing = voicing or VoicingEngine()

        self._directive = DirectorDirective()
        self._stage: int = 1
        self._peak_stage: int = 1
        self._arc_energy: float = 0.14
        self._note_count: int = 0
        self._soft_decay_streak: int = 0
        self._prev_chord_sig: tuple[int, str] | None = None
        self._prev_obligato_pitch: int | None = None
        self._cliche_step: int = 0
        self._pending_suspension_pc: int | None = None

    def reset(self) -> None:
        self.guard.reset()
        self.tracker.reset()
        self.voicing.reset()
        self._directive = DirectorDirective()
        self._stage = 1
        self._peak_stage = 1
        self._arc_energy = 0.14
        self._note_count = 0
        self._soft_decay_streak = 0
        self._prev_chord_sig = None
        self._prev_obligato_pitch = None
        self._cliche_step = 0
        self._pending_suspension_pc = None

    def set_directive(self, directive: DirectorDirective) -> None:
        directive.rationale_ja = sanitize_diction(directive.rationale_ja)
        self._directive = directive

    def get_directive(self) -> DirectorDirective:
        return self._directive

    def _compute_stage(self, analysis: MelodyAnalysis) -> tuple[int, float]:
        self._note_count += 1
        raw_energy = analysis.phrase_energy

        # Smooth energy envelope with motif repeat momentum
        repeat_floor = {1: 0.10, 2: 0.42, 3: 0.68, 4: 0.80}.get(analysis.motif_repeat_count, 0.82)
        if self._note_count <= 4 and analysis.velocity < 76:
            target_energy = min(0.30, raw_energy * 0.72)
        else:
            target_energy = max(raw_energy, repeat_floor if analysis.velocity >= 62 else raw_energy)

        # Track intentional softening / coda decay
        if self._peak_stage >= 3 and (analysis.velocity <= 56 or analysis.breath_duration_s >= 1.35):
            self._soft_decay_streak += 1
        elif analysis.velocity >= 68:
            self._soft_decay_streak = 0

        self._arc_energy = max(0.05, min(1.0, 0.58 * self._arc_energy + 0.42 * target_energy))

        # Apply subtle director hint if available
        hint = self._directive.target_stage_hint
        if self._soft_decay_streak >= 2 and self._peak_stage >= 3 and analysis.velocity <= 60:
            stage = 5
            self._arc_energy = min(self._arc_energy, 0.28)
        elif self._note_count <= 4 and analysis.velocity < 78:
            stage = 1
        elif (
            self._arc_energy >= 0.68
            or (analysis.velocity >= 90 and analysis.pitch >= 74 and self._note_count >= 12)
            or (analysis.motif_repeat_count >= 3 and analysis.velocity >= 70)
            or (hint == 4 and analysis.velocity >= 68)
        ):
            stage = 4
        elif self._arc_energy >= 0.46 or analysis.motif_repeat_count >= 2 or (analysis.is_breathing_gap and self._note_count >= 8):
            stage = 3
        elif self._arc_energy >= 0.24 or self._note_count >= 5:
            stage = 2
        else:
            stage = 1

        self._stage = stage
        self._peak_stage = max(self._peak_stage, stage)
        return stage, round(self._arc_energy, 3)

    def _resolve_reharmonization(
        self,
        analysis: MelodyAnalysis,
        stage: int,
    ) -> tuple[int, tuple[int, ...], str, str, int | None, int | None, str]:
        """Apply Technique 5 reharmonization on motif repeats & DirectorDirective overrides.

        Returns (root_pc, chord_pcs, quality, chord_symbol, preferred_bass_pc, pedal_point_pc, rationale_ja).
        """
        prefer_flat = analysis.tonic_pc in FLAT_KEY_PCS or "minor" in analysis.mode
        pc_names = PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP
        tonic = analysis.tonic_pc
        is_minor = "minor" in analysis.mode or analysis.mode == "dorian"

        root_pc = analysis.chord_root_pc
        chord_pcs = analysis.chord_pcs
        quality = analysis.chord_quality
        chord_symbol = analysis.chord_symbol
        preferred_bass_pc: int | None = None
        pedal_point_pc: int | None = None
        rationale = self._directive.rationale_ja

        # Stage 5 always locks onto warm tonic cadence regardless of prior Stage 3/4 directive
        if stage == 5:
            root_pc = tonic
            third = (tonic + (3 if is_minor else 4)) % 12
            fifth = (tonic + 7) % 12
            ninth = (tonic + 2) % 12
            chord_pcs = (root_pc, third, fifth, ninth)
            quality = "m(add9)" if is_minor else "add9"
            chord_symbol = f"{pc_names[root_pc]}{quality}"
            preferred_bass_pc = tonic
            rationale = f"終止移行を検出し、{chord_symbol} の開離和音とウナ・コルダで主音へ静かに着地する。"
            return root_pc, chord_pcs, quality, chord_symbol, preferred_bass_pc, None, sanitize_diction(rationale)

        # If remote/local Deep Loop supplied explicit reharmonized harmony compatible with current melody note:
        d = self._directive
        mel_pc = analysis.pitch % 12
        if (
            d.chord_root_pc is not None
            and d.chord_pcs is not None
            and all((mel_pc - cp) % 12 not in (1, 11) for cp in d.chord_pcs[:3])
        ):
            root_pc = d.chord_root_pc
            chord_pcs = d.chord_pcs
            quality = d.chord_quality or quality
            chord_symbol = d.chord_symbol_override or f"{pc_names[root_pc]}{quality}"
            preferred_bass_pc = d.preferred_bass_pc
            pedal_point_pc = d.pedal_point_pc
            return (
                root_pc,
                chord_pcs,
                quality,
                chord_symbol,
                preferred_bass_pc,
                pedal_point_pc,
                sanitize_diction(rationale),
            )

        # Deterministic musical reharmonization rules per motif repetition count (Technique 5)
        rep = analysis.motif_repeat_count
        if rep == 2:
            # Modal interchange & descending line cliche bass (e.g. bVImaj7 / bVIIadd9 / i6)
            self._cliche_step = (self._cliche_step + 1) % 3
            if is_minor:
                # Try bVI(maj7) if melody PC fits, else bVII(add9), else descending bass over i
                b6 = (tonic + 8) % 12
                b7 = (tonic + 10) % 12
                if mel_pc in (b6, (b6 + 4) % 12, (b6 + 7) % 12, (b6 + 11) % 12, tonic):
                    root_pc = b6
                    chord_pcs = (b6, tonic, (b6 + 7) % 12, (b6 + 11) % 12)
                    quality = "maj7"
                    chord_symbol = f"{pc_names[root_pc]}maj7"
                elif mel_pc in (b7, (b7 + 4) % 12, (b7 + 7) % 12, (b7 + 2) % 12):
                    root_pc = b7
                    chord_pcs = (b7, (b7 + 4) % 12, (b7 + 7) % 12, (b7 + 2) % 12)
                    quality = "add9"
                    chord_symbol = f"{pc_names[root_pc]}add9"
                else:
                    # Descending bass line cliche under tonic minor
                    cliche_offsets = (0, 10, 8)
                    preferred_bass_pc = (tonic + cliche_offsets[self._cliche_step]) % 12
                    chord_symbol = f"{pc_names[root_pc]}{quality}/{pc_names[preferred_bass_pc]}"
            else:
                # Major mode 2nd repeat: vi9 or bVImaj7 / IVmaj7 modal color
                b6 = (tonic + 8) % 12
                vi = (tonic + 9) % 12
                if mel_pc in (b6, tonic, (b6 + 7) % 12):
                    root_pc = b6
                    chord_pcs = (b6, tonic, (b6 + 7) % 12, (b6 + 11) % 12)
                    quality = "maj7"
                    chord_symbol = f"{pc_names[root_pc]}maj7"
                else:
                    root_pc = vi
                    chord_pcs = (vi, tonic, (vi + 7) % 12, (vi + 2) % 12)
                    quality = "m9"
                    chord_symbol = f"{pc_names[root_pc]}m9"
            rationale = f"モチーフ反復2回目を検出し、代理和声 {chord_symbol} と順次経過バスへ色彩を切り替える。"
        elif rep >= 3:
            # Pedal point (dominant or tonic) supporting upper extended harmonies toward Stage 4 climax
            dom_pc = (tonic + 7) % 12
            pedal_point_pc = dom_pc if analysis.roman_numeral in ("V", "VII", "ii0", "iv", "IV") else tonic
            if stage == 4:
                if "7" in quality or analysis.roman_numeral == "V":
                    quality = "13sus4" if mel_pc == tonic else "9"
                elif is_minor and root_pc == tonic:
                    quality = "m11"
                else:
                    quality = "maj9"
            chord_symbol = f"{pc_names[root_pc]}{quality}/{pc_names[pedal_point_pc]}"
            rationale = f"モチーフ反復{rep}回目と強奏を検出し、{pc_names[pedal_point_pc]}保続音上で {chord_symbol} へ拡大する。"
        else:
            # Stage 1..3 first pass: smooth 1st inversion when bass moves better stepwise
            if stage >= 2 and analysis.roman_numeral in ("I", "V", "IV", "i", "VI") and len(chord_pcs) >= 2:
                preferred_bass_pc = chord_pcs[1] if (self._note_count % 3 == 2) else root_pc
            rationale = f"{analysis.key_label} の {chord_symbol} を保持し、C3未満の密集を避けた開離配置で支持する。"

        return root_pc, chord_pcs, quality, chord_symbol, preferred_bass_pc, pedal_point_pc, sanitize_diction(rationale)

    def _build_breath_obligato(
        self,
        analysis: MelodyAnalysis,
        stage: int,
        chord_pcs: tuple[int, ...],
        root_pc: int,
        occupied_pitches: set[int] | None = None,
    ) -> list[VoicedNote]:
        """Generate Technique 3 obligato answer ONLY during human breathing gaps, using contrary motion / 3rd-6th."""
        if stage < 2 or stage == 5 or analysis.is_dense_passage or not analysis.is_breathing_gap:
            return []
        if self._directive.obligato_density <= 0.1:
            return []

        mel_p = analysis.pitch
        taken = set(occupied_pitches or ()) | {mel_p}
        # Contrary motion: if human moved up, answer steps downward in upper/inner singing register; if down, rise
        direction = -1 if analysis.melody_contour >= 0 else 1

        # Place obligato in clear singing window: above human (>= +7) in Stage 3/4, or warm tenor/alto (-5..-9)
        if stage >= 3 and mel_p <= 76:
            target_center = mel_p + (12 if direction > 0 else 9)
        else:
            target_center = mel_p - 7

        target_center = max(55, min(91, target_center))
        # Snap to chord/scale consonance (avoid m2/M7 with human note and duplicate frame pitches)
        scale_pcs = set(chord_pcs) | {root_pc, (root_pc + 2) % 12, (root_pc + 7) % 12}

        def _snap_consonant(approx_p: int, forbidden: set[int]) -> int | None:
            best: int | None = None
            best_dist = 999
            for cand in range(max(52, approx_p - 5), min(94, approx_p + 6)):
                if cand in forbidden or abs(cand - mel_p) <= 2:
                    continue
                if any(abs(cand - fp) <= 1 for fp in taken if fp != mel_p):
                    continue
                if (cand - mel_p) % 12 in (1, 11):
                    continue
                if (cand % 12) in scale_pcs and abs(cand - approx_p) < best_dist:
                    best = cand
                    best_dist = abs(cand - approx_p)
            return best

        p1 = _snap_consonant(target_center, taken)
        if p1 is None:
            return []
        taken.add(p1)

        # Stepwise 2-note or 3-note suspension/resolution figure in contrary motion
        p2 = _snap_consonant(p1 + direction * 2, taken)
        notes: list[VoicedNote] = []
        vel_base = max(28, min(88, int(analysis.velocity * (0.78 if stage == 4 else 0.70))))
        delay_1 = 0.14 if analysis.breath_duration_s < 0.8 else 0.18
        notes.append(VoicedNote(pitch=p1, velocity=vel_base, delay_s=delay_1, duration_s=0.34, role="obligato"))

        if p2 is not None:
            taken.add(p2)
            notes.append(VoicedNote(pitch=p2, velocity=max(24, vel_base - 6), delay_s=round(delay_1 + 0.19, 3), duration_s=0.42, role="obligato"))
        if stage >= 3 and analysis.breath_duration_s >= 0.80 and p2 is not None:
            p3 = _snap_consonant(p2 + direction * 2, taken)
            if p3 is not None:
                notes.append(VoicedNote(pitch=p3, velocity=max(22, vel_base - 10), delay_s=round(delay_1 + 0.38, 3), duration_s=0.52, role="obligato"))

        self._prev_obligato_pitch = notes[-1].pitch
        return notes

    def _compute_pedals(
        self,
        stage: int,
        chord_changed: bool,
        ts: float,
    ) -> tuple[int, int, list[PedalCmd]]:
        """Compute continuous CC#64 damper (with repedaling) and CC#67 una corda targets."""
        damper_map = {1: 64, 2: 92, 3: 100, 4: 114, 5: 68}
        una_map = {1: 108, 2: 72, 3: 52, 4: 0, 5: 102}

        target_cc64 = damper_map.get(stage, 88)
        target_cc67 = una_map.get(stage, 48)
        cmds: list[PedalCmd] = []

        if chord_changed and stage >= 2:
            # Clean repedaling lift -> re-depress to eliminate harmonic mud across chord boundaries
            lift = self.guard.filter_pedal(64, 0, now=ts)
            if lift is not None:
                cmds.append(lift)
            re_press = self.guard.filter_pedal(64, target_cc64, now=ts + 0.045)
            if re_press is not None:
                cmds.append(re_press)
        else:
            p64 = self.guard.filter_pedal(64, target_cc64, now=ts)
            if p64 is not None:
                cmds.append(p64)

        p67 = self.guard.filter_pedal(67, target_cc67, now=ts)
        if p67 is not None:
            cmds.append(p67)

        return target_cc64, target_cc67, cmds

    def process_human_note_on(
        self,
        pitch: int,
        velocity: int,
        *,
        ts: float | None = None,
        duration_s: float = 0.45,
        emit_to_guard: bool = True,
    ) -> FastLoopFrame | None:
        """Fast Loop entry point (<15ms): ingest human melody note-on, plan accompaniment, filter via Guard."""
        t0 = time.perf_counter()
        now = time.monotonic() if ts is None else ts

        # Reject self-echo from Disklavier MIDI loopback immediately
        if not self.guard.ingest_human_midi(pitch, velocity, True, now=now):
            return None

        # Expire any stale AI notes (>10s TTL)
        ttl_cmds = self.guard.expire_ttl_notes(now=now)

        analysis = self.tracker.ingest_note(pitch, velocity, now, duration_s=duration_s)
        stage, arc_energy = self._compute_stage(analysis)

        root_pc, chord_pcs, quality, chord_symbol, pref_bass, pedal_pt, rationale_ja = self._resolve_reharmonization(
            analysis, stage
        )

        chord_sig = (root_pc, quality)
        chord_changed = self._prev_chord_sig is not None and chord_sig != self._prev_chord_sig
        self._prev_chord_sig = chord_sig

        # Rubato timing scaling (Stage 5 adds gentle ritardando)
        rubato_scale = 1.0 / max(0.65, min(1.5, analysis.rubato_ratio))
        if stage == 5:
            rubato_scale *= 1.25

        # Stage-modulated accompaniment base velocity (keeps human line singing above inner voices)
        stage_vel_scale = {1: 0.62, 2: 0.78, 3: 0.84, 4: 0.94, 5: 0.66}[stage]
        base_vel = max(24, min(104, round(velocity * stage_vel_scale)))

        voiced_notes, pat = self.voicing.build_voicing(
            stage=stage,
            root_pc=root_pc,
            chord_pcs=chord_pcs,
            chord_quality=quality,
            melody_pitch=pitch,
            base_velocity=base_vel,
            preferred_bass_pc=pref_bass,
            pedal_point_pc=pedal_pt,
            rubato_scale=rubato_scale,
        )

        # Technique 3: breath-gap obligato counterpoint (avoiding duplicate pitches with accompaniment)
        occupied = {vn.pitch for vn in voiced_notes}
        obligato_notes = self._build_breath_obligato(
            analysis, stage, chord_pcs, root_pc, occupied_pitches=occupied
        )
        all_planned = voiced_notes + obligato_notes

        midi_cmds: list[MidiNoteCmd] = list(ttl_cmds)
        if emit_to_guard:
            # Release previous non-bass accompaniment voices cleanly when chord changes
            if chord_changed:
                for active_p in list(self.guard.ai_active.keys()):
                    midi_cmds.extend(self.guard.release_ai_note(active_p, now=now))
            emitted_pitches: list[int] = []
            filtered_planned: list[VoicedNote] = []
            allow_maj7 = "maj" in quality or "9" in quality or stage >= 2
            for vn in all_planned:
                cand_pitch = vn.pitch
                if cand_pitch in emitted_pitches:
                    continue
                if cand_pitch < 48 and any(
                    ep < 48 and abs(cand_pitch - ep) not in (7,) and abs(cand_pitch - ep) < 12
                    for ep in emitted_pitches
                ):
                    cand_pitch += 12
                note_ts = now + vn.delay_s
                filtered = self.guard.filter_ai_note_on(
                    cand_pitch,
                    vn.velocity,
                    role=vn.role,
                    now=note_ts,
                    allow_wide_maj7=allow_maj7,
                )
                for cmd in filtered:
                    if cmd.is_on:
                        if cmd.pitch in emitted_pitches:
                            continue
                        if cmd.pitch < 48 and any(
                            ep < 48 and abs(cmd.pitch - ep) not in (7,) and abs(cmd.pitch - ep) < 12
                            for ep in emitted_pitches
                        ):
                            midi_cmds.extend(self.guard.release_ai_note(cmd.pitch, now=note_ts + 0.001))
                            lifted_cmds = self.guard.filter_ai_note_on(
                                cmd.pitch + 12,
                                cmd.velocity,
                                role="accompaniment",
                                now=note_ts + 0.002,
                                allow_wide_maj7=allow_maj7,
                            )
                            for lc in lifted_cmds:
                                if lc.is_on and lc.pitch not in emitted_pitches:
                                    vn.pitch = lc.pitch
                                    vn.velocity = lc.velocity
                                    emitted_pitches.append(lc.pitch)
                                    filtered_planned.append(vn)
                            midi_cmds.extend(lifted_cmds)
                        else:
                            vn.pitch = cmd.pitch
                            vn.velocity = cmd.velocity
                            emitted_pitches.append(cmd.pitch)
                            filtered_planned.append(vn)
                            midi_cmds.append(cmd)
                    else:
                        midi_cmds.append(cmd)
            all_planned = filtered_planned
            voiced_notes = [n for n in all_planned if n.role != "obligato"]
            obligato_notes = [n for n in all_planned if n.role == "obligato"]

        damper_cc64, una_corda_cc67, pedal_cmds = self._compute_pedals(stage, chord_changed, now)
        prefer_flat = analysis.tonic_pc in FLAT_KEY_PCS or "minor" in analysis.mode

        elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 3)

        return FastLoopFrame(
            ts=now,
            fast_latency_ms=elapsed_ms,
            stage=stage,
            stage_label=STAGE_NAMES[stage],
            arc_energy=arc_energy,
            human_pitch=pitch,
            human_velocity=velocity,
            human_duration_s=duration_s,
            human_vex_key=pitch_to_vex_key(pitch, prefer_flat=prefer_flat),
            key_label=analysis.key_label,
            vex_key_sig=analysis.vex_key_sig,
            chord_symbol=chord_symbol,
            roman_numeral=analysis.roman_numeral,
            motif_repeat_count=analysis.motif_repeat_count,
            estimated_bpm=analysis.estimated_bpm,
            rubato_ratio=analysis.rubato_ratio,
            is_breathing_gap=analysis.is_breathing_gap,
            obligato_triggered=len(obligato_notes) > 0,
            repedaled=chord_changed and stage >= 2,
            damper_cc64=damper_cc64,
            una_corda_cc67=una_corda_cc67,
            director_source=self._directive.source,
            rationale_ja=rationale_ja,
            planned_ai_notes=all_planned,
            midi_commands=midi_cmds,
            pedal_commands=pedal_cmds,
            ai_vex_keys=[pitch_to_vex_key(n.pitch, prefer_flat=prefer_flat) for n in voiced_notes],
            obligato_vex_keys=[pitch_to_vex_key(n.pitch, prefer_flat=prefer_flat) for n in obligato_notes],
            texture_name=pat.name,
        )

    def process_human_note_off(self, pitch: int, *, ts: float | None = None) -> None:
        now = time.monotonic() if ts is None else ts
        self.guard.ingest_human_midi(pitch, 0, False, now=now)

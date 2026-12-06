"""Low-Interval Limit voicing engine, smooth voice-leading bass, and RAM classical MIDI texture library."""
from __future__ import annotations

import logging
import time
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

LOW_INTERVAL_LIMIT_MIDI = 48  # C3


@dataclass(frozen=True, slots=True)
class TexturePattern:
    """Pianistic accompaniment texture template extracted from classical repertoire or curated presets."""

    name: str
    stage: int
    source_file: str
    # Relative harmonic slot indices: 0=bass, 1=fifth, 2=tenth/third, 3=seventh/ninth, 4=octave_bass, 5=upper_color
    arpeggio_offsets_s: tuple[float, ...]
    velocity_weights: tuple[float, ...]
    span_semitones: int
    pedaling_depth: int  # 0..127 CC#64 target


@dataclass(slots=True)
class VoicedNote:
    """Single planned accompaniment or obligato note before DisklavierGuard filtering."""

    pitch: int
    velocity: int
    delay_s: float
    duration_s: float
    role: str  # bass | accompaniment | obligato


@dataclass(slots=True)
class TextureIndexStats:
    """Summary of loaded RAM MIDI textures."""

    midi_files_indexed: int = 0
    patterns_loaded: int = 0
    load_ms: float = 0.0
    backend: str = "builtin"


def _builtin_textures() -> dict[int, list[TexturePattern]]:
    return {
        1: [
            TexturePattern(
                name="Debussy Open Fifth Halo",
                stage=1,
                source_file="builtin:debussy_transparent",
                arpeggio_offsets_s=(0.0, 0.032),
                velocity_weights=(0.82, 0.64),
                span_semitones=19,
                pedaling_depth=64,
            ),
            TexturePattern(
                name="Schumann Cantabile Pedal Fifth",
                stage=1,
                source_file="builtin:schumann_cantabile",
                arpeggio_offsets_s=(0.0, 0.045, 0.095),
                velocity_weights=(0.84, 0.62, 0.58),
                span_semitones=19,
                pedaling_depth=68,
            ),
        ],
        2: [
            TexturePattern(
                name="Chopin Nocturne Tenth Arpeggio",
                stage=2,
                source_file="builtin:chopin_nocturne",
                arpeggio_offsets_s=(0.0, 0.085, 0.175, 0.265),
                velocity_weights=(0.90, 0.72, 0.78, 0.66),
                span_semitones=16,
                pedaling_depth=94,
            ),
            TexturePattern(
                name="Faure Flowing Bass Wave",
                stage=2,
                source_file="builtin:faure_sicilienne",
                arpeggio_offsets_s=(0.0, 0.070, 0.145, 0.220),
                velocity_weights=(0.88, 0.74, 0.70, 0.75),
                span_semitones=19,
                pedaling_depth=90,
            ),
        ],
        3: [
            TexturePattern(
                name="Brahms Inner Syncopation & Tenth",
                stage=3,
                source_file="builtin:brahms_intermezzo",
                arpeggio_offsets_s=(0.0, 0.055, 0.125, 0.205),
                velocity_weights=(0.92, 0.75, 0.80, 0.72),
                span_semitones=21,
                pedaling_depth=98,
            ),
            TexturePattern(
                name="Mendelssohn Lyrical Sweep",
                stage=3,
                source_file="builtin:mendelssohn_cantabile",
                arpeggio_offsets_s=(0.0, 0.050, 0.110, 0.175, 0.245),
                velocity_weights=(0.94, 0.76, 0.80, 0.74, 0.70),
                span_semitones=24,
                pedaling_depth=100,
            ),
        ],
        4: [
            TexturePattern(
                name="Rachmaninoff Octave + 2-Octave Cascade",
                stage=4,
                source_file="builtin:rachmaninoff_cascade",
                arpeggio_offsets_s=(0.0, 0.008, 0.048, 0.092, 0.138, 0.186, 0.236),
                velocity_weights=(1.00, 0.94, 0.82, 0.86, 0.88, 0.84, 0.80),
                span_semitones=31,
                pedaling_depth=114,
            ),
            TexturePattern(
                name="Liszt Grand Symphonic Sweep",
                stage=4,
                source_file="builtin:liszt_grand_sweep",
                arpeggio_offsets_s=(0.0, 0.010, 0.042, 0.080, 0.120, 0.165, 0.210),
                velocity_weights=(1.00, 0.95, 0.84, 0.86, 0.90, 0.85, 0.82),
                span_semitones=33,
                pedaling_depth=116,
            ),
        ],
        5: [
            TexturePattern(
                name="Ravel Warm Add9 Resolution",
                stage=5,
                source_file="builtin:ravel_coda",
                arpeggio_offsets_s=(0.0, 0.065, 0.145, 0.245),
                velocity_weights=(0.82, 0.65, 0.60, 0.56),
                span_semitones=21,
                pedaling_depth=72,
            ),
        ],
    }


def _scan_midi_textures(data_dir: Path, max_files: int = 16) -> tuple[dict[int, list[TexturePattern]], TextureIndexStats]:
    """Index classical MIDI accompaniment patterns into RAM using symusic (or mido fallback)."""
    t0 = time.perf_counter()
    patterns = _builtin_textures()
    stats = TextureIndexStats(
        midi_files_indexed=0,
        patterns_loaded=sum(len(v) for v in patterns.values()),
        backend="builtin",
    )

    candidate_dirs = [data_dir / "imslp_midi", data_dir / "maestro-v3.0.0"]
    midi_files: list[Path] = []
    for cdir in candidate_dirs:
        if cdir.exists():
            midi_files.extend(sorted(cdir.rglob("*.mid"))[:max_files])
            midi_files.extend(sorted(cdir.rglob("*.midi"))[:max_files])
    midi_files = midi_files[:max_files]
    if not midi_files:
        stats.load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
        return patterns, stats

    use_symusic = False
    try:
        import symusic  # type: ignore[import-untyped]

        use_symusic = True
        stats.backend = "symusic"
    except ImportError:
        use_symusic = False

    if not use_symusic:
        try:
            import mido

            stats.backend = "mido"
            for mf in midi_files[:8]:
                try:
                    mid = mido.MidiFile(mf)
                    notes: list[tuple[float, int, int]] = []
                    cur_t = 0.0
                    for msg in mid:
                        cur_t += msg.time
                        if msg.type == "note_on" and msg.velocity > 0 and msg.note < 68:
                            notes.append((cur_t, msg.note, msg.velocity))
                        if len(notes) >= 96:
                            break
                    if len(notes) >= 8:
                        stats.midi_files_indexed += 1
                        p_span = max(n[1] for n in notes[:16]) - min(n[1] for n in notes[:16])
                        avg_vel = sum(n[2] for n in notes[:16]) / 16.0
                        stage = 4 if (p_span >= 24 and avg_vel >= 75) else (2 if p_span >= 12 else 1)
                        offsets = tuple(
                            round(min(0.28, max(0.0, notes[i][0] - notes[0][0])), 3)
                            for i in range(min(5, len(notes)))
                        )
                        if offsets and len(offsets) >= 2:
                            patterns.setdefault(stage, []).append(
                                TexturePattern(
                                    name=f"Corpus:{mf.stem[:24]}",
                                    stage=stage,
                                    source_file=mf.name,
                                    arpeggio_offsets_s=offsets,
                                    velocity_weights=tuple(
                                        round(max(0.55, min(1.0, notes[i][2] / 90.0)), 2)
                                        for i in range(len(offsets))
                                    ),
                                    span_semitones=max(12, min(31, p_span)),
                                    pedaling_depth=96 if stage >= 2 else 64,
                                )
                            )
                except (OSError, ValueError, EOFError) as exc:
                    logger.debug("Skipping unreadable MIDI %s: %s", mf.name, exc)
        except ImportError:
            logger.debug("Neither symusic nor mido available; using builtin textures.")
    else:
        for mf in midi_files:
            try:
                score = symusic.Score(str(mf)).to("second")
                lh_notes: list[tuple[float, int, int]] = []
                for tr in score.tracks:
                    if getattr(tr, "is_drum", False):
                        continue
                    for n in tr.notes:
                        if n.pitch <= 67 and n.velocity > 0:
                            lh_notes.append((float(n.start), int(n.pitch), int(n.velocity)))
                        if len(lh_notes) >= 160:
                            break
                    if len(lh_notes) >= 160:
                        break
                if len(lh_notes) >= 8:
                    lh_notes.sort(key=lambda x: x[0])
                    stats.midi_files_indexed += 1
                    win = lh_notes[:12]
                    p_span = max(x[1] for x in win) - min(x[1] for x in win)
                    avg_vel = sum(x[2] for x in win) / len(win)
                    stage = (
                        4 if (p_span >= 24 and avg_vel >= 72)
                        else (3 if p_span >= 17 else (2 if p_span >= 10 else 1))
                    )
                    t_base = win[0][0]
                    raw_off = [round(min(0.28, max(0.0, x[0] - t_base)), 3) for x in win[:5]]
                    norm_off: list[float] = []
                    for val in raw_off:
                        prev = norm_off[-1] if norm_off else -0.02
                        norm_off.append(round(max(prev + 0.015, val), 3))
                    patterns.setdefault(stage, []).append(
                        TexturePattern(
                            name=f"Corpus:{mf.stem[:24]}",
                            stage=stage,
                            source_file=mf.name,
                            arpeggio_offsets_s=tuple(norm_off),
                            velocity_weights=tuple(
                                round(max(0.58, min(1.0, x[2] / 95.0)), 2) for x in win[: len(norm_off)]
                            ),
                            span_semitones=max(12, min(32, p_span)),
                            pedaling_depth=108 if stage >= 4 else (92 if stage >= 2 else 66),
                        )
                    )
            except (OSError, ValueError, RuntimeError) as exc:
                logger.debug("Skipping symusic parse failure %s: %s", mf.name, exc)

    stats.patterns_loaded = sum(len(v) for v in patterns.values())
    stats.load_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return patterns, stats


def enforce_low_interval_limit(pitches: list[int]) -> list[int]:
    """Guarantee Low-Interval Limit: no 3rds or tight clusters below C3 (MIDI 48)."""
    if not pitches:
        return []
    ordered = sorted({p for p in pitches if 21 <= p <= 108})
    if len(ordered) <= 1:
        return ordered

    kept: list[int] = [ordered[0]]
    for p in ordered[1:]:
        prev = kept[-1]
        if prev < LOW_INTERVAL_LIMIT_MIDI:
            diff = p - prev
            if p < LOW_INTERVAL_LIMIT_MIDI:
                # Both below C3: only allow open 5th (7) or octave+ (>= 12)
                if diff in (7,) or diff >= 12:
                    kept.append(p)
                else:
                    # Lift an octave so it cleanly opens into C3+ register
                    lifted = p + 12
                    if lifted <= 108 and (lifted - prev) >= 12:
                        kept.append(lifted)
            else:
                # Upper >= C3, lower < C3: allow 5th (7) or >= 9 (6th/octave/10th) to prevent mud
                if diff in (7,) or diff >= 9:
                    kept.append(p)
                else:
                    lifted = p + 12
                    if lifted <= 108:
                        kept.append(lifted)
        else:
            # In C3+ register, avoid dense semitone clumps in accompaniment
            if (p - prev) >= 2:
                kept.append(p)
    return sorted(set(kept))


class VoicingEngine:
    """Constructs wide, non-muddy open-position piano voicings with smooth voice-leading bass."""

    def __init__(self, data_dir: Path | None = None) -> None:
        if data_dir is None:
            data_dir = Path(__file__).resolve().parents[2] / "data"
        self.patterns_by_stage, self.stats = _scan_midi_textures(data_dir)
        self._prev_bass_pitch: int | None = None
        self._pattern_cursor: int = 0

    def reset(self) -> None:
        self._prev_bass_pitch = None
        self._pattern_cursor = 0

    def choose_smooth_bass(
        self,
        root_pc: int,
        chord_pcs: tuple[int, ...],
        *,
        stage: int,
        preferred_bass_pc: int | None = None,
        melody_pitch: int = 64,
    ) -> int:
        """Select smooth voice-leading bass (favoring stepwise lines & 1st inversions over awkward leaps)."""
        if preferred_bass_pc is not None:
            candidate_pcs = [preferred_bass_pc % 12, root_pc % 12]
        else:
            third_pc = chord_pcs[1] if len(chord_pcs) > 1 else root_pc
            candidate_pcs = [root_pc % 12, third_pc % 12]

        low_bound = 26 if stage == 4 else 33  # D1 in Stage 4 climax, A1 otherwise
        high_bound = 38 if stage == 4 else min(47, melody_pitch - 15)  # Keep room for octave bass in Stage 4
        if high_bound <= low_bound:
            high_bound = 47

        candidates: list[tuple[float, int]] = []
        for idx, pc in enumerate(candidate_pcs):
            is_root = idx == 0 and preferred_bass_pc is None
            for oct_base in range(24, 52, 12):
                p = oct_base + pc
                if not (low_bound <= p <= high_bound):
                    continue
                score = 0.0
                if is_root:
                    score += 0.35
                if preferred_bass_pc is not None and pc == (preferred_bass_pc % 12):
                    score += 2.20  # Anchor explicit slash-chord / pedal-point bass reliably
                if stage == 4 and p <= 38:
                    score += 1.15  # Deep foundational bass in Stage 4
                elif stage == 1 and 38 <= p <= 45:
                    score += 0.65  # Clear warm register in Stage 1
                if self._prev_bass_pitch is not None:
                    step = abs(p - self._prev_bass_pitch)
                    if step == 0:
                        score += 0.25 if preferred_bass_pc is not None else -0.15
                    elif step <= 2:
                        score += 1.45  # Stepwise passing bass prioritized
                    elif step <= 5:
                        score += 0.90
                    elif step <= 7:
                        score += 0.45
                    else:
                        score -= 0.08 * step
                candidates.append((score, p))

        if not candidates:
            chosen = max(28, min(46, 36 + (root_pc % 12)))
        else:
            candidates.sort(key=lambda x: (-x[0], x[1]))
            chosen = candidates[0][1]

        self._prev_bass_pitch = chosen
        return chosen

    def build_voicing(
        self,
        *,
        stage: int,
        root_pc: int,
        chord_pcs: tuple[int, ...],
        chord_quality: str,
        melody_pitch: int,
        base_velocity: int,
        preferred_bass_pc: int | None = None,
        pedal_point_pc: int | None = None,
        rubato_scale: float = 1.0,
    ) -> tuple[list[VoicedNote], TexturePattern]:
        """Generate LIL-safe open-position piano accompaniment notes for the current stage."""
        self._pattern_cursor += 1
        stage_pats = self.patterns_by_stage.get(stage) or self.patterns_by_stage[2]
        pat = stage_pats[self._pattern_cursor % len(stage_pats)]

        bass_pc = pedal_point_pc if pedal_point_pc is not None else preferred_bass_pc
        bass_p = self.choose_smooth_bass(
            root_pc,
            chord_pcs,
            stage=stage,
            preferred_bass_pc=bass_pc,
            melody_pitch=melody_pitch,
        )

        # Build open-position harmonic skeleton above bass, respecting melody ceiling
        third_pc = chord_pcs[1] if len(chord_pcs) > 1 else (root_pc + 4) % 12
        fifth_pc = chord_pcs[2] if len(chord_pcs) > 2 else (root_pc + 7) % 12
        ninth_pc = (root_pc + 2) % 12
        seventh_pc = chord_pcs[3] if len(chord_pcs) > 3 else (root_pc + 11) % 12

        def _above(min_p: int, target_pc: int, max_p: int) -> int | None:
            mel_pc = melody_pitch % 12
            if (target_pc - mel_pc) % 12 in (1, 11):
                return None  # Skip chord extensions that form m2/M7 clash against human melody note
            for p in range(min_p, max_p + 1):
                if p % 12 == target_pc and abs(p - melody_pitch) > 2:
                    return p
            return None

        melody_ceiling = max(52, melody_pitch - 3)
        raw_pitches: list[int] = [bass_p]

        if stage == 1:
            p_fifth = _above(max(43, bass_p + 7), fifth_pc, min(58, melody_ceiling))
            if p_fifth is not None:
                raw_pitches.append(p_fifth)
            p_ninth = _above(50, ninth_pc, min(64, melody_ceiling))
            if p_ninth is not None:
                raw_pitches.append(p_ninth)
            p_tenth = _above(52, third_pc, min(66, melody_ceiling))
            if p_tenth is not None and len(raw_pitches) < 3:
                raw_pitches.append(p_tenth)
        elif stage == 2:
            p_fifth = _above(bass_p + 7, fifth_pc, min(57, melody_ceiling))
            p_oct = _above(max(48, bass_p + 12), root_pc, min(63, melody_ceiling))
            p_tenth = _above(max(48, bass_p + 14), third_pc, min(65, melody_ceiling))
            for cand in (p_fifth, p_oct, p_tenth):
                if cand is not None:
                    raw_pitches.append(cand)
        elif stage == 3:
            p_fifth = _above(bass_p + 7, fifth_pc, min(56, melody_ceiling))
            p_root_mid = _above(48, root_pc, min(62, melody_ceiling))
            p_tenth = _above(max(48, bass_p + 14), third_pc, min(66, melody_ceiling))
            p_color = _above(
                max(52, bass_p + 17),
                ninth_pc if "9" in chord_quality else seventh_pc,
                min(69, melody_ceiling),
            )
            for cand in (p_fifth, p_root_mid, p_tenth, p_color):
                if cand is not None:
                    raw_pitches.append(cand)
        elif stage == 4:
            # Orchestral climax: deep octave bass + 2-octave grand wave + high cascade shimmer
            oct_bass = bass_p + 12 if (bass_p + 12) <= 47 else bass_p
            if oct_bass != bass_p:
                raw_pitches.append(oct_bass)
            p_fifth = _above(max(43, oct_bass + 7), fifth_pc, min(60, melody_ceiling))
            p_oct_mid = _above(48, root_pc, min(64, melody_ceiling))
            p_tenth = _above(52, third_pc, min(68, melody_ceiling))
            p_ninth = _above(54, ninth_pc, min(72, melody_ceiling))
            # Sparkling upper-register arpeggio resonance cleanly above human melody (+7..+22)
            sparkle_low = min(90, melody_pitch + 7)
            p_hi_root = _above(sparkle_low, root_pc, min(96, melody_pitch + 19))
            p_hi_fifth = _above(sparkle_low + 4, fifth_pc, min(98, melody_pitch + 24))
            for cand in (p_fifth, p_oct_mid, p_tenth, p_ninth, p_hi_root, p_hi_fifth):
                if cand is not None:
                    raw_pitches.append(cand)
        else:
            p_fifth = _above(max(43, bass_p + 7), fifth_pc, min(58, melody_ceiling))
            p_tenth = _above(max(48, bass_p + 15), third_pc, min(64, melody_ceiling))
            p_ninth = _above(50, ninth_pc, min(67, melody_ceiling))
            for cand in (p_fifth, p_tenth, p_ninth):
                if cand is not None:
                    raw_pitches.append(cand)

        safe_pitches = enforce_low_interval_limit(raw_pitches)
        if stage < 4:
            safe_pitches = [p for p in safe_pitches if p <= melody_ceiling]
        else:
            # In Stage 4 allow either below melody_ceiling or clearly above melody (+7+)
            safe_pitches = [p for p in safe_pitches if p <= melody_ceiling or p >= melody_pitch + 7]
        if not safe_pitches:
            safe_pitches = [max(28, min(46, bass_p))]

        notes_out: list[VoicedNote] = []
        time_scale = max(0.72, min(1.55, rubato_scale))
        dur_base = {1: 1.35, 2: 0.95, 3: 0.90, 4: 1.15, 5: 1.65}.get(stage, 1.0) * time_scale

        for idx, p in enumerate(safe_pitches):
            off_idx = min(idx, len(pat.arpeggio_offsets_s) - 1)
            delay = pat.arpeggio_offsets_s[off_idx] * time_scale
            weight = pat.velocity_weights[off_idx]
            role = "bass" if p < 48 else "accompaniment"
            vel = round(base_velocity * weight)
            if p > melody_pitch:
                # Upper cascade shimmer stays delicate behind singing melody
                vel = min(vel, max(28, base_velocity - 12))
            elif role == "accompaniment":
                vel = min(vel, max(26, base_velocity - 6))
            min_vel_stage = 26 if stage in (1, 5) else 24
            notes_out.append(
                VoicedNote(
                    pitch=p,
                    velocity=max(min_vel_stage, min(108, vel)),
                    delay_s=round(delay, 4),
                    duration_s=round(max(0.28, dur_base - delay * 0.4), 3),
                    role=role,
                )
            )
        return notes_out, pat

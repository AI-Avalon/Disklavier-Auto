"""Real-time monophonic melody analyzer: key/mode tracking, stabilized functional harmony, rubato, breath, motif repeat."""
from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass

PC_NAMES_SHARP = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
PC_NAMES_FLAT = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")

# VexFlow key signatures supported directly by the engraver
FLAT_KEY_PCS = {5, 10, 3, 8, 1, 6}  # F, Bb, Eb, Ab, Db, Gb (and relative minors Dm, Gm, Cm, Fm, Bbm)

MODE_PROFILES: dict[str, tuple[float, ...]] = {
    "major": (1.00, 0.04, 0.56, 0.04, 0.78, 0.52, 0.04, 0.90, 0.04, 0.58, 0.04, 0.62),
    "natural_minor": (1.00, 0.04, 0.56, 0.78, 0.04, 0.54, 0.04, 0.90, 0.58, 0.04, 0.56, 0.14),
    "harmonic_minor": (1.00, 0.04, 0.56, 0.78, 0.04, 0.54, 0.04, 0.90, 0.60, 0.04, 0.08, 0.66),
    "melodic_minor": (1.00, 0.04, 0.56, 0.78, 0.04, 0.54, 0.04, 0.90, 0.08, 0.54, 0.06, 0.64),
    "dorian": (1.00, 0.04, 0.58, 0.76, 0.04, 0.54, 0.04, 0.88, 0.06, 0.62, 0.56, 0.04),
    "lydian": (1.00, 0.04, 0.56, 0.04, 0.78, 0.04, 0.64, 0.90, 0.04, 0.58, 0.04, 0.62),
}

# Scale degree triads / 7th extensions in semitones above key tonic
MAJOR_FUNCTIONS: list[tuple[str, int, tuple[int, ...], str]] = [
    ("I", 0, (0, 4, 7, 11), "maj9"),
    ("ii", 2, (2, 5, 9, 0), "m7"),
    ("iii", 4, (4, 7, 11, 2), "m7"),
    ("IV", 5, (5, 9, 0, 4), "maj7"),
    ("V", 7, (7, 11, 2, 5), "7"),
    ("vi", 9, (9, 0, 4, 7), "m7"),
    ("VII", 11, (11, 2, 5, 9), "m7b5"),
    ("V/V", 2, (2, 6, 9, 0), "7"),
    ("V/vi", 4, (4, 8, 11, 2), "7"),
    ("bVI", 8, (8, 0, 3, 7), "maj7"),
    ("bVII", 10, (10, 2, 5, 9), "add9"),
    ("iv", 5, (5, 8, 0, 3), "m7"),
]

MINOR_FUNCTIONS: list[tuple[str, int, tuple[int, ...], str]] = [
    ("i", 0, (0, 3, 7, 10), "m9"),
    ("ii0", 2, (2, 5, 8, 0), "m7b5"),
    ("III", 3, (3, 7, 10, 2), "maj7"),
    ("iv", 5, (5, 8, 0, 3), "m7"),
    ("V", 7, (7, 11, 2, 5), "7"),
    ("v", 7, (7, 10, 2, 5), "m7"),
    ("VI", 8, (8, 0, 3, 7), "maj7"),
    ("VII", 10, (10, 2, 5, 9), "add9"),
    ("V/V", 2, (2, 6, 9, 0), "7"),
    ("V/iv", 0, (0, 4, 7, 10), "7"),
    ("I", 0, (0, 4, 7, 11), "maj9"),
]


@dataclass(slots=True)
class HumanMelodyNote:
    """Single observed human melody onset."""

    pitch: int
    velocity: int
    ts: float
    ioi_s: float = 0.5
    duration_s: float = 0.4


@dataclass(slots=True)
class MelodyAnalysis:
    """Real-time analytical state extracted from the human monophonic line."""

    pitch: int
    velocity: int
    ts: float
    tonic_pc: int
    mode: str
    key_label: str
    vex_key_sig: str
    roman_numeral: str
    chord_root_pc: int
    chord_quality: str
    chord_symbol: str
    chord_pcs: tuple[int, ...]
    estimated_bpm: float
    rubato_ratio: float
    is_breathing_gap: bool
    is_dense_passage: bool
    breath_duration_s: float
    motif_repeat_count: int
    motif_fingerprint: tuple[int, ...]
    melody_contour: int  # -1 falling, 0 static, +1 rising
    phrase_energy: float  # 0.0..1.0
    pitch_span: int
    notes_per_sec: float


def pitch_to_note_name(pitch: int, prefer_flat: bool = False) -> str:
    pc = pitch % 12
    octave = (pitch // 12) - 1
    names = PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP
    return f"{names[pc]}{octave}"


def pitch_to_vex_key(pitch: int, prefer_flat: bool = False) -> str:
    pc = pitch % 12
    octave = (pitch // 12) - 1
    vex_sharp = ("c", "c#", "d", "d#", "e", "f", "f#", "g", "g#", "a", "a#", "b")
    vex_flat = ("c", "db", "d", "eb", "e", "f", "gb", "g", "ab", "a", "bb", "b")
    name = (vex_flat if prefer_flat else vex_sharp)[pc]
    return f"{name}/{octave}"


def _quantize_interval(semitones: int) -> int:
    """Quantize melodic interval into contour classes for robust motif repeat recognition."""
    if semitones == 0:
        return 0
    sign = 1 if semitones > 0 else -1
    mag = abs(semitones)
    if mag <= 2:
        return sign * mag
    if mag <= 4:
        return sign * 3
    if mag <= 7:
        return sign * 5
    return sign * 8


class MelodyTracker:
    """Tracks human single-line melody with hysteresis-stabilized harmony and motif repeat counting."""

    def __init__(
        self,
        *,
        harmony_hysteresis_s: float = 0.55,
        breath_threshold_s: float = 0.60,
        decay_half_life_s: float = 2.4,
    ) -> None:
        self.harmony_hysteresis_s = harmony_hysteresis_s
        self.breath_threshold_s = breath_threshold_s
        self.decay_half_life_s = decay_half_life_s

        self._notes: deque[HumanMelodyNote] = deque(maxlen=64)
        self._iois: deque[float] = deque(maxlen=12)
        self._baseline_bpm: float = 76.0
        self._estimated_bpm: float = 76.0

        self._tonic_pc: int = 2  # D
        self._mode: str = "natural_minor"
        self._last_key_switch_ts: float = -999.0

        self._roman_numeral: str = "i"
        self._chord_root_pc: int = 2
        self._chord_quality: str = "m9"
        self._chord_pcs: tuple[int, ...] = (2, 5, 9, 0)
        self._last_chord_switch_ts: float = -999.0

        self._motif_history: list[tuple[float, tuple[int, ...], tuple[int, ...]]] = []
        self._last_motif_match_ts: float = -999.0
        self._active_motif_repeat: int = 1
        self._last_fingerprint: tuple[int, ...] = ()
        self._last_analysis: MelodyAnalysis | None = None

    def reset(self) -> None:
        self._notes.clear()
        self._iois.clear()
        self._baseline_bpm = 76.0
        self._estimated_bpm = 76.0
        self._tonic_pc = 2
        self._mode = "natural_minor"
        self._last_key_switch_ts = -999.0
        self._roman_numeral = "i"
        self._chord_root_pc = 2
        self._chord_quality = "m9"
        self._chord_pcs = (2, 5, 9, 0)
        self._last_chord_switch_ts = -999.0
        self._motif_history.clear()
        self._last_motif_match_ts = -999.0
        self._active_motif_repeat = 1
        self._last_fingerprint = ()
        self._last_analysis = None

    def _pc_histogram(self, now: float, half_life_s: float) -> list[float]:
        hist = [0.0] * 12
        for idx, n in enumerate(self._notes):
            dt = max(0.0, now - n.ts)
            decay = math.exp(-dt * math.log(2.0) / max(0.3, half_life_s))
            # Accent weight: longer notes / strong-IOI notes / higher velocity weigh more than passing notes
            dur_weight = 0.75 + min(1.5, n.duration_s * 1.1)
            vel_weight = 0.65 + 0.55 * (n.velocity / 127.0)
            recency_boost = 1.25 if idx == len(self._notes) - 1 else 1.0
            hist[n.pitch % 12] += decay * dur_weight * vel_weight * recency_boost
        return hist

    def _estimate_key(self, now: float) -> tuple[int, str]:
        if len(self._notes) < 2:
            # Anchor initial tonic gently to first melody note (minor if flat-leaning or neutral)
            first_pc = self._notes[0].pitch % 12 if self._notes else 2
            return first_pc, "natural_minor"

        hist_short = self._pc_histogram(now, self.decay_half_life_s)
        hist_long = self._pc_histogram(now, self.decay_half_life_s * 3.0)
        hist = [0.65 * s + 0.35 * l_val for s, l_val in zip(hist_short, hist_long)]

        best_score = -1e9
        best_tonic = self._tonic_pc
        best_mode = self._mode
        current_score = -1e9

        first_pc = self._notes[0].pitch % 12
        latest_pc = self._notes[-1].pitch % 12

        for tonic in range(12):
            for mode, prof in MODE_PROFILES.items():
                score = 0.0
                for pc_idx, w in enumerate(hist):
                    rel = (pc_idx - tonic) % 12
                    score += w * prof[rel]
                # Gentle tonic anchoring to opening / phrase-resting pitch
                if tonic == first_pc:
                    score += 0.22
                if tonic == latest_pc and self._notes[-1].ioi_s >= self.breath_threshold_s:
                    score += 0.32
                if mode in ("major", "natural_minor", "harmonic_minor"):
                    score += 0.06

                if tonic == self._tonic_pc and mode == self._mode:
                    current_score = score
                if score > best_score:
                    best_score = score
                    best_tonic = tonic
                    best_mode = mode

        # Key hysteresis: only switch key when evidence clearly exceeds current key
        if (best_tonic != self._tonic_pc or best_mode != self._mode) and (
            (now - self._last_key_switch_ts) < 1.6 or best_score < current_score * 1.12
        ):
            return self._tonic_pc, self._mode

        if best_tonic != self._tonic_pc or best_mode != self._mode:
            self._last_key_switch_ts = now
        return best_tonic, best_mode

    def _estimate_harmony(self, now: float, tonic: int, mode: str) -> tuple[str, int, str, tuple[int, ...]]:
        is_minor = mode in ("natural_minor", "harmonic_minor", "melodic_minor", "dorian")
        catalog = MINOR_FUNCTIONS if is_minor else MAJOR_FUNCTIONS
        hist = self._pc_histogram(now, half_life_s=1.35)
        latest_pc = self._notes[-1].pitch % 12

        best_score = -1e9
        best_entry = catalog[0]
        current_score = -1e9

        for entry in catalog:
            roman, rel_root, rel_tones, qual = entry
            abs_root = (tonic + rel_root) % 12
            abs_tones = tuple((tonic + t) % 12 for t in rel_tones)

            score = 0.0
            for pc_idx, w in enumerate(hist):
                if pc_idx == abs_root:
                    score += w * 1.25
                elif pc_idx == abs_tones[1]:  # 3rd
                    score += w * 1.15
                elif pc_idx == abs_tones[2]:  # 5th
                    score += w * 0.92
                elif pc_idx == abs_tones[3]:  # 7th/9th color
                    score += w * 0.62
                else:
                    score -= w * 0.45

            # Bonus if latest note is a core chord tone (root, 3rd, 5th)
            if latest_pc in abs_tones[:3]:
                score += 0.45
            if roman in ("i", "I", "iv", "IV", "V", "vi", "VI"):
                score += 0.14

            if roman == self._roman_numeral and abs_root == self._chord_root_pc:
                current_score = score
            if score > best_score:
                best_score = score
                best_entry = entry

        roman, rel_root, rel_tones, qual = best_entry
        abs_root = (tonic + rel_root) % 12
        abs_tones = tuple((tonic + t) % 12 for t in rel_tones)

        # Hysteresis: avoid fluttering on short passing tones
        is_same = roman == self._roman_numeral and abs_root == self._chord_root_pc
        if not is_same:
            dt_chord = now - self._last_chord_switch_ts
            latest_clash = latest_pc not in self._chord_pcs
            # Allow switch earlier only if hysteresis elapsed OR strong long note clashes cleanly
            strong_beat_override = self._notes[-1].ioi_s >= 0.65 and latest_clash and best_score > current_score * 1.18
            if dt_chord < self.harmony_hysteresis_s and not strong_beat_override:
                return self._roman_numeral, self._chord_root_pc, self._chord_quality, self._chord_pcs
            if best_score < current_score * 1.06 and dt_chord < 1.2:
                return self._roman_numeral, self._chord_root_pc, self._chord_quality, self._chord_pcs
            self._last_chord_switch_ts = now

        return roman, abs_root, qual, abs_tones

    def _update_motif_repeats(self, now: float) -> tuple[int, tuple[int, ...]]:
        if len(self._notes) < 5:
            return self._active_motif_repeat, self._last_fingerprint

        recent = list(self._notes)[-5:]
        raw_intervals = tuple(recent[i + 1].pitch - recent[i].pitch for i in range(len(recent) - 1))
        fp = tuple(_quantize_interval(iv) for iv in raw_intervals)

        if all(x == 0 for x in fp):
            return self._active_motif_repeat, fp

        # Check similarity against prior recorded motif windows separated by >= 1.2s
        matched_count = 1
        for prev_ts, prev_raw, prev_fp in self._motif_history:
            if (now - prev_ts) < 1.2:
                continue
            exact_fp = sum(1 for a, b in zip(fp, prev_fp) if a == b) / len(fp)
            close_raw = sum(1 for a, b in zip(raw_intervals, prev_raw) if abs(a - b) <= 1) / len(raw_intervals)
            sim = 0.55 * exact_fp + 0.45 * close_raw
            if sim >= 0.75:
                matched_count += 1

        if matched_count > 1 and (now - self._last_motif_match_ts) >= 1.2:
            self._active_motif_repeat = max(self._active_motif_repeat + 1, matched_count)
            self._last_motif_match_ts = now
            self._motif_history.append((now, raw_intervals, fp))
        elif not self._motif_history or (now - self._motif_history[-1][0]) >= 0.8:
            self._motif_history.append((now, raw_intervals, fp))
            if len(self._motif_history) > 48:
                self._motif_history.pop(0)

        self._last_fingerprint = fp
        return self._active_motif_repeat, fp

    def _format_key_info(self, tonic: int, mode: str) -> tuple[str, str]:
        prefer_flat = tonic in FLAT_KEY_PCS or mode in ("natural_minor", "harmonic_minor", "dorian")
        names = PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP
        tonic_name = names[tonic]
        is_minor = mode in ("natural_minor", "harmonic_minor", "melodic_minor", "dorian")
        mode_labels = {
            "major": "Major",
            "natural_minor": "Minor",
            "harmonic_minor": "Harmonic Minor",
            "melodic_minor": "Melodic Minor",
            "dorian": "Dorian",
            "lydian": "Lydian",
        }
        key_label = f"{tonic_name} {mode_labels.get(mode, mode)}"

        # Map to VexFlow key signatures cleanly
        vex_major = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")
        vex_minor = ("Cm", "Bbm", "Dm", "Ebm", "Em", "Fm", "F#m", "Gm", "G#m", "Am", "Bbm", "Bm")
        vex_sig = vex_minor[tonic] if is_minor else vex_major[tonic]
        # Ensure VexFlow supported keys (map rare keys to enharmonic/closest valid Vex signature)
        valid_vex = {"C", "Am", "F", "Dm", "Bb", "Gm", "Eb", "Cm", "G", "Em", "D", "Bm", "A", "F#m", "E", "C#m"}
        if vex_sig not in valid_vex:
            vex_sig = "Am" if is_minor else "C"
        return key_label, vex_sig

    def latest_analysis(self) -> MelodyAnalysis | None:
        """Return the most recent MelodyAnalysis without mutating tracker state."""
        return self._last_analysis

    def ingest_note(
        self,
        pitch: int,
        velocity: int,
        ts: float,
        duration_s: float = 0.45,
    ) -> MelodyAnalysis:
        """Ingest one human monophonic melody note and return updated musical analysis."""
        prev_note = self._notes[-1] if self._notes else None
        ioi_s = max(0.08, min(3.5, ts - prev_note.ts)) if prev_note is not None else 0.55

        if prev_note is not None:
            # Update previous note's effective duration from observed IOI if longer
            prev_note.duration_s = max(prev_note.duration_s, min(ioi_s, 2.5))
            if 0.14 <= ioi_s <= 1.8:
                self._iois.append(ioi_s)
                sorted_iois = sorted(self._iois)
                median_ioi = sorted_iois[len(sorted_iois) // 2]
                instant_bpm = max(42.0, min(168.0, 60.0 / max(0.18, median_ioi)))
                self._estimated_bpm = 0.72 * self._estimated_bpm + 0.28 * instant_bpm
                if len(self._notes) == 4:
                    self._baseline_bpm = self._estimated_bpm

        self._notes.append(HumanMelodyNote(pitch=pitch, velocity=velocity, ts=ts, ioi_s=ioi_s, duration_s=duration_s))

        self._tonic_pc, self._mode = self._estimate_key(ts)
        self._roman_numeral, self._chord_root_pc, self._chord_quality, self._chord_pcs = self._estimate_harmony(
            ts, self._tonic_pc, self._mode
        )
        repeat_count, fp = self._update_motif_repeats(ts)
        key_label, vex_sig = self._format_key_info(self._tonic_pc, self._mode)

        prefer_flat = self._tonic_pc in FLAT_KEY_PCS or "minor" in self._mode
        root_name = (PC_NAMES_FLAT if prefer_flat else PC_NAMES_SHARP)[self._chord_root_pc]
        chord_symbol = f"{root_name}{self._chord_quality}"

        # Breath & density detection
        breath_dur = max(duration_s, ioi_s if prev_note is not None else duration_s)
        recent_4 = list(self._notes)[-4:]
        if len(recent_4) >= 3:
            span_t = max(0.2, recent_4[-1].ts - recent_4[0].ts)
            notes_per_sec = (len(recent_4) - 1) / span_t
        else:
            notes_per_sec = 1.5

        is_breathing = duration_s >= self.breath_threshold_s or ioi_s >= self.breath_threshold_s
        is_dense = (notes_per_sec >= 2.8) and not is_breathing

        contour = 0
        if prev_note is not None:
            if pitch > prev_note.pitch:
                contour = 1
            elif pitch < prev_note.pitch:
                contour = -1

        # Phrase energy (0.0..1.0) from velocity, register, density, and motif repetition
        recent_vels = [n.velocity for n in list(self._notes)[-6:]]
        avg_vel = sum(recent_vels) / len(recent_vels)
        vel_norm = max(0.0, min(1.0, (avg_vel - 36.0) / 58.0))
        all_pitches = [n.pitch for n in list(self._notes)[-12:]]
        pitch_span = max(all_pitches) - min(all_pitches) if all_pitches else 0
        high_reg_boost = max(0.0, min(1.0, (max(all_pitches) - 67) / 14.0))
        repeat_boost = min(0.28, max(0, repeat_count - 1) * 0.12)
        density_boost = min(0.18, max(0.0, (notes_per_sec - 1.5) * 0.06))
        phrase_energy = max(0.0, min(1.0, 0.54 * vel_norm + 0.26 * high_reg_boost + repeat_boost + density_boost))

        rubato_ratio = round(self._estimated_bpm / max(40.0, self._baseline_bpm), 3)

        analysis = MelodyAnalysis(
            pitch=pitch,
            velocity=velocity,
            ts=ts,
            tonic_pc=self._tonic_pc,
            mode=self._mode,
            key_label=key_label,
            vex_key_sig=vex_sig,
            roman_numeral=self._roman_numeral,
            chord_root_pc=self._chord_root_pc,
            chord_quality=self._chord_quality,
            chord_symbol=chord_symbol,
            chord_pcs=self._chord_pcs,
            estimated_bpm=round(self._estimated_bpm, 1),
            rubato_ratio=rubato_ratio,
            is_breathing_gap=is_breathing,
            is_dense_passage=is_dense,
            breath_duration_s=round(breath_dur, 3),
            motif_repeat_count=repeat_count,
            motif_fingerprint=fp,
            melody_contour=contour,
            phrase_energy=round(phrase_energy, 3),
            pitch_span=pitch_span,
            notes_per_sec=round(notes_per_sec, 2),
        )
        self._last_analysis = analysis
        return analysis

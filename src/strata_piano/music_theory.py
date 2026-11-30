"""Classical music theory, enharmonic spelling, motif repetition tracking, and dissonance resolution."""
from __future__ import annotations

import time
from collections import deque
from dataclasses import dataclass

from strata_piano.logic_validator import MemoContext, build_factual_memo
from strata_piano.schemas import (
    HarmonicChordStep,
    HarmonicField,
    LayerVoiceAllocation,
    PedalDirective,
)

SHARP_NAMES = ("C", "C#", "D", "D#", "E", "F", "F#", "G", "G#", "A", "A#", "B")
FLAT_NAMES = ("C", "Db", "D", "Eb", "E", "F", "Gb", "G", "Ab", "A", "Bb", "B")

FLAT_KEYS = {"F", "Dm", "Bb", "Gm", "Eb", "Cm", "Ab", "Fm", "Db", "Bbm", "Gb", "Ebm", "Cb", "Abm"}

KEY_SPECS: dict[str, dict] = {
    "Dm": {
        "vex_key": "Dm",
        "mode": "minor",
        "tonic_pc": 2,
        "scale_pcs": [2, 4, 5, 7, 9, 10, 0],
        "prefer_flats": True,
    },
    "F": {
        "vex_key": "F",
        "mode": "major",
        "tonic_pc": 5,
        "scale_pcs": [5, 7, 9, 10, 0, 2, 4],
        "prefer_flats": True,
    },
    "Cm": {
        "vex_key": "Cm",
        "mode": "minor",
        "tonic_pc": 0,
        "scale_pcs": [0, 2, 3, 5, 7, 8, 10],
        "prefer_flats": True,
    },
    "Eb": {
        "vex_key": "Eb",
        "mode": "major",
        "tonic_pc": 3,
        "scale_pcs": [3, 5, 7, 8, 10, 0, 2],
        "prefer_flats": True,
    },
    "Gm": {
        "vex_key": "Gm",
        "mode": "minor",
        "tonic_pc": 7,
        "scale_pcs": [7, 9, 10, 0, 2, 3, 5],
        "prefer_flats": True,
    },
    "Am": {
        "vex_key": "Am",
        "mode": "minor",
        "tonic_pc": 9,
        "scale_pcs": [9, 11, 0, 2, 4, 5, 7],
        "prefer_flats": False,
    },
    "C": {
        "vex_key": "C",
        "mode": "major",
        "tonic_pc": 0,
        "scale_pcs": [0, 2, 4, 5, 7, 9, 11],
        "prefer_flats": False,
    },
    "G": {
        "vex_key": "G",
        "mode": "major",
        "tonic_pc": 7,
        "scale_pcs": [7, 9, 11, 0, 2, 4, 6],
        "prefer_flats": False,
    },
    "Em": {
        "vex_key": "Em",
        "mode": "minor",
        "tonic_pc": 4,
        "scale_pcs": [4, 6, 7, 9, 11, 0, 2],
        "prefer_flats": False,
    },
    "D": {
        "vex_key": "D",
        "mode": "major",
        "tonic_pc": 2,
        "scale_pcs": [2, 4, 6, 7, 9, 11, 1],
        "prefer_flats": False,
    },
}


def spell_pitch(midi_pitch: int, tonality: str = "Dm") -> tuple[str, str]:
    """Return (readable_name, vexflow_key) with tonality-appropriate enharmonic spelling."""
    p = max(21, min(108, int(midi_pitch)))
    pc = p % 12
    octave = (p // 12) - 1
    spec = KEY_SPECS.get(tonality, KEY_SPECS["Dm"])
    prefer_flats = spec["prefer_flats"] or (tonality in FLAT_KEYS)

    # Minor dominant leading tone uses sharp (e.g. C# in Dm, B natural in Cm)
    if tonality == "Dm" and pc == 1:
        name = "C#"
    elif tonality == "Gm" and pc == 6:
        name = "F#"
    elif tonality == "Cm" and pc == 11:
        name = "B"
    elif tonality == "Am" and pc == 8:
        name = "G#"
    elif prefer_flats:
        name = FLAT_NAMES[pc]
    else:
        name = SHARP_NAMES[pc]

    return f"{name}{octave}", f"{name.lower()}/{octave}"


def interval_label_ja(prev_pitch: int | None, curr_pitch: int) -> str:
    """Return concise factual Japanese interval label."""
    if prev_pitch is None:
        return "開始音"
    diff = curr_pitch - prev_pitch
    if diff == 0:
        return "同音反復"
    direction = "上行" if diff > 0 else "下行"
    semis = abs(diff)
    names = {
        1: "短2度",
        2: "長2度",
        3: "短3度",
        4: "長3度",
        5: "完全4度",
        6: "増4度",
        7: "完全5度",
        8: "短6度",
        9: "長6度",
        10: "短7度",
        11: "長7度",
        12: "オクターブ",
    }
    label = names.get(semis, f"{semis}半音")
    return f"{label}{direction}"


def estimate_tonality(pitches: list[int], default_tonality: str = "Dm") -> str:
    """Estimate best matching tonality from recent monophonic pitch window."""
    if len(pitches) < 3:
        return default_tonality
    pcs = [p % 12 for p in pitches[-16:]]
    last_pc = pcs[-1]
    first_pc = pcs[0]
    best_key = default_tonality
    best_score = -999.0
    for key_name, spec in KEY_SPECS.items():
        scale = set(spec["scale_pcs"])
        in_scale = sum(1.0 for pc in pcs if pc in scale)
        tonic_bonus = 1.6 if last_pc == spec["tonic_pc"] else (0.9 if first_pc == spec["tonic_pc"] else 0.0)
        dominant_pc = (spec["tonic_pc"] + 7) % 12
        dom_bonus = 0.6 if dominant_pc in pcs else 0.0
        score = in_scale + tonic_bonus + dom_bonus
        if score > best_score:
            best_score = score
            best_key = key_name
    return best_key


class MotifRepetitionTracker:
    """Detects melodic phrase repetitions to evolve harmonic color across passes 1..4."""

    def __init__(self, max_history: int = 48) -> None:
        self._pitches: deque[int] = deque(maxlen=max_history)
        self._seen_signatures: list[tuple[int, ...]] = []
        self.repetition_pass: int = 1
        self._notes_since_bump: int = 0

    def reset(self) -> None:
        self._pitches.clear()
        self._seen_signatures.clear()
        self.repetition_pass = 1
        self._notes_since_bump = 0

    def push_pitch(self, pitch: int) -> int:
        self._pitches.append(int(pitch))
        self._notes_since_bump += 1
        if len(self._pitches) >= 6 and self._notes_since_bump >= 6:
            tail = list(self._pitches)[-6:]
            intervals = tuple(tail[i + 1] - tail[i] for i in range(5))
            # Check similarity against earlier distinct phrase windows
            matched = False
            for sig in self._seen_signatures:
                exact_or_near = sum(1 for a, b in zip(sig, intervals) if abs(a - b) <= 1)
                if exact_or_near >= 4:
                    matched = True
                    break
            if matched:
                self.repetition_pass = min(4, self.repetition_pass + 1)
                self._notes_since_bump = 0
            elif len(self._pitches) % 6 == 0:
                self._seen_signatures.append(intervals)
                if len(self._seen_signatures) > 8:
                    self._seen_signatures.pop(0)
        return self.repetition_pass


def _chord_step(roman: str, symbol: str, root_pc: int, intervals: list[int], bass_oct: int = 2, susp: str = "") -> HarmonicChordStep:
    pcs = [(root_pc + iv) % 12 for iv in intervals]
    bass_pitch = 12 * (bass_oct + 1) + root_pc
    while bass_pitch < 34:
        bass_pitch += 12
    while bass_pitch > 50:
        bass_pitch -= 12
    return HarmonicChordStep(
        roman=roman,
        symbol=symbol,
        root_pc=root_pc % 12,
        chord_pcs=pcs,
        bass_pitch=bass_pitch,
        suspension_degree=susp,
    )


def _progressions_for_tonality(tonality: str, repetition_pass: int) -> list[HarmonicChordStep]:
    """Generate rich 4-chord harmonic cycles tailored by key and repetition pass."""
    spec = KEY_SPECS.get(tonality, KEY_SPECS["Dm"])
    t = spec["tonic_pc"]
    is_minor = spec["mode"] == "minor"

    def pc_name(pc: int) -> str:
        return (FLAT_NAMES if spec["prefer_flats"] else SHARP_NAMES)[pc % 12]

    if is_minor:
        i_root, ii_root, iii_root, iv_root, v_root, vi_root = (
            t,
            (t + 2) % 12,
            (t + 3) % 12,
            (t + 5) % 12,
            (t + 7) % 12,
            (t + 8) % 12,
        )
        if repetition_pass <= 1:
            return [
                _chord_step("i(open5)", f"{pc_name(i_root)}m(no3)", i_root, [0, 7], 2),
                _chord_step("iv", f"{pc_name(iv_root)}m", iv_root, [0, 3, 7], 2),
                _chord_step("V", f"{pc_name(v_root)}", v_root, [0, 4, 7], 2),
                _chord_step("i", f"{pc_name(i_root)}m", i_root, [0, 3, 7], 2),
            ]
        if repetition_pass == 2:
            return [
                _chord_step("VI", f"{pc_name(vi_root)}maj7", vi_root, [0, 4, 7, 11], 2),
                _chord_step("iiø7", f"{pc_name(ii_root)}m7b5", ii_root, [0, 3, 6, 10], 2, "4-3"),
                _chord_step("V7", f"{pc_name(v_root)}7", v_root, [0, 4, 7, 10], 2, "4-3"),
                _chord_step("i9", f"{pc_name(i_root)}m9", i_root, [0, 3, 7, 2], 2),
            ]
        if repetition_pass == 3:
            v_of_v = (v_root + 7) % 12
            return [
                _chord_step("III", f"{pc_name(iii_root)}maj7", iii_root, [0, 4, 7, 11], 2),
                _chord_step("V/V", f"{pc_name(v_of_v)}7", v_of_v, [0, 4, 7, 10], 2, "9-8"),
                _chord_step("V7b9", f"{pc_name(v_root)}7b9", v_root, [0, 4, 7, 10, 1], 2, "7-6"),
                _chord_step("VI", f"{pc_name(vi_root)}maj7", vi_root, [0, 4, 7, 11], 2),
            ]
        return [
            _chord_step("iv6", f"{pc_name(iv_root)}m6", iv_root, [0, 3, 7, 9], 2),
            _chord_step("i6/4", f"{pc_name(i_root)}m/{pc_name(v_root)}", v_root, [0, 5, 8], 2, "4-3"),
            _chord_step("V7(4-3)", f"{pc_name(v_root)}7sus4", v_root, [0, 5, 7, 10], 2, "4-3"),
            _chord_step("I(Picardy)", f"{pc_name(i_root)}add9", i_root, [0, 4, 7, 2], 2),
        ]

    # Major keys
    i_root, ii_root, iii_root, iv_root, v_root, vi_root = (
        t,
        (t + 2) % 12,
        (t + 4) % 12,
        (t + 5) % 12,
        (t + 7) % 12,
        (t + 9) % 12,
    )
    if repetition_pass <= 1:
        return [
            _chord_step("I(open5)", f"{pc_name(i_root)}add9", i_root, [0, 7, 2], 2),
            _chord_step("IV", f"{pc_name(iv_root)}maj7", iv_root, [0, 4, 7, 11], 2),
            _chord_step("V", f"{pc_name(v_root)}", v_root, [0, 4, 7], 2),
            _chord_step("I", f"{pc_name(i_root)}", i_root, [0, 4, 7], 2),
        ]
    if repetition_pass == 2:
        return [
            _chord_step("vi7", f"{pc_name(vi_root)}m7", vi_root, [0, 3, 7, 10], 2),
            _chord_step("ii9", f"{pc_name(ii_root)}m9", ii_root, [0, 3, 7, 2], 2, "9-8"),
            _chord_step("V7", f"{pc_name(v_root)}7", v_root, [0, 4, 7, 10], 2, "4-3"),
            _chord_step("Imaj7", f"{pc_name(i_root)}maj7", i_root, [0, 4, 7, 11], 2),
        ]
    if repetition_pass == 3:
        v_of_vi = (vi_root + 7) % 12
        return [
            _chord_step("iii7", f"{pc_name(iii_root)}m7", iii_root, [0, 3, 7, 10], 2),
            _chord_step("V/vi", f"{pc_name(v_of_vi)}7", v_of_vi, [0, 4, 7, 10], 2, "7-6"),
            _chord_step("IVmaj7", f"{pc_name(iv_root)}maj7", iv_root, [0, 4, 7, 11], 2),
            _chord_step("V9", f"{pc_name(v_root)}9", v_root, [0, 4, 7, 10, 2], 2, "4-3"),
        ]
    return [
        _chord_step("IV6", f"{pc_name(iv_root)}maj7", iv_root, [0, 4, 7, 11], 2),
        _chord_step("I6/4", f"{pc_name(i_root)}/{pc_name(v_root)}", v_root, [0, 5, 9], 2, "4-3"),
        _chord_step("V13", f"{pc_name(v_root)}13", v_root, [0, 4, 10, 9], 2, "4-3"),
        _chord_step("Iadd9", f"{pc_name(i_root)}add9", i_root, [0, 4, 7, 2], 2),
    ]


def _pick_chord_step_for_pitch(progression: list[HarmonicChordStep], human_pc: int, note_count: int) -> int:
    """Choose the progression step that supports the human melody pitch without clashes."""
    base_idx = (note_count // 2) % len(progression)
    best_idx = base_idx
    best_score = -999.0
    for idx, step in enumerate(progression):
        score = 0.0
        if human_pc in step.chord_pcs:
            score += 3.0
        if human_pc == step.root_pc:
            score += 0.8
        # Slight penalty for semitone clash against root or chord tone
        if any(abs((human_pc - pc) % 12) in (1, 11) for pc in step.chord_pcs):
            score -= 2.5
        if idx == base_idx:
            score += 0.6
        if score > best_score:
            best_score = score
            best_idx = idx
    return best_idx


def resolve_dissonance(
    candidate_pitch: int,
    human_pitch: int,
    chord_pcs: list[int],
    lower_bound: int,
    upper_bound: int,
    allow_prepared_suspension: bool = False,
) -> tuple[int, bool]:
    """Slide any candidate voice away from harsh minor-2nd/major-7th collisions with the human note."""
    cand = max(lower_bound, min(upper_bound, int(candidate_pitch)))
    diff = abs(cand - int(human_pitch))
    pc_diff = diff % 12

    is_harsh = diff in (1, 2, 11, 13) or pc_diff in (1, 11)
    if allow_prepared_suspension and diff in (2, 5, 11):
        # Allow consonant 4th/9th suspension preparation when explicitly scheduled to resolve
        if pc_diff not in (1, 11):
            return cand, False
    if not is_harsh:
        return cand, False

    best_pitch = cand
    best_cost = 999.0
    valid_pcs = set(chord_pcs) if chord_pcs else {human_pitch % 12, (human_pitch + 7) % 12}
    for offset in range(-7, 8):
        if offset == 0:
            continue
        p = cand + offset
        if not (lower_bound <= p <= upper_bound):
            continue
        d = abs(p - human_pitch)
        pcd = d % 12
        if d in (1, 2, 11, 13) or pcd in (1, 11):
            continue
        if (p % 12) in valid_pcs:
            cost = abs(offset) + (0.0 if p != human_pitch else 4.0)
            if cost < best_cost:
                best_cost = cost
                best_pitch = p

    if best_cost < 999.0:
        return best_pitch, True

    # Safe fallback: octave + fifth or octave
    for alt in (human_pitch - 12, human_pitch - 17, human_pitch + 7, human_pitch - 5):
        if lower_bound <= alt <= upper_bound and abs(alt - human_pitch) % 12 not in (1, 11):
            return alt, True
    return cand, False


@dataclass(slots=True)
class TheoryDirector:
    """Deterministic classical harmonic & contrapuntal director for instant failover & baseline framing."""

    def build_field(
        self,
        recent_pitches: list[int],
        repetition_pass: int,
        note_count: int,
        mean_velocity: float,
        preferred_tonality: str | None = None,
        enable_una_corda: bool = True,
    ) -> HarmonicField:
        tonality = preferred_tonality or estimate_tonality(recent_pitches, default_tonality="Dm")
        spec = KEY_SPECS.get(tonality, KEY_SPECS["Dm"])
        progression = _progressions_for_tonality(tonality, repetition_pass)

        last_pitch = recent_pitches[-1] if recent_pitches else 62
        prev_pitch = recent_pitches[-2] if len(recent_pitches) >= 2 else None
        active_idx = _pick_chord_step_for_pitch(progression, last_pitch % 12, note_count)
        chord = progression[active_idx]

        # Voice allocation evolves across repetition passes
        if repetition_pass <= 1:
            alloc = LayerVoiceAllocation(
                bass_anchor_density=0.80,
                inner_arpeggio_density=0.55,
                counterpoint_obligato_density=0.35,
                upper_resonance_density=0.15,
                motion_mode="contrary",
                suspension_pattern="",
            )
            damper_t = 44
            una_t = 0
            pedal_ja = "透明な5度配置を保つためCC#64は44の浅い踏み込みに留める。"
            rej_ja = "中域密集3度は主旋律倍音と濁るため棄却。"
        elif repetition_pass == 2:
            alloc = LayerVoiceAllocation(
                bass_anchor_density=0.90,
                inner_arpeggio_density=0.82,
                counterpoint_obligato_density=0.65,
                upper_resonance_density=0.40,
                motion_mode="contrary",
                suspension_pattern="4-3",
            )
            damper_t = 64
            una_t = 28 if enable_una_corda else 0
            pedal_ja = "代理和音の交代ごとにCC#64を踏み替え、CC#67=28で内声を馴染ませる。"
            rej_ja = "1回目と同じ根音反復は停滞するため棄却。"
        elif repetition_pass == 3:
            alloc = LayerVoiceAllocation(
                bass_anchor_density=0.95,
                inner_arpeggio_density=0.88,
                counterpoint_obligato_density=0.90,
                upper_resonance_density=0.72,
                motion_mode="canon_delay",
                suspension_pattern="9-8",
            )
            damper_t = 74
            una_t = 18 if enable_una_corda else 0
            pedal_ja = "対旋律カノンと転調のため和音交代時にCC#64=74で深めに支える。"
            rej_ja = "並進行の重複配置は対旋律の独立性を損なうため棄却。"
        else:
            alloc = LayerVoiceAllocation(
                bass_anchor_density=0.72,
                inner_arpeggio_density=0.50,
                counterpoint_obligato_density=0.60,
                upper_resonance_density=0.30,
                motion_mode="oblique",
                suspension_pattern="4-3",
            )
            damper_t = 46
            una_t = 90 if enable_una_corda else 0
            pedal_ja = "終止に向けて左ペダルCC#67=90を踏み込み倍音を抑える。"
            rej_ja = "低音厚重積は終止の静謐さを塞ぐため棄却。"

        if mean_velocity < 46 and enable_una_corda and repetition_pass < 4:
            una_t = max(una_t, 52)

        human_name, _ = spell_pitch(last_pitch, tonality)
        bass_name, _ = spell_pitch(chord.bass_pitch, tonality)
        upper_pc = chord.chord_pcs[min(2, len(chord.chord_pcs) - 1)]
        upper_pitch = 60 + upper_pc
        if upper_pitch <= last_pitch + 2:
            upper_pitch += 12
        upper_name, _ = spell_pitch(upper_pitch, tonality)

        memo, clean_rej = build_factual_memo(
            MemoContext(
                human_note_name=human_name,
                interval_label_ja=interval_label_ja(prev_pitch, last_pitch),
                chord_symbol=chord.symbol,
                bass_note_name=bass_name,
                upper_note_name=upper_name,
                damper_cc64=damper_t,
                una_corda_cc67=una_t,
                repetition_pass=repetition_pass,
                rejected_reason_ja=rej_ja,
            )
        )

        return HarmonicField(
            tonality=tonality,
            key_signature=spec["vex_key"],
            mode=spec["mode"],
            repetition_pass=repetition_pass,
            progression=progression,
            active_step_idx=active_idx,
            voice_allocation=alloc,
            pedal=PedalDirective(
                damper_target=damper_t,
                una_corda_target=una_t,
                repedal_on_chord_change=True,
                pedal_note_ja=pedal_ja,
            ),
            analysis_ja=memo,
            rejected_option_ja=clean_rej,
            source_backend="theory_director",
            inference_ms=0.2,
            tokens_per_sec=0.0,
            think_excerpt="",
            updated_ts=time.monotonic(),
        )

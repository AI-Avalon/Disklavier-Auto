"""
Dynamic Harmonic Field & Layer Orchestration Blueprint (`src/parallel/harmonic_field.py`).

Immutable snapshot published asynchronously by the Deep Loop (LLM Musical Director)
and read lock-free in O(1) by the Fast Loop (< 15ms Simultaneous Layering Engine).
"""

from __future__ import annotations

import time
from typing import Any, Dict, List, Literal, Tuple

from pydantic import BaseModel, Field

from src.stage.harmonic_beauty_realizer import (
    TONALITY_SPECS,
    parse_chord_symbol,
)


EvolutionStage = Literal[
    "stage1_transparent_fifth",
    "stage2_reharmonized_inner",
    "stage3_contrapuntal_climax",
    "stage4_una_corda_dissolve",
]

EVOLUTION_LABELS_JA: Dict[str, str] = {
    "stage1_transparent_fifth": "第1層: 透明な五度と低音支え",
    "stage2_reharmonized_inner": "第2層: 借用和音リハーモナイズと内声開離",
    "stage3_contrapuntal_climax": "第3層: 半音階内声と反行オブリガート高揚",
    "stage4_una_corda_dissolve": "終章: ウナ・コルダ余韻と掛留解決",
}

TONALITY_JA_MAP: Dict[str, str] = {
    k: str(v.get("ja", k)) for k, v in TONALITY_SPECS.items()
}


class LayerOrchestrationPlan(BaseModel):
    """Per-layer activity density (0.0..1.0) and contrapuntal behavior."""

    bass_anchor_density: float = Field(default=0.72, ge=0.0, le=1.0)
    inner_harmony_density: float = Field(default=0.25, ge=0.0, le=1.0)
    counterpoint_obligato_density: float = Field(default=0.0, ge=0.0, le=1.0)
    upper_resonance_density: float = Field(default=0.10, ge=0.0, le=1.0)
    motion_style: Literal[
        "contrary",
        "oblique",
        "suspension_resolve",
        "pedal_point",
        "imitative_obligato",
    ] = "oblique"
    voicing_spread: Literal[
        "open_5th_10th",
        "warm_3rd_6th",
        "quartal_9th",
        "polyphonic_4voice",
        "coda_halo",
    ] = "open_5th_10th"


class PedalPolicy(BaseModel):
    """Continuous Damper (CC#64) & Una Corda (CC#67) performance policy."""

    damper_cc64_depth: int = Field(default=62, ge=0, le=127)
    repedal_on_chord_change: bool = True
    una_corda_cc67_depth: int = Field(default=28, ge=0, le=127)
    strategy: Literal[
        "transparent_half",
        "repedal_sync",
        "resonant_bloom",
        "una_corda_veil",
    ] = "transparent_half"


def build_pitch_gravity_map(
    chord_symbol: str,
    tonality: str,
    evolution_stage: str,
) -> Dict[int, Dict[str, List[int]]]:
    """
    Precomputes an O(1) lookup table indexed by human melody pitch-class (0..11).
    Ensures zero accidental minor-2nd clashes while favoring open 5ths, 10ths, 6ths,
    and extensions (9th/11th/add6/sus4) matched to the current harmonic field.
    """
    spec = parse_chord_symbol(chord_symbol, tonality=tonality)
    ton_spec = TONALITY_SPECS.get(tonality, TONALITY_SPECS["D_minor"])
    tonic_pc = int(ton_spec["tonic_pc"])
    scale_pcs = [(tonic_pc + iv) % 12 for iv in ton_spec["intervals"]]

    chord_tones = list(spec.core_pcs) or [spec.root_pc, (spec.root_pc + 7) % 12]
    color_tones = [pc for pc in spec.color_pcs if pc not in chord_tones]
    bass_pc = int(spec.bass_pc)
    root_pc = int(spec.root_pc)
    fifth_pc = (root_pc + 7) % 12

    gravity: Dict[int, Dict[str, List[int]]] = {}
    for h_pc in range(12):
        # Avoid minor-2nd / major-7th harsh rub against the active human melody note
        safe_chord = [
            pc for pc in chord_tones
            if (pc - h_pc) % 12 not in (1, 11)
        ]
        if not safe_chord:
            safe_chord = [(h_pc + 7) % 12, (h_pc + 4) % 12]

        safe_color = [
            pc for pc in color_tones
            if (pc - h_pc) % 12 not in (1, 11)
        ]

        # Bass candidates: root / bass_pc / fifth, never semitone-clashing with human note
        bass_cand = [pc for pc in (bass_pc, root_pc, fifth_pc) if (pc - h_pc) % 12 not in (1, 11)]
        if not bass_cand:
            bass_cand = [(h_pc + 7) % 12, (h_pc + 5) % 12]

        # Inner harmony candidates: prioritize transparent 5th in stage1, rich 3rd/6th/9th/11th in stage2+
        if evolution_stage == "stage1_transparent_fifth":
            inner_cand = [
                pc for pc in (fifth_pc, root_pc, (h_pc + 7) % 12, (h_pc + 5) % 12)
                if (pc - h_pc) % 12 not in (1, 11)
            ]
        else:
            inner_cand = []
            for pc in [*safe_chord, *safe_color]:
                if pc not in inner_cand:
                    inner_cand.append(pc)
            if not inner_cand:
                inner_cand = [(h_pc + 9) % 12, (h_pc + 4) % 12, (h_pc + 7) % 12]

        # Counterpoint obligato candidates: consonant 3rds, 6ths, 5ths, 9ths in scale
        obligato_cand: List[int] = []
        for pref_iv in (9, 8, 4, 3, 7, 2):
            pc = (h_pc + pref_iv) % 12
            if pc in safe_chord or pc in safe_color or pc in scale_pcs:
                if (pc - h_pc) % 12 not in (1, 11) and pc not in obligato_cand:
                    obligato_cand.append(pc)
        if not obligato_cand:
            obligato_cand = [(h_pc + 9) % 12, (h_pc + 7) % 12]

        gravity[h_pc] = {
            "bass_pcs": bass_cand[:3],
            "inner_pcs": inner_cand[:5],
            "obligato_pcs": obligato_cand[:4],
        }
    return gravity


class HarmonicField(BaseModel):
    """
    Real-time musical direction snapshot shared between Deep Loop (LLM Director)
    and Fast Loop (Simultaneous Layering Engine).
    """

    field_id: int = 1
    timestamp: float = Field(default_factory=time.perf_counter)
    repetition_index: int = Field(default=1, ge=1)
    evolution_stage: EvolutionStage = "stage1_transparent_fifth"
    evolution_label_ja: str = EVOLUTION_LABELS_JA["stage1_transparent_fifth"]
    tonal_center: str = "D_minor"
    tonal_center_ja: str = "ニ短調"
    current_chord: str = "Dm9"
    chord_progression: List[str] = Field(default_factory=lambda: ["Dm9", "Gm11", "BbM7", "A7sus4"])
    functional_harmony_ja: str = "主和音（透明な五度支え）"
    substitute_chords: List[str] = Field(default_factory=lambda: ["Fmaj9/A", "Bbmaj7#11"])
    active_tensions: List[str] = Field(default_factory=lambda: ["5th", "9th"])
    pitch_gravity_map: Dict[int, Dict[str, List[int]]] = Field(default_factory=dict)
    layer_plan: LayerOrchestrationPlan = Field(default_factory=LayerOrchestrationPlan)
    pedal_policy: PedalPolicy = Field(default_factory=PedalPolicy)
    monologue_ja: str = "D4の単旋律に対し、D2-A2の透明な五度バスと浅いハーフペダルを重ねて空間を開く。"
    llm_source: str = "rule_director"
    llm_latency_ms: float = 0.0
    token_compression_pct: float = 0.0

    @classmethod
    def create_default(
        cls,
        tonal_center: str = "D_minor",
        current_chord: str = "Dm9",
        repetition_index: int = 1,
    ) -> "HarmonicField":
        stage: EvolutionStage = (
            "stage1_transparent_fifth"
            if repetition_index <= 1
            else ("stage2_reharmonized_inner" if repetition_index == 2 else "stage3_contrapuntal_climax")
        )
        chords_by_stage: Dict[str, Tuple[str, List[str], List[str], LayerOrchestrationPlan, PedalPolicy, str]] = {
            "stage1_transparent_fifth": (
                current_chord,
                [current_chord, "Gm11", "C9sus4", "A7sus4"],
                ["5th", "9th"],
                LayerOrchestrationPlan(
                    bass_anchor_density=0.72,
                    inner_harmony_density=0.22,
                    counterpoint_obligato_density=0.05,
                    upper_resonance_density=0.10,
                    motion_style="oblique",
                    voicing_spread="open_5th_10th",
                ),
                PedalPolicy(
                    damper_cc64_depth=56,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=24,
                    strategy="transparent_half",
                ),
                "単旋律の初回提示に対し、D2-A2の透明な五度バスと控えめなハーフペダルを重ねて支える。",
            ),
            "stage2_reharmonized_inner": (
                "Bbmaj7#11",
                ["Bbmaj7#11", "Gm11", "Fmaj9/A", "A7sus4"],
                ["9th", "11th", "add6"],
                LayerOrchestrationPlan(
                    bass_anchor_density=0.84,
                    inner_harmony_density=0.72,
                    counterpoint_obligato_density=0.38,
                    upper_resonance_density=0.32,
                    motion_style="contrary",
                    voicing_spread="quartal_9th",
                ),
                PedalPolicy(
                    damper_cc64_depth=74,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=46,
                    strategy="repedal_sync",
                ),
                "2回目の反復を検出し、Bbmaj7#11とFmaj9/Aへ再解釈して開離内声アルペジオを増補する。",
            ),
            "stage3_contrapuntal_climax": (
                "Gm11",
                ["Gm11", "EbM7#11", "A7b9", "Dm9"],
                ["9th", "11th", "sus4"],
                LayerOrchestrationPlan(
                    bass_anchor_density=0.92,
                    inner_harmony_density=0.88,
                    counterpoint_obligato_density=0.82,
                    upper_resonance_density=0.68,
                    motion_style="imitative_obligato",
                    voicing_spread="polyphonic_4voice",
                ),
                PedalPolicy(
                    damper_cc64_depth=92,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=18,
                    strategy="resonant_bloom",
                ),
                "3回目の反復に伴い半音進行の内声と高域反行オブリガートを重ね、深い踏替で高揚させる。",
            ),
        }
        c_now, prog, tens, lplan, ppol, memo = chords_by_stage[stage]
        return cls(
            field_id=1,
            timestamp=time.perf_counter(),
            repetition_index=repetition_index,
            evolution_stage=stage,
            evolution_label_ja=EVOLUTION_LABELS_JA[stage],
            tonal_center=tonal_center,
            tonal_center_ja=TONALITY_JA_MAP.get(tonal_center, "ニ短調"),
            current_chord=c_now,
            chord_progression=prog,
            functional_harmony_ja=parse_chord_symbol(c_now, tonality=tonal_center).function_ja,
            substitute_chords=["Bbmaj7#11", "Fmaj9/A", "EbM7#11"],
            active_tensions=tens,
            pitch_gravity_map=build_pitch_gravity_map(c_now, tonal_center, stage),
            layer_plan=lplan,
            pedal_policy=ppol,
            monologue_ja=memo,
        )

"""Typed domain schemas for monophonic input, Sync-Strata harmonic fields, and hardware guard audits."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class HumanNoteEvent:
    """Single monophonic note detected from the human performer."""

    pitch: int
    velocity: int
    timestamp_s: float
    duration_s: float = 0.45
    ioi_s: float = 0.5
    note_name: str = ""
    vex_key: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HarmonicChordStep:
    """Single chord step inside a Sync-Strata harmonic progression plan."""

    roman: str
    symbol: str
    root_pc: int
    chord_pcs: list[int]
    bass_pitch: int
    suspension_degree: str = ""  # e.g. "4-3", "9-8", "7-6", or ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class LayerVoiceAllocation:
    """Density & contrapuntal motion plan for the 4 simultaneous piano layers."""

    bass_anchor_density: float = 0.85
    inner_arpeggio_density: float = 0.70
    counterpoint_obligato_density: float = 0.55
    upper_resonance_density: float = 0.35
    motion_mode: str = "contrary"  # contrary | oblique | canon_delay
    suspension_pattern: str = "4-3"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class PedalDirective:
    """Dual-pedal intent for Yamaha Disklavier CC#64 (Damper) and CC#67 (Una Corda)."""

    damper_target: int = 52
    una_corda_target: int = 0
    repedal_on_chord_change: bool = True
    pedal_note_ja: str = "和音交代でCC#64を踏み替え、半分まで浅く保持する。"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class HarmonicField:
    """Shared atomic harmonic/contrapuntal state produced by Sync-Strata (Deep Loop) and read lock-free by Fast Loop."""

    tonality: str
    key_signature: str
    mode: str
    repetition_pass: int
    progression: list[HarmonicChordStep]
    active_step_idx: int
    voice_allocation: LayerVoiceAllocation
    pedal: PedalDirective
    analysis_ja: str
    rejected_option_ja: str
    source_backend: str = "theory_director"
    inference_ms: float = 0.0
    tokens_per_sec: float = 0.0
    think_excerpt: str = ""
    updated_ts: float = 0.0

    def active_chord(self) -> HarmonicChordStep:
        if not self.progression:
            return HarmonicChordStep(
                roman="i",
                symbol="Dm",
                root_pc=2,
                chord_pcs=[2, 5, 9],
                bass_pitch=38,
            )
        return self.progression[self.active_step_idx % len(self.progression)]

    def to_dict(self) -> dict[str, Any]:
        return {
            "tonality": self.tonality,
            "key_signature": self.key_signature,
            "mode": self.mode,
            "repetition_pass": self.repetition_pass,
            "progression": [step.to_dict() for step in self.progression],
            "active_step_idx": self.active_step_idx,
            "active_chord": self.active_chord().to_dict(),
            "voice_allocation": self.voice_allocation.to_dict(),
            "pedal": self.pedal.to_dict(),
            "analysis_ja": self.analysis_ja,
            "rejected_option_ja": self.rejected_option_ja,
            "source_backend": self.source_backend,
            "inference_ms": round(self.inference_ms, 2),
            "tokens_per_sec": round(self.tokens_per_sec, 1),
            "think_excerpt": self.think_excerpt,
            "updated_ts": round(self.updated_ts, 3),
        }


@dataclass(slots=True)
class LayerNoteOutput:
    """Single AI-generated piano voice scheduled by FastLayerer."""

    pitch: int
    velocity: int
    role: str  # bass_anchor | inner_harmony | counterpoint_obligato | upper_resonance
    delay_ms: float
    duration_ms: float
    note_name: str
    vex_key: str
    clef: str
    collision_detoured: bool = False
    dissonance_adjusted: bool = False
    suspension_target_pitch: int | None = None
    suspension_resolve_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class GuardAuditRecord:
    """Counts and timestamps of physical hardware protections applied."""

    collision_avoids: int = 0
    dissonance_avoids: int = 0
    echoes_suppressed: int = 0
    polyphony_evictions: int = 0
    retrigger_blocks: int = 0
    pedal_throttles: int = 0
    ttl_releases: int = 0
    panic_count: int = 0
    last_panic_ms: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class TraceEvent:
    """Structured real-time reasoning and MIDI dispatch trace record."""

    seq: int
    timestamp_s: float
    human_pitch: int
    human_name: str
    human_velocity: int
    ioi_ms: float
    bpm_est: float
    layer_enabled: bool
    repetition_pass: int
    tonality: str
    active_chord_symbol: str
    active_chord_roman: str
    fast_latency_ms: float
    midi_jitter_ms: float
    director_backend: str
    director_inference_ms: float
    director_tok_s: float
    analysis_ja: str
    rejected_option_ja: str
    damper_cc64: int
    una_corda_cc67: int
    polyphony_total: int
    ai_notes: list[dict[str, Any]] = field(default_factory=list)
    collision_detours: int = 0
    dissonance_slides: int = 0
    echo_blocked_recent: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(slots=True)
class DirectorStatus:
    """Connection and health status for Sync-Strata 125B MoE and fallback engines."""

    active_backend: str  # sync_strata_live | local_fallback_llm | theory_director
    sync_strata_url: str
    sync_strata_reachable: bool
    sync_strata_model_id: str
    tail_skip: int
    last_inference_ms: float = 0.0
    last_tokens_per_sec: float = 0.0
    total_requests: int = 0
    failed_requests: int = 0
    last_error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

"""
Deep Loop: Concurrent Local LLM Musical Director (`src/parallel/deep_loop_director.py`).

Runs completely asynchronously alongside the Fast Loop:
1. Tracks melodic motif repetitions via `MotifRepetitionTracker` (1st appearance -> 2nd
   reharmonization -> 3rd contrapuntal climax -> 4th/soft Una Corda dissolution).
2. Compresses recent monophonic pitch contours, interval leaps, velocity envelope, and
   repetition count via `TokenEconomizer`.
3. Queries Home RTX 3070 (`HybridInferenceClient`) or local Ollama (`qwen3.5:4b`,
   `think=False`, `keep_alive=-1`) with automatic non-blocking fallback to Mac-local
   first-principles harmony theory, publishing an immutable `HarmonicField` to Fast Loop.
"""

from __future__ import annotations

import json
import queue
import re
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from pydantic import BaseModel, Field

from src.parallel.harmonic_field import (
    EVOLUTION_LABELS_JA,
    TONALITY_JA_MAP,
    EvolutionStage,
    HarmonicField,
    LayerOrchestrationPlan,
    PedalPolicy,
    build_pitch_gravity_map,
)
from src.stage.harmonic_beauty_realizer import parse_chord_symbol
from src.stage.layer1_perception import PerceptionSnapshot, midi_to_note_name
from src.stage.layer2_intent_llm import BANNED_PHRASES, CONTRADICTION_REGEXES, EMOJI_PATTERN
from src.stage.token_economizer import TokenEconomizer


class LLMHarmonicFieldSchema(BaseModel):
    tonal_center: str = "D_minor"
    current_chord: str = "Dm9"
    chord_progression: List[str] = Field(default_factory=lambda: ["Dm9", "Gm11", "BbM7", "A7sus4"], min_length=3, max_length=6)
    substitute_chords: List[str] = Field(default_factory=lambda: ["Bbmaj7#11", "Fmaj9/A"], min_length=1, max_length=4)
    active_tensions: List[str] = Field(default_factory=lambda: ["9th", "11th"], min_length=1, max_length=4)
    bass_anchor_density: float = Field(default=0.75, ge=0.0, le=1.0)
    inner_harmony_density: float = Field(default=0.55, ge=0.0, le=1.0)
    counterpoint_obligato_density: float = Field(default=0.35, ge=0.0, le=1.0)
    upper_resonance_density: float = Field(default=0.25, ge=0.0, le=1.0)
    damper_cc64_depth: int = Field(default=68, ge=0, le=127)
    una_corda_cc67_depth: int = Field(default=32, ge=0, le=127)
    monologue_ja: str = Field(..., min_length=32, max_length=72)


class MotifRepetitionTracker:
    """
    Detects recurring monophonic pitch-class contours across phrases so the LLM Director
    reharmonizes and evolves the accompaniment rather than repeating mechanically.
    """

    def __init__(self, window_len: int = 4) -> None:
        self.window_len = max(3, int(window_len))
        self.motif_counts: Dict[Tuple[int, ...], int] = {}
        self.last_signature: Optional[Tuple[int, ...]] = None
        self.last_count_ts: float = 0.0
        self.current_repetition: int = 1

    def observe_notes(self, human_notes: List[Dict[str, Any]], now: Optional[float] = None) -> int:
        pitches = [int(n.get("pitch", n.get("note", 0)) or 0) for n in human_notes if int(n.get("pitch", n.get("note", 0)) or 0) > 0]
        if len(pitches) < 3:
            return self.current_repetition

        ts = now if now is not None else time.perf_counter()
        tail = pitches[-self.window_len :]
        # Interval contour signature (scale/transposition tolerant within +/-1 semitone)
        sig = tuple(max(-12, min(12, tail[i] - tail[i - 1])) for i in range(1, len(tail)))
        if sig != self.last_signature or (ts - self.last_count_ts) >= 0.85:
            cnt = self.motif_counts.get(sig, 0) + 1
            self.motif_counts[sig] = cnt
            self.last_signature = sig
            self.last_count_ts = ts
            self.current_repetition = cnt
        return self.current_repetition

    def reset(self) -> None:
        self.motif_counts.clear()
        self.last_signature = None
        self.last_count_ts = 0.0
        self.current_repetition = 1


def _sanitize_director_memo(
    raw_memo: str,
    fallback_memo: str,
) -> str:
    txt = EMOJI_PATTERN.sub("", (raw_memo or "").strip()).replace("！", "。").replace("!", "。")
    txt = re.sub(r"\s+", " ", txt).strip()
    if not txt or len(txt) < 36 or len(txt) > 70:
        return fallback_memo
    if any(b in txt for b in BANNED_PHRASES):
        return fallback_memo
    if any(p.search(txt) for p in CONTRADICTION_REGEXES):
        return fallback_memo
    if not txt.endswith("。"):
        txt = txt.rstrip("、, ") + "。"
    if len(txt) < 36 or len(txt) > 70:
        return fallback_memo
    return txt


class DeepLoopMusicalDirector:
    """
    Asynchronous LLM Musical Director running concurrently with the Fast Loop.
    """

    SYSTEM_PROMPT = (
        "あなたはDisklavier単旋律同時並行共鳴システムの音楽監督である。"
        "人間の単旋律に対し、和声引力フィールド(HarmonicField)と4層の重音配置・両ペダル方針をJSONで設計せよ。\n"
        "反復進化規約: 1回目は透明な五度＋低音バス、2回目は平行調・借用和音へのリハーモナイズと内声開離、"
        "3回目以降は半音進行内声と反行オブリガートで高揚、弱奏時はウナ・コルダで溶かす。\n"
        "monologue_jaは40〜65文字の簡潔な実演家アナリーゼ（例: 『2回目の反復に対しBbmaj7#11へ再解釈し内声開離と踏替を置く。』）。"
        "AIポエム・お世辞・感嘆符・〇〇風・音楽理論矛盾は厳禁。"
    )

    def __init__(
        self,
        on_field_updated: Optional[Callable[[HarmonicField], None]] = None,
        hybrid_client: Optional[Any] = None,
        economizer: Optional[TokenEconomizer] = None,
        model_name: str = "qwen3.5:4b",
        ollama_host: str = "http://127.0.0.1:11434",
        use_ollama: bool = False,
        timeout_s: float = 5.0,
        simulated_delay_s: float = 0.0,
        start_worker: bool = True,
    ) -> None:
        self._on_field_updated = on_field_updated
        self.hybrid_client = hybrid_client
        self.economizer = economizer or TokenEconomizer()
        self.model_name = model_name
        self.ollama_host = ollama_host
        self.use_ollama = bool(use_ollama)
        self.timeout_s = float(timeout_s)
        self.simulated_delay_s = float(simulated_delay_s)

        self.motif_tracker = MotifRepetitionTracker()
        self._lock = threading.Lock()
        self._field_seq: int = 1
        self.latest_field: HarmonicField = HarmonicField.create_default()
        self.last_latency_ms: float = 0.0
        self.updates_completed: int = 0
        self.last_compact_prompt: str = ""
        self.last_token_stats: Dict[str, Any] = dict(self.economizer.last_stats)

        self._queue: queue.Queue[Tuple[List[Dict[str, Any]], int, str]] = queue.Queue(maxsize=4)
        self._running: bool = True
        self._worker: Optional[threading.Thread] = None
        if start_worker:
            self._worker = threading.Thread(
                target=self._director_loop,
                name="DeepLoopLLMDirector",
                daemon=True,
            )
            self._worker.start()

    def submit_observation_nonblocking(
        self,
        recent_human_notes: List[Dict[str, Any]],
        repetition_override: Optional[int] = None,
        directive_text: str = "",
    ) -> None:
        if len(recent_human_notes) < 2:
            return
        rep = (
            int(repetition_override)
            if repetition_override is not None
            else self.motif_tracker.observe_notes(recent_human_notes)
        )
        try:
            self._queue.put_nowait((list(recent_human_notes[-16:]), rep, directive_text))
        except queue.Full:
            try:
                _ = self._queue.get_nowait()
                self._queue.put_nowait((list(recent_human_notes[-16:]), rep, directive_text))
            except Exception:
                pass

    @staticmethod
    def _infer_tonality(pitches: List[int]) -> str:
        pcs = {p % 12 for p in pitches}
        if {0, 4, 7}.issubset(pcs) and 10 not in pcs and 3 not in pcs:
            return "C_major"
        if {5, 9, 0}.issubset(pcs) and 8 not in pcs:
            return "F_major"
        if {7, 10, 2}.issubset(pcs):
            return "G_minor"
        if {9, 0, 4}.issubset(pcs):
            return "A_minor"
        if 9 in pcs and 8 not in pcs:
            return "D_dorian"
        return "D_minor"

    def _build_stage_harmonic_field(
        self,
        human_notes: List[Dict[str, Any]],
        repetition_index: int,
        directive_text: str = "",
    ) -> Tuple[HarmonicField, str, float]:
        pitches = [int(n.get("pitch", n.get("note", 62)) or 62) for n in human_notes] or [62]
        vels = [int(n.get("velocity", 72) or 72) for n in human_notes] or [72]
        avg_vel = sum(vels) / len(vels)
        tonality = self._infer_tonality(pitches)
        ton_ja = TONALITY_JA_MAP.get(tonality, "ニ短調")
        last_name = midi_to_note_name(pitches[-1])
        first_name = midi_to_note_name(pitches[0])

        if avg_vel < 52 or "静か" in directive_text or "終止" in directive_text or repetition_index >= 4:
            stage: EvolutionStage = "stage4_una_corda_dissolve"
        elif repetition_index >= 3 or "高揚" in directive_text or "対旋律" in directive_text:
            stage = "stage3_contrapuntal_climax"
        elif repetition_index == 2 or "再解釈" in directive_text or "リハーモナイズ" in directive_text:
            stage = "stage2_reharmonized_inner"
        else:
            stage = "stage1_transparent_fifth"

        # Stage-differentiated chord progression & orchestration
        stage_presets: Dict[str, Dict[str, Any]] = {
            "stage1_transparent_fifth": {
                "chords": {
                    "D_minor": ["Dm", "Asus4", "Gm", "Dmadd9"],
                    "D_dorian": ["Dm", "C", "Gm", "Dm9"],
                    "F_major": ["F", "C/E", "Dm", "Fadd9"],
                    "G_minor": ["Gm", "Dsus4", "Cm", "Gm9"],
                    "C_major": ["C", "G/B", "Am", "Cadd9"],
                    "A_minor": ["Am", "Esus4", "Dm", "Am9"],
                },
                "subs": ["Am/E", "Cadd9"],
                "tensions": ["5th", "add9"],
                "layer": LayerOrchestrationPlan(
                    bass_anchor_density=0.72,
                    inner_harmony_density=0.26,
                    counterpoint_obligato_density=0.05,
                    upper_resonance_density=0.10,
                    motion_style="oblique",
                    voicing_spread="open_5th_10th",
                ),
                "pedal": PedalPolicy(
                    damper_cc64_depth=54,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=26,
                    strategy="transparent_half",
                ),
                "memo": f"{ton_ja}単旋律{first_name}→{last_name}初回提示に透明五度と低音バスのみを重ねる。",
            },
            "stage2_reharmonized_inner": {
                "chords": {
                    "D_minor": ["Bbmaj7#11", "Gm11", "Fmaj9/A", "A7sus4"],
                    "D_dorian": ["Fmaj9", "Gm11", "Bbmaj7#11", "A7sus4"],
                    "F_major": ["Dm11", "Bbmaj7#11", "Gm9", "C9sus4"],
                    "G_minor": ["Ebmaj7#11", "Cm11", "Bbmaj9/D", "D7sus4"],
                    "C_major": ["Am11", "Fmaj7#11", "Dm9", "G13sus4"],
                    "A_minor": ["Fmaj7#11", "Dm11", "Cmaj9/E", "E7sus4"],
                },
                "subs": ["Bbmaj7#11", "Fmaj9/A", "Gm11"],
                "tensions": ["9th", "11th", "add6"],
                "layer": LayerOrchestrationPlan(
                    bass_anchor_density=0.84,
                    inner_harmony_density=0.74,
                    counterpoint_obligato_density=0.42,
                    upper_resonance_density=0.34,
                    motion_style="contrary",
                    voicing_spread="quartal_9th",
                ),
                "pedal": PedalPolicy(
                    damper_cc64_depth=74,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=46,
                    strategy="repedal_sync",
                ),
                "memo": f"第2反復を検出し借用和音へ再解釈。{last_name}へ開離9度内声アルペジオを増補する。",
            },
            "stage3_contrapuntal_climax": {
                "chords": {
                    "D_minor": ["Gm11", "EbM7#11", "A7b9", "Dm9"],
                    "D_dorian": ["Gm11", "Bbmaj7#11", "A7sus4", "Dm9"],
                    "F_major": ["Bbmaj7#11", "G13", "C9sus4", "FM9"],
                    "G_minor": ["Cm11", "Abmaj7#11", "D7b9", "Gm9"],
                    "C_major": ["Dm11", "Fmaj7#11", "G13", "CM9"],
                    "A_minor": ["Dm11", "Bbmaj7#11", "E7b9", "Am9"],
                },
                "subs": ["EbM7#11", "A7b9", "Gm11"],
                "tensions": ["9th", "11th", "sus4", "13th"],
                "layer": LayerOrchestrationPlan(
                    bass_anchor_density=0.94,
                    inner_harmony_density=0.90,
                    counterpoint_obligato_density=0.84,
                    upper_resonance_density=0.72,
                    motion_style="imitative_obligato",
                    voicing_spread="polyphonic_4voice",
                ),
                "pedal": PedalPolicy(
                    damper_cc64_depth=92,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=16,
                    strategy="resonant_bloom",
                ),
                "memo": f"第{repetition_index}反復の高揚局面。半音内声と高域反行対旋律を重ね深い踏替で支える。",
            },
            "stage4_una_corda_dissolve": {
                "chords": {
                    "D_minor": ["Gm6", "A7sus4", "Dmadd9", "Dm9"],
                    "D_dorian": ["Gm6", "C9sus4", "Dm9", "Dmadd9"],
                    "F_major": ["Gm7", "C9sus4", "FM9", "Fadd9"],
                    "G_minor": ["Cm6", "D7sus4", "Gm9", "Gmadd9"],
                    "C_major": ["Fmaj7", "G9sus4", "CM9", "Cadd9"],
                    "A_minor": ["Dm6", "E7sus4", "Am9", "Amadd9"],
                },
                "subs": ["Gm6", "A7sus4", "Dmadd9"],
                "tensions": ["add6", "sus4", "add9"],
                "layer": LayerOrchestrationPlan(
                    bass_anchor_density=0.58,
                    inner_harmony_density=0.52,
                    counterpoint_obligato_density=0.22,
                    upper_resonance_density=0.44,
                    motion_style="suspension_resolve",
                    voicing_spread="coda_halo",
                ),
                "pedal": PedalPolicy(
                    damper_cc64_depth=76,
                    repedal_on_chord_change=True,
                    una_corda_cc67_depth=92,
                    strategy="una_corda_veil",
                ),
                "memo": f"{ton_ja}終結部。ウナ・コルダを深く踏み{last_name}の掛留音をadd9和音へ静かに溶かす。",
            },
        }
        preset = stage_presets[stage]
        prog = list(preset["chords"].get(tonality, preset["chords"]["D_minor"]))
        cur_chord = prog[0]

        snap = PerceptionSnapshot(
            mode="piano",
            timestamp=time.perf_counter(),
            midi_pitch=pitches[-1],
            note_name=last_name,
            articulation="legato",
            recent_human_notes=human_notes,
        )
        econ = self.economizer.build_economized_context(
            perception=snap,
            human_notes=human_notes,
            corpus_refs=[],
            directive_hints={"raw_text": directive_text, "repetition": repetition_index},
            macro_form_state={
                "act_number": min(4, repetition_index),
                "target_tonality": tonality,
                "phrase_function": stage,
            },
        )
        self.last_compact_prompt = econ.compact_prompt
        self.last_token_stats = dict(self.economizer.last_stats)

        with self._lock:
            self._field_seq += 1
            fid = self._field_seq

        field = HarmonicField(
            field_id=fid,
            timestamp=time.perf_counter(),
            repetition_index=repetition_index,
            evolution_stage=stage,
            evolution_label_ja=EVOLUTION_LABELS_JA[stage],
            tonal_center=tonality,
            tonal_center_ja=ton_ja,
            current_chord=cur_chord,
            chord_progression=prog,
            functional_harmony_ja=parse_chord_symbol(cur_chord, tonality=tonality).function_ja,
            substitute_chords=list(preset["subs"]),
            active_tensions=list(preset["tensions"]),
            pitch_gravity_map=build_pitch_gravity_map(cur_chord, tonality, stage),
            layer_plan=preset["layer"],
            pedal_policy=preset["pedal"],
            monologue_ja=_sanitize_director_memo(preset["memo"], preset["memo"]),
            llm_source="rule_director",
            llm_latency_ms=0.0,
            token_compression_pct=float(econ.compression_ratio_pct),
        )
        return field, econ.compact_prompt, float(econ.compression_ratio_pct)

    def evaluate_harmonic_field(
        self,
        human_notes: List[Dict[str, Any]],
        repetition_index: Optional[int] = None,
        directive_text: str = "",
    ) -> HarmonicField:
        """
        Synchronously computes (or queries Remote RTX / local Ollama for) the next `HarmonicField`.
        Called inside the background Deep Loop thread so Fast Loop is never delayed.
        """
        t0 = time.perf_counter()
        if self.simulated_delay_s > 0.0:
            time.sleep(self.simulated_delay_s)

        rep = (
            int(repetition_index)
            if repetition_index is not None
            else self.motif_tracker.observe_notes(human_notes)
        )
        base_field, compact_prompt, comp_pct = self._build_stage_harmonic_field(
            human_notes, rep, directive_text=directive_text
        )

        # 1. Try Remote RTX 3070 via HybridInferenceClient when configured
        if self.hybrid_client is not None and self.hybrid_client.should_try_remote():
            try:
                res = self.hybrid_client.deliberate_with_failover(
                    {
                        "mode": "piano",
                        "turn_id": base_field.field_id,
                        "human_notes": human_notes,
                        "repetition_index": rep,
                        "directive_hints": {"raw_text": directive_text, "repetition": rep},
                        "compressed_context": compact_prompt,
                    },
                    local_fallback_fn=lambda: {"ok": True, "source": "mac_local", "harmonic_field": base_field.model_dump(exclude={"pitch_gravity_map"})},
                    endpoint="/api/v1/infer/harmonic_field",
                )
                if res.get("source") == "remote_rtx" and isinstance(res.get("harmonic_field"), dict):
                    hf_raw = dict(res["harmonic_field"])
                    cur_ch = str(hf_raw.get("current_chord") or base_field.current_chord)
                    ton = str(hf_raw.get("tonal_center") or base_field.tonal_center)
                    memo = _sanitize_director_memo(str(hf_raw.get("monologue_ja") or ""), base_field.monologue_ja)
                    lat = round((time.perf_counter() - t0) * 1000.0, 2)
                    updated = base_field.model_copy(
                        update={
                            "tonal_center": ton,
                            "tonal_center_ja": TONALITY_JA_MAP.get(ton, base_field.tonal_center_ja),
                            "current_chord": cur_ch,
                            "chord_progression": list(hf_raw.get("chord_progression") or base_field.chord_progression),
                            "monologue_ja": memo,
                            "pitch_gravity_map": build_pitch_gravity_map(cur_ch, ton, base_field.evolution_stage),
                            "llm_source": "remote_rtx",
                            "llm_latency_ms": lat,
                            "token_compression_pct": comp_pct,
                        }
                    )
                    self._publish_field(updated, lat)
                    return updated
            except Exception:
                pass

        # 2. Try Local Ollama (qwen3.5:4b, think=False, keep_alive=-1) when enabled
        if self.use_ollama:
            try:
                import ollama

                client = ollama.Client(host=self.ollama_host, timeout=self.timeout_s)
                user_msg = (
                    f"{compact_prompt}\n"
                    f"反復回数={rep}, 現在ステージ={base_field.evolution_label_ja}, "
                    f"推奨コード進行={base_field.chord_progression}, 指示={directive_text or '自然な展開'}\n"
                    "単旋律を邪魔せず同時並行で重ねる和声進行・4層密度・両ペダル深度・40〜65文字アナリーゼをJSON出力せよ。"
                )
                resp = client.chat(
                    model=self.model_name,
                    messages=[
                        {"role": "system", "content": self.SYSTEM_PROMPT},
                        {"role": "user", "content": user_msg},
                    ],
                    format=LLMHarmonicFieldSchema.model_json_schema(),
                    options={"temperature": 0.25, "num_ctx": 1536, "num_predict": 220},
                    keep_alive=-1,
                    think=False,
                )
                raw = resp["message"]["content"] if isinstance(resp, dict) else resp.message.content
                parsed = LLMHarmonicFieldSchema.model_validate_json(raw)
                ton = parsed.tonal_center if parsed.tonal_center in TONALITY_JA_MAP else base_field.tonal_center
                cur_ch = str(parsed.current_chord or base_field.current_chord).strip() or base_field.current_chord
                memo = _sanitize_director_memo(parsed.monologue_ja, base_field.monologue_ja)
                lat = round((time.perf_counter() - t0) * 1000.0, 2)
                updated = base_field.model_copy(
                    update={
                        "tonal_center": ton,
                        "tonal_center_ja": TONALITY_JA_MAP.get(ton, base_field.tonal_center_ja),
                        "current_chord": cur_ch,
                        "chord_progression": list(parsed.chord_progression),
                        "functional_harmony_ja": parse_chord_symbol(cur_ch, tonality=ton).function_ja,
                        "substitute_chords": list(parsed.substitute_chords),
                        "active_tensions": list(parsed.active_tensions),
                        "pitch_gravity_map": build_pitch_gravity_map(cur_ch, ton, base_field.evolution_stage),
                        "layer_plan": LayerOrchestrationPlan(
                            bass_anchor_density=max(base_field.layer_plan.bass_anchor_density * 0.8, parsed.bass_anchor_density),
                            inner_harmony_density=parsed.inner_harmony_density,
                            counterpoint_obligato_density=parsed.counterpoint_obligato_density,
                            upper_resonance_density=parsed.upper_resonance_density,
                            motion_style=base_field.layer_plan.motion_style,
                            voicing_spread=base_field.layer_plan.voicing_spread,
                        ),
                        "pedal_policy": PedalPolicy(
                            damper_cc64_depth=int(parsed.damper_cc64_depth),
                            repedal_on_chord_change=True,
                            una_corda_cc67_depth=int(parsed.una_corda_cc67_depth),
                            strategy=base_field.pedal_policy.strategy,
                        ),
                        "monologue_ja": memo,
                        "llm_source": f"ollama:{self.model_name}",
                        "llm_latency_ms": lat,
                        "token_compression_pct": comp_pct,
                    }
                )
                self._publish_field(updated, lat)
                return updated
            except Exception:
                pass

        lat = round((time.perf_counter() - t0) * 1000.0, 2)
        updated = base_field.model_copy(update={"llm_latency_ms": lat})
        self._publish_field(updated, lat)
        return updated

    def _publish_field(self, field: HarmonicField, latency_ms: float) -> None:
        with self._lock:
            self.latest_field = field
            self.last_latency_ms = latency_ms
            self.updates_completed += 1
        if self._on_field_updated is not None:
            try:
                self._on_field_updated(field)
            except Exception:
                pass

    def _director_loop(self) -> None:
        while self._running:
            try:
                notes, rep, directive = self._queue.get(timeout=0.05)
            except queue.Empty:
                continue
            try:
                self.evaluate_harmonic_field(notes, repetition_index=rep, directive_text=directive)
            except Exception:
                pass

    def reset(self) -> None:
        self.motif_tracker.reset()
        with self._lock:
            self._field_seq = 1
            self.latest_field = HarmonicField.create_default()
            self.last_latency_ms = 0.0
            self.updates_completed = 0
        if self._on_field_updated is not None:
            try:
                self._on_field_updated(self.latest_field)
            except Exception:
                pass

    def close(self) -> None:
        self._running = False
        if self._worker is not None and self._worker.is_alive():
            self._worker.join(timeout=0.5)

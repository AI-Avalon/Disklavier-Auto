"""Async Deep Loop Director: Sync-Strata (Qwen3.8-Flash-Next 125B MoE / Sync-M) + zero-downtime failover."""
from __future__ import annotations

import json
import re
import threading
import time
from typing import Any

import httpx

from strata_piano.config import StrataConfig
from strata_piano.logic_validator import MemoContext, validate_and_normalize
from strata_piano.music_theory import (
    KEY_SPECS,
    TheoryDirector,
    estimate_tonality,
    interval_label_ja,
    spell_pitch,
)
from strata_piano.schemas import (
    DirectorStatus,
    HarmonicChordStep,
    HarmonicField,
    LayerVoiceAllocation,
    PedalDirective,
)

THINK_TAG_RE = re.compile(r"<think>(.*?)</think>", flags=re.DOTALL | re.IGNORECASE)
JSON_FENCE_RE = re.compile(r"\{.*\}", flags=re.DOTALL)

SYSTEM_PROMPT = (
    "あなたはクラシック音楽の舞台で、人間の単旋律ピアノ演奏と同時に和声・対位法・両ペダルを設計する音楽監督です。\n"
    "思考は最小限にし、即座にJSONのみを返してください。\n"
    "禁止: 『緊張を高める』『余白を残して』『解決を待つ』『共鳴』『呼応』『寄り添う』『紡ぐ』『織りなす』『悲痛』『歓喜』『魂』『だろう』『かもしれない』『素晴らしい』『感動的』『美しい演奏』『〇〇風』、感嘆符(!/！)、絵文字、音楽理論矛盾。\n"
    "analysis_ja は40〜65文字の日本語で、(1)直近音高の動き (2)棄却した配置と欠点 (3)採用した和音・対位・ペダル方針の3点を簡潔に記述する。\n"
    "出力JSONスキーマ:\n"
    '{"tonality":"Dm","progression":[{"roman":"VI","symbol":"Bbmaj7","root_pc":10,"chord_pcs":[10,2,5,9],"bass_pitch":46,"suspension_degree":"4-3"}],'
    '"voice_allocation":{"bass_anchor_density":0.9,"inner_arpeggio_density":0.8,"counterpoint_obligato_density":0.7,"upper_resonance_density":0.4,"motion_mode":"contrary","suspension_pattern":"4-3"},'
    '"pedal":{"damper_target":62,"una_corda_target":24,"repedal_on_chord_change":true,"pedal_note_ja":"和音交代でCC#64を踏み替える。"},'
    '"analysis_ja":"...","rejected_option_ja":"..."}'
)


def _strip_think_and_extract_json(
    raw_text: str | None, reasoning_text: str | None = None
) -> tuple[dict[str, Any] | None, str]:
    think_excerpt = ""
    if reasoning_text:
        think_excerpt = re.sub(r"\s+", " ", str(reasoning_text)).strip()[:160]

    text = str(raw_text or "")
    match_think = THINK_TAG_RE.search(text)
    if match_think:
        think_body = re.sub(r"\s+", " ", match_think.group(1)).strip()
        if not think_excerpt:
            think_excerpt = think_body[:160]
        cleaned = THINK_TAG_RE.sub("", text).strip()
    else:
        cleaned = text.strip()

    # Strip ```json ... ``` fences if present
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", cleaned, flags=re.IGNORECASE).strip()

    try:
        parsed = json.loads(cleaned)
        if isinstance(parsed, dict):
            return parsed, think_excerpt
    except Exception:
        pass

    m = JSON_FENCE_RE.search(cleaned)
    if m:
        try:
            parsed = json.loads(m.group(0))
            if isinstance(parsed, dict):
                return parsed, think_excerpt
        except Exception:
            pass
    return None, think_excerpt


class DeepDirector:
    """Runs Sync-Strata 125B MoE asynchronously without ever blocking the Fast Layerer (<15ms)."""

    def __init__(self, config: StrataConfig, start_worker: bool = True) -> None:
        self.config = config
        self.theory = TheoryDirector()
        self._field_lock = threading.RLock()
        self._current_field: HarmonicField = self.theory.build_field(
            recent_pitches=[62],
            repetition_pass=1,
            note_count=0,
            mean_velocity=64.0,
            preferred_tonality="Dm",
            enable_una_corda=config.enable_una_corda,
        )

        self._status_lock = threading.Lock()
        self._status = DirectorStatus(
            active_backend="theory_director",
            sync_strata_url=config.sync_strata_url,
            sync_strata_reachable=False,
            sync_strata_model_id=config.sync_strata_model,
            tail_skip=config.sync_strata_tail_skip,
        )

        self._pending_lock = threading.Lock()
        self._pending_snapshot: dict[str, Any] | None = None
        self._wakeup = threading.Event()
        self._stop_event = threading.Event()
        self._last_probe_ts = 0.0
        self._worker: threading.Thread | None = None

        if start_worker:
            self._worker = threading.Thread(target=self._run_loop, name="SyncStrataDeepDirector", daemon=True)
            self._worker.start()

    def stop(self) -> None:
        self._stop_event.set()
        self._wakeup.set()
        if self._worker and self._worker.is_alive():
            self._worker.join(timeout=1.5)

    def get_field_snapshot(self) -> HarmonicField:
        """O(1) non-blocking read of the latest valid harmonic/contrapuntal field."""
        with self._field_lock:
            return self._current_field

    def get_status(self) -> DirectorStatus:
        with self._status_lock:
            return DirectorStatus(
                active_backend=self._status.active_backend,
                sync_strata_url=self._status.sync_strata_url,
                sync_strata_reachable=self._status.sync_strata_reachable,
                sync_strata_model_id=self._status.sync_strata_model_id,
                tail_skip=self._status.tail_skip,
                last_inference_ms=self._status.last_inference_ms,
                last_tokens_per_sec=self._status.last_tokens_per_sec,
                total_requests=self._status.total_requests,
                failed_requests=self._status.failed_requests,
                last_error=self._status.last_error,
            )

    def configure(
        self,
        sync_strata_url: str | None = None,
        api_key: str | None = None,
        tail_skip: int | None = None,
        timeout_s: float | None = None,
        local_fallback_llm_url: str | None = None,
    ) -> dict[str, Any]:
        if sync_strata_url is not None and sync_strata_url.strip():
            self.config.sync_strata_url = sync_strata_url.strip().rstrip("/")
        if api_key is not None:
            self.config.sync_strata_api_key = api_key.strip()
        if tail_skip is not None:
            self.config.sync_strata_tail_skip = max(0, min(16, int(tail_skip)))
        if timeout_s is not None:
            self.config.sync_strata_timeout_s = max(0.5, min(30.0, float(timeout_s)))
        if local_fallback_llm_url is not None:
            self.config.local_fallback_llm_url = local_fallback_llm_url.strip().rstrip("/")

        with self._status_lock:
            self._status.sync_strata_url = self.config.sync_strata_url
            self._status.tail_skip = self.config.sync_strata_tail_skip
            self._status.last_error = ""
        self._last_probe_ts = 0.0
        return self.config.to_public_dict()

    def submit_observation(
        self,
        recent_pitches: list[int],
        recent_velocities: list[int],
        recent_iois_ms: list[float],
        repetition_pass: int,
        note_count: int,
        tonality_hint: str | None = None,
    ) -> None:
        """Non-blocking latest-wins trigger from FastLayerer."""
        # Instantly update deterministic fallback chord step index for sub-ms alignment
        mean_vel = sum(recent_velocities) / max(1, len(recent_velocities))
        with self._field_lock:
            current = self._current_field
            if current.repetition_pass != repetition_pass and current.source_backend == "theory_director":
                self._current_field = self.theory.build_field(
                    recent_pitches=recent_pitches,
                    repetition_pass=repetition_pass,
                    note_count=note_count,
                    mean_velocity=mean_vel,
                    preferred_tonality=tonality_hint,
                    enable_una_corda=self.config.enable_una_corda,
                )

        with self._pending_lock:
            self._pending_snapshot = {
                "recent_pitches": list(recent_pitches[-12:]),
                "recent_velocities": list(recent_velocities[-12:]),
                "recent_iois_ms": [round(x, 1) for x in recent_iois_ms[-8:]],
                "repetition_pass": int(repetition_pass),
                "note_count": int(note_count),
                "tonality_hint": tonality_hint,
            }
        self._wakeup.set()

    def test_connection(
        self,
        url: str | None = None,
        api_key: str | None = None,
        tail_skip: int | None = None,
        run_inference_probe: bool = True,
    ) -> dict[str, Any]:
        """Check /v1/models and optionally run one live chat completion against Sync-Strata."""
        target_url = (url or self.config.sync_strata_url).rstrip("/")
        key = self.config.sync_strata_api_key if api_key is None else api_key
        tskip = self.config.sync_strata_tail_skip if tail_skip is None else int(tail_skip)

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"

        t0 = time.perf_counter()
        try:
            with httpx.Client(timeout=max(3.0, self.config.sync_strata_timeout_s)) as client:
                r_models = client.get(f"{target_url}/models", headers=headers)
                r_models.raise_for_status()
                models_json = r_models.json()
                model_ids = [m.get("id", "") for m in models_json.get("data", []) if isinstance(m, dict)]
                models_ms = (time.perf_counter() - t0) * 1000.0

                result: dict[str, Any] = {
                    "ok": True,
                    "url": target_url,
                    "models": model_ids,
                    "models_latency_ms": round(models_ms, 2),
                }
                with self._status_lock:
                    self._status.sync_strata_reachable = True
                    self._status.active_backend = "sync_strata_live"
                    if model_ids:
                        self._status.sync_strata_model_id = model_ids[0]
                    self._status.last_error = ""
                if run_inference_probe:
                    field = self._query_openai_endpoint(
                        client=client,
                        base_url=target_url,
                        api_key=key,
                        model_name=self.config.sync_strata_model,
                        tail_skip=tskip,
                        obs={
                            "recent_pitches": [62, 65, 69, 67, 65, 64],
                            "recent_velocities": [62, 66, 74, 68, 60, 56],
                            "recent_iois_ms": [480, 470, 510, 490, 480],
                            "repetition_pass": 2,
                            "note_count": 12,
                            "tonality_hint": "Dm",
                        },
                        backend_tag="sync_strata_live",
                    )
                    if field is not None:
                        with self._field_lock:
                            self._current_field = field
                        result["inference_ms"] = round(field.inference_ms, 2)
                        result["tokens_per_sec"] = round(field.tokens_per_sec, 1)
                        result["sample_analysis_ja"] = field.analysis_ja
                        result["sample_chord"] = field.active_chord().symbol
                        with self._status_lock:
                            self._status.sync_strata_reachable = True
                            self._status.active_backend = "sync_strata_live"
                            self._status.last_inference_ms = round(field.inference_ms, 2)
                            self._status.last_tokens_per_sec = round(field.tokens_per_sec, 1)
                            self._status.last_error = ""
                return result
        except Exception as exc:
            with self._status_lock:
                self._status.sync_strata_reachable = False
                if self._status.active_backend == "sync_strata_live":
                    self._status.active_backend = "theory_director"
                self._status.last_error = str(exc)[:180]
            return {
                "ok": False,
                "url": target_url,
                "error": str(exc),
                "latency_ms": round((time.perf_counter() - t0) * 1000.0, 2),
            }

    def process_once_sync(self, obs: dict[str, Any]) -> HarmonicField:
        """Synchronous single-cycle evaluation (used in tests and offline asset generation)."""
        pitches = obs.get("recent_pitches") or [62]
        vels = obs.get("recent_velocities") or [64]
        rep = int(obs.get("repetition_pass", 1))
        count = int(obs.get("note_count", len(pitches)))
        tonality_hint = obs.get("tonality_hint")
        mean_vel = sum(vels) / max(1, len(vels))

        # Try Primary: Sync-Strata
        try:
            with httpx.Client(timeout=self.config.sync_strata_timeout_s) as client:
                field = self._query_openai_endpoint(
                    client=client,
                    base_url=self.config.sync_strata_url,
                    api_key=self.config.sync_strata_api_key,
                    model_name=self.config.sync_strata_model,
                    tail_skip=self.config.sync_strata_tail_skip,
                    obs=obs,
                    backend_tag="sync_strata_live",
                )
            if field is not None:
                with self._field_lock:
                    self._current_field = field
                with self._status_lock:
                    self._status.active_backend = "sync_strata_live"
                    self._status.sync_strata_reachable = True
                    self._status.last_inference_ms = round(field.inference_ms, 2)
                    self._status.last_tokens_per_sec = round(field.tokens_per_sec, 1)
                    self._status.total_requests += 1
                    self._status.last_error = ""
                return field
        except Exception as exc:
            with self._status_lock:
                self._status.sync_strata_reachable = False
                self._status.failed_requests += 1
                self._status.last_error = str(exc)[:180]

        # Try Secondary: Optional local OpenAI-compatible LLM
        if self.config.local_fallback_llm_url:
            try:
                with httpx.Client(timeout=self.config.sync_strata_timeout_s) as client:
                    field = self._query_openai_endpoint(
                        client=client,
                        base_url=self.config.local_fallback_llm_url,
                        api_key="",
                        model_name=self.config.local_fallback_llm_model or "local-model",
                        tail_skip=0,
                        obs=obs,
                        backend_tag="local_fallback_llm",
                    )
                if field is not None:
                    with self._field_lock:
                        self._current_field = field
                    with self._status_lock:
                        self._status.active_backend = "local_fallback_llm"
                        self._status.last_inference_ms = round(field.inference_ms, 2)
                        self._status.last_tokens_per_sec = round(field.tokens_per_sec, 1)
                        self._status.total_requests += 1
                    return field
            except Exception as exc:
                with self._status_lock:
                    self._status.failed_requests += 1
                    self._status.last_error = str(exc)[:180]

        # Guaranteed instant zero-downtime fallback: Built-in TheoryDirector
        fallback = self.theory.build_field(
            recent_pitches=pitches,
            repetition_pass=rep,
            note_count=count,
            mean_velocity=mean_vel,
            preferred_tonality=tonality_hint,
            enable_una_corda=self.config.enable_una_corda,
        )
        with self._field_lock:
            self._current_field = fallback
        with self._status_lock:
            self._status.active_backend = "theory_director"
        return fallback

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            triggered = self._wakeup.wait(timeout=3.0)
            if self._stop_event.is_set():
                break
            self._wakeup.clear()

            obs: dict[str, Any] | None = None
            with self._pending_lock:
                if self._pending_snapshot is not None:
                    obs = self._pending_snapshot
                    self._pending_snapshot = None

            if obs is not None:
                self.process_once_sync(obs)
                continue

            # Periodic recovery probe when Sync-Strata was unreachable
            now = time.monotonic()
            if not triggered and (now - self._last_probe_ts) >= 8.0:
                self._last_probe_ts = now
                if not self.get_status().sync_strata_reachable:
                    self.test_connection(run_inference_probe=False)

    def _query_openai_endpoint(
        self,
        client: httpx.Client,
        base_url: str,
        api_key: str,
        model_name: str,
        tail_skip: int,
        obs: dict[str, Any],
        backend_tag: str,
    ) -> HarmonicField | None:
        pitches: list[int] = [int(p) for p in (obs.get("recent_pitches") or [62])]
        vels: list[int] = [int(v) for v in (obs.get("recent_velocities") or [64])]
        iois: list[float] = [float(x) for x in (obs.get("recent_iois_ms") or [480.0])]
        rep = int(obs.get("repetition_pass", 1))
        note_count = int(obs.get("note_count", len(pitches)))
        tonality = obs.get("tonality_hint") or estimate_tonality(pitches, default_tonality="Dm")
        mean_vel = sum(vels) / max(1, len(vels))

        note_names = [spell_pitch(p, tonality)[0] for p in pitches[-8:]]
        mean_ioi = sum(iois) / max(1, len(iois))
        bpm_est = round(60000.0 / max(180.0, mean_ioi), 1)
        user_msg = (
            f"推定調性={tonality}, 反復回数={rep}回目, 累積音数={note_count}, 推定BPM={bpm_est}, "
            f"平均音量={int(mean_vel)}, 直近単旋律={','.join(note_names)} (MIDI={pitches[-8:]})。\n"
            f"反復回数{rep}に応じた機能和声進行(4小節分)・4声部密度・CC#64/CC#67両ペダル方針・40〜65文字の事実メモをJSONのみで返してください。"
        )

        payload: dict[str, Any] = {
            "model": model_name,
            "messages": [
                {"role": "system", "content": SYSTEM_PROMPT},
                {"role": "user", "content": user_msg},
            ],
            "temperature": 0.2,
            "max_tokens": 550,
            "stream": False,
        }
        if backend_tag == "sync_strata_live":
            payload["chat_template_kwargs"] = {"enable_thinking": False}
            payload["reasoning_effort"] = "low"
            if tail_skip >= 0:
                payload["strata_tune"] = {"tail_skip": int(tail_skip)}

        headers: dict[str, str] = {"Content-Type": "application/json"}
        if api_key:
            headers["Authorization"] = f"Bearer {api_key}"

        t0 = time.perf_counter()
        resp = client.post(f"{base_url}/chat/completions", json=payload, headers=headers)
        resp.raise_for_status()
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        data = resp.json()

        choices = data.get("choices") or []
        if not choices:
            return None
        msg_obj = choices[0].get("message") or {}
        content = msg_obj.get("content") or ""
        reasoning = msg_obj.get("reasoning_content") or ""
        parsed, think_excerpt = _strip_think_and_extract_json(content, reasoning)

        timings = data.get("timings") or {}
        usage = data.get("usage") or {}
        comp_tokens = int(usage.get("completion_tokens") or max(20, len(content) // 3))
        if timings.get("predicted_per_second"):
            tok_s = float(timings["predicted_per_second"])
        else:
            tok_s = (comp_tokens / max(0.001, elapsed_ms / 1000.0)) if comp_tokens > 0 else 0.0

        baseline = self.theory.build_field(
            recent_pitches=pitches,
            repetition_pass=rep,
            note_count=note_count,
            mean_velocity=mean_vel,
            preferred_tonality=tonality,
            enable_una_corda=self.config.enable_una_corda,
        )
        if parsed is None:
            # Keep baseline musical structure while recording live Sync-Strata roundtrip
            baseline.source_backend = backend_tag
            baseline.inference_ms = elapsed_ms
            baseline.tokens_per_sec = tok_s
            baseline.think_excerpt = think_excerpt
            return baseline

        return self._merge_parsed_field(parsed, baseline, pitches, rep, backend_tag, elapsed_ms, tok_s, think_excerpt)

    def _merge_parsed_field(
        self,
        parsed: dict[str, Any],
        baseline: HarmonicField,
        pitches: list[int],
        rep: int,
        backend_tag: str,
        elapsed_ms: float,
        tok_s: float,
        think_excerpt: str,
    ) -> HarmonicField:
        tonality = str(parsed.get("tonality") or baseline.tonality)
        if tonality not in KEY_SPECS:
            tonality = baseline.tonality
        spec = KEY_SPECS[tonality]

        # Validate & normalize progression
        prog_raw = parsed.get("progression")
        progression: list[HarmonicChordStep] = []
        if isinstance(prog_raw, list):
            for item in prog_raw[:4]:
                if not isinstance(item, dict):
                    continue
                try:
                    root_pc = int(item.get("root_pc", baseline.active_chord().root_pc)) % 12
                    pcs_raw = item.get("chord_pcs") or [root_pc, (root_pc + 4) % 12, (root_pc + 7) % 12]
                    chord_pcs = [int(pc) % 12 for pc in pcs_raw[:5]]
                    if not chord_pcs:
                        chord_pcs = [root_pc, (root_pc + 7) % 12]
                    bass_p = int(item.get("bass_pitch", 36 + root_pc))
                    bass_p = max(32, min(52, bass_p))
                    progression.append(
                        HarmonicChordStep(
                            roman=str(item.get("roman") or "i")[:16],
                            symbol=str(item.get("symbol") or "Dm")[:16],
                            root_pc=root_pc,
                            chord_pcs=chord_pcs,
                            bass_pitch=bass_p,
                            suspension_degree=str(item.get("suspension_degree") or "")[:6],
                        )
                    )
                except Exception:
                    continue
        if not progression:
            progression = baseline.progression

        # Voice allocation
        va_raw = parsed.get("voice_allocation") if isinstance(parsed.get("voice_allocation"), dict) else {}
        alloc = LayerVoiceAllocation(
            bass_anchor_density=max(0.2, min(1.0, float(va_raw.get("bass_anchor_density", baseline.voice_allocation.bass_anchor_density)))),
            inner_arpeggio_density=max(0.1, min(1.0, float(va_raw.get("inner_arpeggio_density", baseline.voice_allocation.inner_arpeggio_density)))),
            counterpoint_obligato_density=max(0.0, min(1.0, float(va_raw.get("counterpoint_obligato_density", baseline.voice_allocation.counterpoint_obligato_density)))),
            upper_resonance_density=max(0.0, min(1.0, float(va_raw.get("upper_resonance_density", baseline.voice_allocation.upper_resonance_density)))),
            motion_mode=str(va_raw.get("motion_mode") or baseline.voice_allocation.motion_mode)[:20],
            suspension_pattern=str(va_raw.get("suspension_pattern") or baseline.voice_allocation.suspension_pattern)[:6],
        )

        # Dual pedal
        ped_raw = parsed.get("pedal") if isinstance(parsed.get("pedal"), dict) else {}
        damper_t = max(0, min(100, int(ped_raw.get("damper_target", baseline.pedal.damper_target))))
        una_t = max(0, min(110, int(ped_raw.get("una_corda_target", baseline.pedal.una_corda_target))))
        if not self.config.enable_una_corda:
            una_t = 0
        pedal = PedalDirective(
            damper_target=damper_t,
            una_corda_target=una_t,
            repedal_on_chord_change=bool(ped_raw.get("repedal_on_chord_change", True)),
            pedal_note_ja=str(ped_raw.get("pedal_note_ja") or baseline.pedal.pedal_note_ja)[:60],
        )

        last_pitch = pitches[-1] if pitches else 62
        prev_pitch = pitches[-2] if len(pitches) >= 2 else None
        chord = progression[baseline.active_step_idx % len(progression)]
        human_name, _ = spell_pitch(last_pitch, tonality)
        bass_name, _ = spell_pitch(chord.bass_pitch, tonality)
        upper_pc = chord.chord_pcs[min(2, len(chord.chord_pcs) - 1)]
        upper_p = 60 + upper_pc + (12 if 60 + upper_pc <= last_pitch + 2 else 0)
        upper_name, _ = spell_pitch(upper_p, tonality)

        ctx = MemoContext(
            human_note_name=human_name,
            interval_label_ja=interval_label_ja(prev_pitch, last_pitch),
            chord_symbol=chord.symbol,
            bass_note_name=bass_name,
            upper_note_name=upper_name,
            damper_cc64=damper_t,
            una_corda_cc67=una_t,
            repetition_pass=rep,
        )
        clean_analysis, clean_rejected, _ = validate_and_normalize(
            str(parsed.get("analysis_ja") or ""),
            str(parsed.get("rejected_option_ja") or ""),
            ctx,
        )

        return HarmonicField(
            tonality=tonality,
            key_signature=spec["vex_key"],
            mode=spec["mode"],
            repetition_pass=rep,
            progression=progression,
            active_step_idx=baseline.active_step_idx % len(progression),
            voice_allocation=alloc,
            pedal=pedal,
            analysis_ja=clean_analysis,
            rejected_option_ja=clean_rejected,
            source_backend=backend_tag,
            inference_ms=elapsed_ms,
            tokens_per_sec=tok_s,
            think_excerpt=think_excerpt,
            updated_ts=time.monotonic(),
        )

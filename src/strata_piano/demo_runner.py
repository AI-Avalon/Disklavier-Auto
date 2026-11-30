"""Curated monophonic classical demo scenarios driving the live FastLayerer + Sync-Strata pipeline."""
from __future__ import annotations

import threading
import time
from dataclasses import dataclass

from strata_piano.fast_layerer import FastLayerer


@dataclass(frozen=True, slots=True)
class DemoNote:
    pitch: int
    velocity: int
    dur_s: float
    step_s: float


@dataclass(frozen=True, slots=True)
class DemoScenario:
    scenario_id: str
    title_ja: str
    subtitle_ja: str
    tonality: str
    notes: tuple[DemoNote, ...]


SCENARIOS: dict[str, DemoScenario] = {
    "d_minor_3pass": DemoScenario(
        scenario_id="d_minor_3pass",
        title_ja="ニ短調・主題3回反復（和声・対旋律の段階的変容）",
        subtitle_ja="1回目:透明な5度 -> 2回目:代理和音と内声 -> 3回目:対旋律カノンと転調",
        tonality="Dm",
        notes=(
            # Pass 1: Clear cantabile monophonic theme in D minor
            DemoNote(62, 62, 0.48, 0.52),
            DemoNote(65, 66, 0.44, 0.48),
            DemoNote(69, 74, 0.56, 0.60),
            DemoNote(67, 68, 0.40, 0.44),
            DemoNote(65, 62, 0.42, 0.46),
            DemoNote(64, 58, 0.65, 0.72),
            DemoNote(62, 60, 0.50, 0.54),
            DemoNote(64, 63, 0.44, 0.48),
            # Pass 2: Same theme repeated -> Deep Director reharmonizes with VI / iiø7 / 4-3 suspension
            DemoNote(62, 64, 0.46, 0.50),
            DemoNote(65, 70, 0.44, 0.48),
            DemoNote(69, 78, 0.58, 0.62),
            DemoNote(67, 72, 0.42, 0.46),
            DemoNote(65, 66, 0.42, 0.46),
            DemoNote(64, 60, 0.62, 0.68),
            DemoNote(62, 58, 0.48, 0.52),
            DemoNote(64, 64, 0.44, 0.48),
            # Pass 3: Third pass -> Mediant modulation + counterpoint obligato + final Picardy settle
            DemoNote(62, 68, 0.46, 0.50),
            DemoNote(65, 75, 0.44, 0.48),
            DemoNote(69, 84, 0.58, 0.62),
            DemoNote(67, 76, 0.42, 0.46),
            DemoNote(65, 68, 0.42, 0.46),
            DemoNote(64, 62, 0.56, 0.62),
            DemoNote(61, 56, 0.48, 0.54),
            DemoNote(62, 52, 0.90, 1.00),
        ),
    ),
    "f_major_cantabile": DemoScenario(
        scenario_id="f_major_cantabile",
        title_ja="ヘ長調・歌唱的カンタービレ（ルバート追従）",
        subtitle_ja="緩やかなアゴーギクと右ペダルハーフ踏み替え・左ウナコルダ",
        tonality="F",
        notes=(
            DemoNote(65, 56, 0.54, 0.58),
            DemoNote(69, 64, 0.50, 0.54),
            DemoNote(72, 74, 0.62, 0.68),
            DemoNote(70, 66, 0.46, 0.50),
            DemoNote(69, 60, 0.48, 0.52),
            DemoNote(67, 56, 0.68, 0.74),
            DemoNote(65, 58, 0.52, 0.56),
            DemoNote(69, 68, 0.48, 0.52),
            DemoNote(74, 78, 0.66, 0.72),
            DemoNote(72, 70, 0.48, 0.52),
            DemoNote(70, 64, 0.48, 0.54),
            DemoNote(69, 60, 0.52, 0.58),
            DemoNote(67, 54, 0.56, 0.62),
            DemoNote(65, 46, 0.95, 1.05),
        ),
    ),
    "c_minor_chromatic": DemoScenario(
        scenario_id="c_minor_chromatic",
        title_ja="ハ短調・臨時記号交差と衝突回避テスト",
        subtitle_ja="予測不能な半音階進行に対する短2度回避＆指先±2半音迂回",
        tonality="Cm",
        notes=(
            DemoNote(60, 66, 0.42, 0.46),
            DemoNote(63, 70, 0.40, 0.44),
            DemoNote(67, 78, 0.48, 0.52),
            DemoNote(66, 72, 0.38, 0.42),  # F# chromatic inflection
            DemoNote(65, 68, 0.40, 0.44),
            DemoNote(64, 64, 0.38, 0.42),  # E natural chromatic slide
            DemoNote(63, 62, 0.44, 0.48),
            DemoNote(62, 58, 0.42, 0.46),
            DemoNote(60, 64, 0.42, 0.46),
            DemoNote(63, 72, 0.40, 0.44),
            DemoNote(68, 82, 0.52, 0.56),
            DemoNote(67, 74, 0.44, 0.48),
            DemoNote(65, 66, 0.42, 0.46),
            DemoNote(63, 60, 0.44, 0.48),
            DemoNote(59, 58, 0.48, 0.54),
            DemoNote(60, 52, 0.88, 0.95),
        ),
    ),
}


class DemoRunner:
    """Streams curated monophonic phrases into FastLayerer in real time without hardware."""

    def __init__(self, layerer: FastLayerer) -> None:
        self.layerer = layerer
        self._lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.running: bool = False
        self.active_scenario_id: str = "d_minor_3pass"
        self.step_index: int = 0
        self.total_steps: int = len(SCENARIOS["d_minor_3pass"].notes)

    def start(self, scenario_id: str = "d_minor_3pass", loop: bool = True) -> dict:
        if scenario_id not in SCENARIOS:
            scenario_id = "d_minor_3pass"
        self.stop()
        scen = SCENARIOS[scenario_id]
        self.layerer.reset_musical_memory()
        self.layerer.preferred_tonality = scen.tonality

        with self._lock:
            self.active_scenario_id = scenario_id
            self.step_index = 0
            self.total_steps = len(scen.notes)
            self.running = True
            self._stop_event.clear()
            self._thread = threading.Thread(
                target=self._run_loop,
                args=(scen, loop),
                name=f"DemoRunner-{scenario_id}",
                daemon=True,
            )
            self._thread.start()
        return {"running": True, "scenario_id": scenario_id, "title_ja": scen.title_ja}

    def stop(self) -> None:
        self._stop_event.set()
        th = self._thread
        if th is not None and th.is_alive():
            th.join(timeout=1.5)
        self._thread = None
        with self._lock:
            self.running = False

    def status(self) -> dict:
        scen = SCENARIOS.get(self.active_scenario_id, SCENARIOS["d_minor_3pass"])
        return {
            "running": self.running,
            "scenario_id": self.active_scenario_id,
            "title_ja": scen.title_ja,
            "subtitle_ja": scen.subtitle_ja,
            "step_index": self.step_index,
            "total_steps": self.total_steps,
            "scenarios": [
                {
                    "id": s.scenario_id,
                    "title_ja": s.title_ja,
                    "subtitle_ja": s.subtitle_ja,
                    "tonality": s.tonality,
                    "note_count": len(s.notes),
                }
                for s in SCENARIOS.values()
            ],
        }

    def _run_loop(self, scen: DemoScenario, loop: bool) -> None:
        try:
            while not self._stop_event.is_set():
                for idx, note in enumerate(scen.notes):
                    if self._stop_event.is_set():
                        break
                    self.step_index = idx + 1
                    self.layerer.handle_human_note_on(note.pitch, note.velocity)
                    # Wait note duration before releasing human key
                    if self._stop_event.wait(note.dur_s):
                        break
                    self.layerer.handle_human_note_off(note.pitch)
                    rem = max(0.02, note.step_s - note.dur_s)
                    if self._stop_event.wait(rem):
                        break
                if not loop or self._stop_event.is_set():
                    break
                if self._stop_event.wait(1.1):
                    break
                self.layerer.reset_musical_memory()
                self.layerer.preferred_tonality = scen.tonality
        finally:
            self.running = False

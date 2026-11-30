"""
Piano-Only Simultaneous Layering x Concurrent LLM Musical Director (`src/parallel`).

Replaces legacy cello/audio turn-taking with two asynchronous parallel loops:
  - Fast Loop (`FastLoopLayeringEngine` + `KeyCollisionGuard` + `RubatoPulseEstimator`):
    < 15ms simultaneous Bass Anchor, Inner Harmony, Contrary Obligato, and Dual Pedals.
  - Deep Loop (`DeepLoopMusicalDirector` + `MotifRepetitionTracker`):
    Non-blocking local LLM / Remote RTX 3070 director updating `HarmonicField` and
    orchestrating reharmonization & arc evolution across motif repetitions.
"""

from src.parallel.deep_loop_director import DeepLoopMusicalDirector, MotifRepetitionTracker
from src.parallel.fast_loop_engine import FastLoopLayeringEngine, RubatoPulseEstimator
from src.parallel.harmonic_field import (
    EVOLUTION_LABELS_JA,
    TONALITY_JA_MAP,
    HarmonicField,
    LayerOrchestrationPlan,
    PedalPolicy,
    build_pitch_gravity_map,
)
from src.parallel.key_collision_guard import KeyCollisionGuard

__all__ = [
    "EVOLUTION_LABELS_JA",
    "TONALITY_JA_MAP",
    "DeepLoopMusicalDirector",
    "FastLoopLayeringEngine",
    "HarmonicField",
    "KeyCollisionGuard",
    "LayerOrchestrationPlan",
    "MotifRepetitionTracker",
    "PedalPolicy",
    "RubatoPulseEstimator",
    "build_pitch_gravity_map",
]

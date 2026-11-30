"""
Finger-Tip Key Collision Guard & Zero-Semitone Clash Filter (`src/parallel/key_collision_guard.py`).

Because human and AI play simultaneously on the SAME physical Yamaha Disklavier keyboard:
1. Locks every currently held human key +/- `margin_semitones` (default +/-2 semitones)
   as the Human Occupied Zone so the AI never strikes under or collides with the player's fingers.
2. Enforces zero accidental minor-2nd / major-7th clashes (`abs(ai - h) % 12 in (1, 11)`)
   against active human melody notes by sliding to the nearest consonant chord/field pitch.
"""

from __future__ import annotations

import threading
import time
from typing import Dict, List, Optional, Sequence, Set


class KeyCollisionGuard:
    """
    Thread-safe physical key protection and accidental-dissonance zeroing filter.
    """

    def __init__(
        self,
        margin_semitones: int = 2,
        default_hold_s: float = 0.55,
    ) -> None:
        self.margin_semitones: int = max(0, min(5, int(margin_semitones)))
        self.default_hold_s: float = max(0.15, float(default_hold_s))
        self._lock = threading.Lock()
        # pitch -> expiration timestamp (updated on note_off or TTL)
        self._held_keys: Dict[int, float] = {}
        self.finger_collisions_avoided: int = 0
        self.semitone_clashes_slid: int = 0

    def register_human_note_on(
        self,
        pitch: int,
        duration_s: Optional[float] = None,
        now: Optional[float] = None,
    ) -> None:
        ts = now if now is not None else time.perf_counter()
        p = max(21, min(108, int(pitch)))
        hold = max(self.default_hold_s, float(duration_s or self.default_hold_s))
        with self._lock:
            self._prune_locked(ts)
            self._held_keys[p] = ts + min(4.0, hold)

    def register_human_note_off(self, pitch: int, now: Optional[float] = None) -> None:
        p = max(21, min(108, int(pitch)))
        with self._lock:
            self._held_keys.pop(p, None)

    def clear(self) -> None:
        with self._lock:
            self._held_keys.clear()
            self.finger_collisions_avoided = 0
            self.semitone_clashes_slid = 0

    def _prune_locked(self, now: float) -> None:
        expired = [p for p, exp in self._held_keys.items() if exp <= now]
        for p in expired:
            self._held_keys.pop(p, None)

    def get_active_human_pitches(self, now: Optional[float] = None) -> List[int]:
        ts = now if now is not None else time.perf_counter()
        with self._lock:
            self._prune_locked(ts)
            return sorted(self._held_keys.keys())

    def get_occupied_zone(self, now: Optional[float] = None) -> Set[int]:
        ts = now if now is not None else time.perf_counter()
        with self._lock:
            self._prune_locked(ts)
            zone: Set[int] = set()
            for hp in self._held_keys:
                for delta in range(-self.margin_semitones, self.margin_semitones + 1):
                    k = hp + delta
                    if 21 <= k <= 108:
                        zone.add(k)
            return zone

    def is_in_occupied_zone(
        self,
        pitch: int,
        extra_human_pitches: Sequence[int] = (),
        now: Optional[float] = None,
    ) -> bool:
        zone = self.get_occupied_zone(now=now)
        for hp in extra_human_pitches:
            for delta in range(-self.margin_semitones, self.margin_semitones + 1):
                k = int(hp) + delta
                if 21 <= k <= 108:
                    zone.add(k)
        return int(pitch) in zone

    @staticmethod
    def _has_semitone_clash(pitch: int, human_pitches: Sequence[int]) -> bool:
        for hp in human_pitches:
            iv = abs(int(pitch) - int(hp)) % 12
            if iv in (1, 11):
                return True
        return False

    def resolve_safe_pitch(
        self,
        target_pitch: int,
        human_pitches: Sequence[int],
        allowed_pcs: Sequence[int],
        role: str = "inner",
        lo: int = 24,
        hi: int = 96,
        now: Optional[float] = None,
    ) -> Optional[int]:
        """
        Ensures `target_pitch`:
          1. Never falls inside any held human key's +/- margin_semitones zone.
          2. Never creates a minor-2nd or major-7th clash against active human notes.
          3. Stays inside [lo, hi] piano range, preferring closest consonant octave/voicing.
        """
        ts = now if now is not None else time.perf_counter()
        active_h = self.get_active_human_pitches(now=ts)
        all_human = sorted({*active_h, *(int(p) for p in human_pitches if 21 <= int(p) <= 108)})
        zone = self.get_occupied_zone(now=ts)
        for hp in all_human:
            for delta in range(-self.margin_semitones, self.margin_semitones + 1):
                k = hp + delta
                if 21 <= k <= 108:
                    zone.add(k)

        p0 = max(lo, min(hi, int(target_pitch)))
        in_zone = p0 in zone
        has_clash = self._has_semitone_clash(p0, all_human)
        if not in_zone and not has_clash:
            return p0

        if in_zone:
            with self._lock:
                self.finger_collisions_avoided += 1
        if has_clash:
            with self._lock:
                self.semitone_clashes_slid += 1

        pcs_set = {int(pc) % 12 for pc in allowed_pcs} if allowed_pcs else {0, 4, 7, 9}
        candidates: List[int] = []

        # 1. Same pitch-class octave shift first (preserves harmonic intent cleanly)
        for oct_shift in (-12, 12, -24, 24):
            cand = p0 + oct_shift
            if lo <= cand <= hi and cand not in zone and not self._has_semitone_clash(cand, all_human):
                candidates.append(cand)

        # 2. Nearest allowed chord/gravity pitch outside occupied zone & free of semitone clashes
        for p in range(lo, hi + 1):
            if (p % 12) in pcs_set and p not in zone and not self._has_semitone_clash(p, all_human):
                candidates.append(p)

        # 3. Last-resort consonant interval (perfect 5th / major 6th / minor 3rd) outside zone
        if not candidates:
            ref_h = all_human[-1] if all_human else p0
            for iv in (-12, -5, -7, -9, -15, 7, 9, 12, 16):
                cand = ref_h + iv
                if lo <= cand <= hi and cand not in zone and not self._has_semitone_clash(cand, all_human):
                    candidates.append(cand)

        if not candidates:
            return None

        # Prefer register appropriate to role while minimizing jump from p0
        if role == "bass":
            candidates.sort(key=lambda p: (abs(p - min(48, p0)), p))
        elif role in ("obligato", "upper_resonance"):
            candidates.sort(key=lambda p: (abs(p - max(72, p0)), -p))
        else:
            candidates.sort(key=lambda p: abs(p - p0))
        return candidates[0]

    def get_stats(self, now: Optional[float] = None) -> Dict[str, object]:
        ts = now if now is not None else time.perf_counter()
        active_h = self.get_active_human_pitches(now=ts)
        zone = sorted(self.get_occupied_zone(now=ts))
        with self._lock:
            return {
                "margin_semitones": self.margin_semitones,
                "active_human_pitches": active_h,
                "occupied_zone_pitches": zone,
                "finger_collisions_avoided": self.finger_collisions_avoided,
                "semitone_clashes_slid": self.semitone_clashes_slid,
            }

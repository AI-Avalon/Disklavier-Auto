"""Unit tests for DisklavierGuard hardware safety, finger protection, m2 avoidance, and <10ms panic."""
from __future__ import annotations

import os
import time

from strata.disklavier_guard import (
    MAX_VELOCITY,
    MIN_VELOCITY,
    DisklavierGuard,
)


def test_finger_lock_prevents_plus_minus_2_semitones() -> None:
    guard = DisklavierGuard()
    guard.ingest_human_midi(60, 80, True, now=1.0)  # C4 held -> locks 58..62

    locked = guard.locked_key_set()
    assert locked == {58, 59, 60, 61, 62}

    for target in (58, 59, 60, 61, 62):
        cmds = guard.filter_ai_note_on(target, 70, now=1.01)
        on_cmds = [c for c in cmds if c.is_on]
        assert on_cmds, f"Expected safe consonant slide for target {target}"
        assert on_cmds[0].pitch not in locked


def test_minor_second_and_major_seventh_slide_to_consonance() -> None:
    guard = DisklavierGuard()
    guard.ingest_human_midi(64, 76, True, now=2.0)  # E4

    # C4=60 (M3 below E4) is safe; F4=65 (m2), D#4=63 (m2), F5=77 (m9/m2 pc), D#5=75 (M7) should slide
    for clash in (63, 65, 75, 77):
        cmds = guard.filter_ai_note_on(clash, 64, now=2.05)
        on_cmds = [c for c in cmds if c.is_on]
        assert len(on_cmds) == 1
        p = on_cmds[0].pitch
        assert abs(p - 64) > 2
        assert (p - 64) % 12 not in (1, 11)
    assert guard.m2_collisions_slid >= 2


def test_self_echo_cancellation_blocks_reingested_ai_notes() -> None:
    guard = DisklavierGuard(echo_window_s=0.35)
    cmds = guard.filter_ai_note_on(48, 65, role="bass", now=5.0)
    assert any(c.is_on and c.pitch == 48 for c in cmds)

    # Loopback within 350ms is rejected as self-echo
    assert guard.ingest_human_midi(48, 65, True, now=5.12) is False
    assert 48 not in guard.human_held
    assert guard.echo_suppressed_count == 1

    # Different key by human is accepted
    assert guard.ingest_human_midi(67, 74, True, now=5.13) is True
    assert 67 in guard.human_held


def test_solenoid_30_polyphony_cap_velocity_clamp_and_60ms_repeat() -> None:
    guard = DisklavierGuard()
    # Human holds 5 keys
    for idx, hp in enumerate([60, 64, 67, 72, 76]):
        guard.ingest_human_midi(hp, 70, True, now=10.0 + idx * 0.01)

    # AI tries to fire 27 distinct consonant pentatonic notes -> 5 + 27 = 32 > 30 cap
    t = 10.2
    ai_pitches = [
        24, 26, 28, 31, 33, 36, 38, 40, 43, 45, 48, 50, 52, 55, 57,
        79, 81, 84, 86, 88, 91, 93, 96, 98, 100, 103, 105,
    ]
    for p in ai_pitches:
        guard.filter_ai_note_on(p, 127, now=t)
        t += 0.01

    tel = guard.telemetry()
    assert tel.total_polyphony <= 30
    assert tel.polyphony_pruned_count == 2
    assert all(MIN_VELOCITY <= info.velocity <= MAX_VELOCITY for info in guard.ai_active.values())

    # Velocity clamp low bound
    low_cmds = guard.filter_ai_note_on(22, 3, now=t + 0.1)
    assert any(c.is_on and c.velocity == MIN_VELOCITY for c in low_cmds)

    # 60ms same-key repetition block
    assert guard.filter_ai_note_on(22, 70, now=t + 0.12) == []
    assert guard.repeat_blocked_count >= 1
    assert len(guard.filter_ai_note_on(22, 70, now=t + 0.18)) >= 1


def test_dual_pedal_throttling_and_ttl_and_sub_10ms_panic() -> None:
    guard = DisklavierGuard()
    # Both CC#64 and CC#67 accept initial values
    assert guard.filter_pedal(64, 80, now=1.0) is not None
    assert guard.filter_pedal(67, 100, now=1.0) is not None

    # <40ms throttled
    assert guard.filter_pedal(64, 95, now=1.02) is None
    # <3 delta throttled
    assert guard.filter_pedal(64, 82, now=1.06) is None
    # >=40ms and >=3 delta accepted
    p64 = guard.filter_pedal(64, 95, now=1.06)
    assert p64 is not None and p64.value == 95
    # Repedal lift to 0 accepted after 40ms
    p64_zero = guard.filter_pedal(64, 0, now=1.12)
    assert p64_zero is not None and p64_zero.value == 0

    # 10s TTL expiration
    guard.filter_ai_note_on(43, 60, role="bass", now=2.0)
    guard.filter_ai_note_on(55, 65, role="accompaniment", now=2.0)
    expired = guard.expire_ttl_notes(now=12.1)
    assert {c.pitch for c in expired} == {43, 55}
    assert all(not c.is_on for c in expired)

    # <10ms panic
    for p in range(36, 56, 2):
        guard.filter_ai_note_on(p, 70, now=13.0)
    t0 = time.perf_counter()
    note_offs, pedal_offs = guard.panic(now=13.1)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    assert elapsed_ms < (25.0 if os.environ.get("CI") else 10.0)
    assert len(note_offs) == 10
    assert all(not c.is_on for c in note_offs)
    assert [(p.cc, p.value) for p in pedal_offs] == [(64, 0), (67, 0)]
    assert guard.telemetry().total_polyphony == 0

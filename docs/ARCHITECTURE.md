# Architecture Overview

## 1. Execution Loops

- **Fast Loop (`src/strata/grand_arc.py`, `<15ms`)**:
  - Runs synchronously on the stage M1 MacBook Pro.
  - Processes human MIDI Note-On/Off -> `MelodyTracker` -> `VoicingEngine` -> `GrandArcEngine` (Stages 1–5 + breath obligato + dual pedals) -> `DisklavierGuard` -> CoreMIDI OUT.
  - Never blocks on network I/O or LLM inference.

- **Deep Loop (`src/strata/remote_director_server.py` + `src/strata/hybrid_director_client.py`)**:
  - Runs asynchronously in background threads.
  - `HybridDirectorClient` supports `AUTO`, `REMOTE_ONLY`, and `MAC_LOCAL_ONLY`.
  - In `AUTO` mode, requests try `REMOTE_DIRECTOR_URL` (Tailscale) first, then `CLOUDFLARE_DIRECTOR_URL` (HTTPS 443) with a hard `1500ms` timeout.
  - On timeout or transport error, `HybridDirectorClient` immediately switches to `LocalTheoryDirector` (`mac_local`) with zero interruption to the Fast Loop and probes for remote recovery after cooldown.

## 2. Package Layout

- `src/strata/disklavier_guard.py`: Finger lock (`±2` semitones), `m2/M7` consonant sliding, self-echo cancellation, 30-voice polyphony cap, `[18, 112]` velocity clamp, 60ms key repeat guard, 40ms/±3 dual-pedal throttling, 10s TTL, `<10ms` emergency PANIC.
- `src/strata/melody_tracker.py`: Time/accent-weighted pitch-class key/mode inference, hysteresis-stabilized functional harmony, IOI tempo/rubato tracker, breathing gap detector, interval-contour motif repeat counter.
- `src/strata/voicing_engine.py`: Low-Interval Limit (`< C3` open 5th/octave minimum), smooth voice-leading bass, RAM classical MIDI texture indexing (`symusic` / `mido` / curated presets).
- `src/strata/grand_arc.py`: 5-stage dynamic arc, contrary-motion breath obligato, continuous `CC#64` repedaling and `CC#67` una corda curves, `DirectorDirective` integration.
- `src/strata/piano_audio.py`: FluidSynth SF2 priority renderer + built-in stiff-string stereo physical synthesizer with sample-accurate `CC#64` repedaling and `CC#67` upper-harmonic rolloff, SMF Type 1 MIDI & MP3 export.
- `src/strata/server.py` & `src/strata/web/`: FastAPI live server, WebSocket `/ws/live`, flat `#18181B` UI with VexFlow 4.2.5 Grand Staff and responsive mobile support.
- `src/mcp/piano_sim_mcp.py`: Stdio JSON-RPC 2.0 MCP server exposing `simulate_melody_session`, `analyze_session_quality`, and `export_comparison_demo`.
